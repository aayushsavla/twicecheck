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

    def probe(self, request) -> tuple[str, bool]:
        """Send the request once from a clean start.

        Returns the app's answer and whether anything in the database
        changed. Used by 'scan' to decide if a request is worth testing.
        """
        self.db.restore_backup()
        before = self.db.take_snapshot()
        status = self.sender.one_by_one(request, 1)[0]
        after = self.db.take_snapshot()
        changed = bool(describe_difference(before, after, ignore={}))
        return status, changed

    def run(self, check: Check) -> list[Result]:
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
                if problems or crashes:
                    break
        except DatabaseError as error:
            result.verdict, result.summary = UNSURE, str(error)
            return result

        result.statuses = _count_statuses(statuses)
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
                    "One by one, every copy succeeded."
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
