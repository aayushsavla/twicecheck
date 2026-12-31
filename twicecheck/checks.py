"""The two tests.

Both use the same idea: work out what the database SHOULD look like by
doing things the normal, safe way, then do the risky thing and compare.

  Twice test:
      normal = send the request once
      risky  = send the same request twice
      A request that is safe to repeat must leave the same result.

  Same-moment test:
      normal = send N copies one by one
      risky  = send N copies at the exact same time
      Timing must not change the result.

The normal run is done two times. Whatever differs between those two
identical runs (clock times, random IDs) is noise and is ignored.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from .config import Check, Config
from .database import (
    Database,
    DatabaseError,
    describe_difference,
    find_changing_columns,
    merge_ignored,
)
from .sender import Sender

# Small waits (in seconds) tried one after another in the together test:
# first both at once, then each request given a slightly longer wait.
HEAD_STARTS = [0.0, 0.001, 0.002, 0.004, 0.008, 0.015]

PASS = "pass"
BUG = "bug"
UNSURE = "unsure"


@dataclass
class Result:
    check_name: str
    test: str  # "twice" or "same moment"
    verdict: str  # PASS, BUG or UNSURE
    summary: str
    details: list[str] = field(default_factory=list)
    reproduce: list[str] = field(default_factory=list)
    statuses: str = ""
    # What kind of bug: "data" (the database ended up different) or
    # "crash" (data correct, but the app answered with server errors).
    kind: str = ""


def _count_statuses(statuses: list[str]) -> str:
    """Turn ['200', '200', '500'] into '2 x 200, 1 x 500'."""
    counted = Counter(statuses)
    return ", ".join(f"{n} x {status}" for status, n in sorted(counted.items()))


def count_crashes(statuses: list[str]) -> int:
    """How many answers were server errors (500 to 599)."""
    return sum(1 for status in statuses if len(status) == 3 and status.startswith("5"))


def count_successes(statuses: list[str]) -> int:
    """How many answers were a success (200 to 299)."""
    return sum(1 for status in statuses if len(status) == 3 and status.startswith("2"))


class Runner:
    def __init__(self, config: Config, database: Database, sender: Sender):
        self.config = config
        self.db = database
        self.sender = sender

    def _run_from_clean(self, action):
        """Reset the database, do `action`, and return (statuses, snapshot)."""
        self.db.restore_backup()
        statuses = action()
        return statuses, self.db.take_snapshot()

    def probe(self, request) -> tuple[str, set[str]]:
        """Send the request once from a clean start.

        Returns the app's answer and the names of the tables it changed.
        Used by 'scan' to decide if a request is worth testing, and which
        requests touch the same data.
        """
        self.db.restore_backup()
        before = self.db.take_snapshot()
        status = self.sender.one_by_one(request, 1)[0]
        after = self.db.take_snapshot()
        changed = {table for table in after if before.get(table) != after[table]}
        return status, changed

    def run(self, check: Check) -> list[Result]:
        if check.together:
            return [self._together(check)]
        results = []
        if check.twice:
            results.append(self._twice(check))
        if check.same_moment >= 2:
            results.append(self._same_moment(check))
        return results

    # ------------------------------------------------------------------

    def _twice(self, check: Check) -> Result:
        request = check.request
        result = Result(check.name, "twice", PASS, "")
        try:
            _, once = self._run_from_clean(lambda: self.sender.one_by_one(request, 1))
            _, once_again = self._run_from_clean(
                lambda: self.sender.one_by_one(request, 1)
            )
            ignore = merge_ignored(
                find_changing_columns(once, once_again),
                self.db.auto_numbered_columns(),
            )

            statuses, twice = self._run_from_clean(
                lambda: self.sender.one_by_one(request, 2)
            )
        except DatabaseError as error:
            result.verdict, result.summary = UNSURE, str(error)
            return result

        result.statuses = _count_statuses(statuses)
        problems = describe_difference(once, twice, ignore)
        if problems:
            result.verdict = BUG
            result.kind = "data"
            result.summary = (
                "Sending this request twice left a different result "
                "than sending it once."
            )
            result.details = problems
            result.reproduce = [
                "Start from a clean database.",
                "Run this command two times:",
                "    " + self.sender.as_curl(request),
                "Compare the tables named above with what one run leaves.",
            ]
        else:
            result.summary = "Sending it twice left the same result as sending it once."
        return result

    # ------------------------------------------------------------------

    def _same_moment(self, check: Check) -> Result:
        request, copies = check.request, check.same_moment
        result = Result(check.name, "same moment", PASS, "")
        try:
            in_turn_statuses, in_turn = self._run_from_clean(
                lambda: self.sender.one_by_one(request, copies)
            )
            _, in_turn_again = self._run_from_clean(
                lambda: self.sender.one_by_one(request, copies)
            )
            ignore = merge_ignored(
                find_changing_columns(in_turn, in_turn_again),
                self.db.auto_numbered_columns(),
            )

            # Timing bugs do not show on every try, so try a few times and
            # stop at the first one that goes wrong.
            for attempt in range(1, self.config.attempts + 1):
                statuses, together = self._run_from_clean(
                    lambda: self.sender.same_moment(request, copies)
                )
                problems = describe_difference(in_turn, together, ignore)
                # The app falling over only under same-moment load is a bug
                # too, even when a database rule kept the data correct.
                crashes = 0
                if count_crashes(in_turn_statuses) == 0:
                    crashes = count_crashes(statuses)
                # Identical requests cannot overtake each other, so the app
                # may refuse more of them under load, but it must never
                # accept more of them than it does one by one.
                allowed = count_successes(in_turn_statuses)
                extra = max(0, count_successes(statuses) - allowed)
                if problems or crashes or extra:
                    break
        except DatabaseError as error:
            result.verdict, result.summary = UNSURE, str(error)
            return result

        result.statuses = _count_statuses(statuses)
        if extra and not problems:
            result.verdict, result.kind = BUG, "accepted"
            result.summary = (
                f"The app accepted {allowed + extra} of {copies} copies sent at the "
                f"same moment, but only {allowed} when they are sent one by one "
                f"(seen on try {attempt})."
            )
            result.details = [
                "Something meant to work a limited number of times worked more "
                "often. The database ended up the same only because every copy "
                "carried the same data."
            ]
            result.reproduce = [
                "Start from a clean database.",
                f"Run this command {copies} times at the same moment "
                "(for example, in a shell loop ending each with '&'):",
                "    " + self.sender.as_curl(request),
                "Count how many succeed, and compare with running them one by one.",
            ]
            return result
        if problems or crashes:
            result.verdict = BUG
            result.kind = "data" if problems else "crash"
            if problems:
                result.summary = (
                    f"Sending {copies} copies at the same moment left a different "
                    f"result than sending them one by one (seen on try {attempt})."
                )
            else:
                result.summary = (
                    f"The app failed with a server error on {crashes} of {copies} "
                    f"copies sent at the same moment (seen on try {attempt}). "
                    "One by one, no copy got a server error."
                )
                problems = [
                    "The database ended up correct, so a database rule probably "
                    "stopped the damage, but the app did not handle losing the race."
                ]
            if problems and crashes and result.summary.startswith("Sending"):
                problems = problems + [
                    f"{crashes} of {copies} copies also got a server error."
                ]
            result.details = problems
            result.reproduce = [
                "Start from a clean database.",
                f"Run this command {copies} times at the same moment "
                "(for example, in a shell loop ending each with '&'):",
                "    " + self.sender.as_curl(request),
                "Compare the tables named above with what one-by-one runs leave.",
            ]
        else:
            result.summary = (
                f"{copies} copies at the same moment left the same result as "
                f"one by one ({self.config.attempts} tries)."
            )
        return result

    # ------------------------------------------------------------------

    def _together(self, check: Check) -> Result:
        first, second = check.together
        result = Result(check.name, "together", PASS, "")
        try:
            # The two safe outcomes: first fully before second, and the
            # other way round. Anything else is a bug.
            statuses_ab, a_then_b = self._run_from_clean(
                lambda: self.sender.in_order([first, second])
            )
            _, a_then_b_again = self._run_from_clean(
                lambda: self.sender.in_order([first, second])
            )
            statuses_ba, b_then_a = self._run_from_clean(
                lambda: self.sender.in_order([second, first])
            )
            ignore = merge_ignored(
                find_changing_columns(a_then_b, a_then_b_again),
                self.db.auto_numbered_columns(),
            )
            crashes_in_order = count_crashes(statuses_ab) + count_crashes(statuses_ba)

            problems: list[str] = []
            crashes = 0
            for attempt in range(1, self.config.attempts + 1):
                # Give one request, then the other, a tiny head start.
                wait = HEAD_STARTS[((attempt - 1) // 2) % len(HEAD_STARTS)]
                head_starts = [wait, 0.0] if attempt % 2 else [0.0, wait]
                statuses, together = self._run_from_clean(
                    lambda: self.sender.together([first, second], head_starts)
                )
                versus_ab = describe_difference(a_then_b, together, ignore)
                versus_ba = describe_difference(b_then_a, together, ignore)
                problems = []
                if versus_ab and versus_ba:
                    problems = min(versus_ab, versus_ba, key=len)
                crashes = 0 if crashes_in_order else count_crashes(statuses)
                if problems or crashes:
                    break
        except DatabaseError as error:
            result.verdict, result.summary = UNSURE, str(error)
            return result

        result.statuses = _count_statuses(statuses)
        if problems:
            result.verdict, result.kind = BUG, "data"
            result.summary = (
                "Sending these two requests at the same moment left a result "
                "that neither order gives when they are sent one after the "
                f"other (seen on try {attempt})."
            )
            result.details = ["Compared with the closest one-after-the-other result:"]
            result.details += problems
        elif crashes:
            result.verdict, result.kind = BUG, "crash"
            result.summary = (
                "The app failed with a server error when these two requests "
                f"were sent at the same moment (seen on try {attempt}). "
                "One after the other, both orders worked."
            )
        else:
            result.summary = (
                "Sent at the same moment, the result always matched one of the "
                f"two one-after-the-other orders ({self.config.attempts} tries)."
            )
        if result.verdict == BUG:
            result.reproduce = [
                "Start from a clean database.",
                "Run these two commands at the same moment "
                "(put '&' after the first):",
                "    " + self.sender.as_curl(first),
                "    " + self.sender.as_curl(second),
                "Compare the tables with what running them one after the other leaves.",
            ]
        return result
