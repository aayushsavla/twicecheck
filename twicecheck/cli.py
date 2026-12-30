"""The command people type:  twicecheck run twicecheck.yml"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__, report
from .checks import BUG, UNSURE, Runner
from .config import ConfigError, load
from .database import Database, DatabaseError
from .sender import Sender


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="twicecheck",
        description="Finds bugs that appear when a request arrives twice "
        "or when several arrive at the same moment.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="run the checks in a settings file")
    run.add_argument("config", nargs="?", default="twicecheck.yml")
    run.add_argument(
        "--wait",
        type=float,
        default=30.0,
        help="seconds to wait for the app to start answering (default 30)",
    )
    run.add_argument(
        "--markdown",
        metavar="FILE",
        help="also write the report to FILE as Markdown (for pull request comments)",
    )
    args = parser.parse_args(argv)

    try:
        config = load(args.config)
    except ConfigError as error:
        print(f"Settings problem: {error}", file=sys.stderr)
        return 2

    sender = Sender(config.base_url, config.timeout_seconds)
    if not sender.wait_until_ready(args.wait):
        print(
            f"The app at {config.base_url} did not answer within "
            f"{args.wait:.0f} seconds. Is it running?",
            file=sys.stderr,
        )
        return 2

    database = Database(config.database_url, config.schema)
    try:
        database.save_backup()
    except DatabaseError as error:
        print(f"Database problem: {error}", file=sys.stderr)
        return 2

    results = []
    try:
        runner = Runner(config, database, sender)
        for check in config.checks:
            results.extend(runner.run(check))
    except DatabaseError as error:
        print(f"Database problem: {error}", file=sys.stderr)
        return 2
    finally:
        # Always leave the database exactly as we found it.
        try:
            database.restore_backup()
            database.drop_backup()
        except DatabaseError:
            pass

    print(report.as_text(results))
    if args.markdown:
        Path(args.markdown).write_text(report.as_markdown(results))

    # Exit code tells other tools what happened:
    # 0 = all passed, 1 = a bug was found, 2 = the tool could not do its job.
    if any(r.verdict == BUG for r in results):
        return 1
    if any(r.verdict == UNSURE for r in results):
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
