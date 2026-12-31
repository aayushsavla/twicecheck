"""Runs the benchmark and checks every case gives the recorded result.

    python benchmark/verify.py

Exit code 0 means every case matched what benchmark/README.md says.
"""

from __future__ import annotations

import sys
from pathlib import Path

from twicecheck.checks import Runner
from twicecheck.config import load
from twicecheck.database import Database
from twicecheck.sender import Sender

# What each check should report: "pass", "data" (database ended up
# different), "crash" (server errors only under same-moment load) or
# "accepted" (more copies succeeded together than one by one).
EXPECTED = {
    "polar-14016 buggy": "crash",
    "polar-14016 fixed": "pass",
    "polar-14370 buggy": "crash",
    "polar-14370 fixed": "pass",
    "medusa-2341 buggy": "data",
    "medusa-2341 fixed": "crash",
    "polar-13429 buggy": "crash",
    "polar-13429 fixed": "crash",
    "polar-14199 buggy": "data",
    "polar-14199 fixed": "pass",
    "medusa-18033 buggy": "accepted",
    "medusa-18033 fixed": "pass",
    "medusa-18597 buggy": "data",
    "medusa-18597 fixed": "pass",
    "saleor-19889 buggy": "data",
    "saleor-19889 fixed": "pass",
    "mastodon-37879 buggy": "data",
    "mastodon-37879 fixed": "pass",
}


def main() -> int:
    config = load(str(Path(__file__).with_name("cases.yml")))
    sender = Sender(config.base_url, config.timeout_seconds)
    if not sender.wait_until_ready(90):
        print("The benchmark app is not answering. Start it first.")
        return 2

    database = Database(config.database_url, config.schema)
    wrong = 0
    try:
        database.save_backup()
        runner = Runner(config, database, sender)
        for check in config.checks:
            result = runner.run(check)[0]
            got = result.kind or result.verdict
            expected = EXPECTED[check.name]
            mark = "ok   " if got == expected else "WRONG"
            wrong += got != expected
            print(f"{mark} {check.name:22} expected {expected:8} got {got:8} ({result.statuses})")
    finally:
        database.restore_backup()
        database.drop_backup()

    print(f"\n{len(EXPECTED) - wrong} of {len(EXPECTED)} checks matched.")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
