"""The commands people type.

    twicecheck run  twicecheck.yml        test the requests listed in a file
    twicecheck scan http://localhost:8000 find what to test automatically
"""

from __future__ import annotations

import argparse
import itertools
import os
import sys
from pathlib import Path

import yaml

from . import __version__, report
from .checks import BUG, UNSURE, Result, Runner
from .config import Check, Config, ConfigError, load
from .database import Database, DatabaseError
from .discover import DiscoveryError, fetch_description, find_candidates
from .sender import Sender

# Exit codes tell other tools what happened.
EXIT_OK = 0  # everything passed
EXIT_BUG = 1  # at least one bug was found
EXIT_FAILED = 2  # the tool could not do its job


def _exit_code(results: list[Result]) -> int:
    if any(r.verdict == BUG for r in results):
        return EXIT_BUG
    if any(r.verdict == UNSURE for r in results):
        return EXIT_FAILED
    return EXIT_OK


def _fail(message: str) -> int:
    print(message, file=sys.stderr)
    return EXIT_FAILED


def _wait_for_app(sender: Sender, base_url: str, seconds: float) -> bool:
    if sender.wait_until_ready(seconds):
        return True
    _fail(f"The app at {base_url} did not answer within {seconds:.0f} seconds. Is it running?")
    return False


def _finish(results: list[Result], markdown: str | None) -> int:
    print(report.as_text(results))
    if markdown:
        Path(markdown).write_text(report.as_markdown(results))
    return _exit_code(results)


# ----------------------------------------------------------------------
# twicecheck run
# ----------------------------------------------------------------------


def run_command(args) -> int:
    try:
        config = load(args.config)
    except ConfigError as error:
        return _fail(f"Settings problem: {error}")

    sender = Sender(config.base_url, config.timeout_seconds)
    if not _wait_for_app(sender, config.base_url, args.wait):
        return EXIT_FAILED

    database = Database(config.database_url, config.schema)
    results: list[Result] = []
    try:
        database.save_backup()
        runner = Runner(config, database, sender)
        for check in config.checks:
            results.extend(runner.run(check))
    except DatabaseError as error:
        return _fail(f"Database problem: {error}")
    finally:
        _leave_database_clean(database)

    return _finish(results, args.markdown)


# ----------------------------------------------------------------------
# twicecheck scan
# ----------------------------------------------------------------------


def scan_command(args) -> int:
    database_url = args.database_url or os.environ.get("TWICECHECK_DATABASE_URL")
    if not database_url:
        return _fail(
            "Tell me where the test database is with --database-url "
            "(or set TWICECHECK_DATABASE_URL)."
        )

    base_url = args.base_url.rstrip("/")
    sender = Sender(base_url)
    if not _wait_for_app(sender, base_url, args.wait):
        return EXIT_FAILED

    try:
        description = fetch_description(base_url, args.openapi)
    except DiscoveryError as error:
        return _fail(str(error))

    candidates = find_candidates(description, exclude=args.exclude)

    # Headers given on the command line (for example a login token) go on
    # every request.
    extra_headers = {}
    for item in args.header or []:
        name, _, value = item.partition(":")
        if not value:
            return _fail(f"--header must look like 'Name: value', got: {item}")
        extra_headers[name.strip()] = value.strip()
    for candidate in candidates:
        candidate.request.headers = {**extra_headers, **candidate.request.headers}
    if not candidates:
        print("This app has no actions that change data. Nothing to test.")
        return EXIT_OK

    config = Config(base_url=base_url, database_url=database_url, checks=[], schema=args.schema)
    database = Database(database_url, args.schema)
    results: list[Result] = []
    skipped: list[str] = []
    try:
        database.save_backup()
        runner = Runner(config, database, sender)

        # Try each action once. Keep the ones the app accepts and that
        # really change the database.
        touched: dict[str, set[str]] = {}
        for candidate in candidates:
            status, changed = runner.probe(candidate.request)
            if not status.startswith("2"):
                skipped.append(
                    f"{candidate.name}: the app answered {status} to the sample request"
                )
            elif not changed:
                skipped.append(f"{candidate.name}: it did not change the database")
            else:
                touched[candidate.name] = changed
                config.checks.append(
                    Check(
                        name=candidate.name,
                        request=candidate.request,
                        twice=candidate.should_be_repeatable or args.twice_all,
                        same_moment=args.same_moment,
                    )
                )

        # Two different actions that change the same table can get in each
        # other's way, so test those pairs together.
        singles = list(config.checks)
        pairs_left_out = 0
        for first, second in itertools.combinations(singles, 2):
            if not touched[first.name] & touched[second.name]:
                continue
            if sum(1 for check in config.checks if check.together) >= args.max_pairs:
                pairs_left_out += 1
                continue
            config.checks.append(
                Check(
                    name=f"{first.name} + {second.name}",
                    together=[first.request, second.request],
                )
            )
        if pairs_left_out:
            skipped.append(
                f"{pairs_left_out} more pair(s) of actions: over the --max-pairs limit"
            )

        _print_scan_plan(candidates, config.checks, skipped)

        for check in config.checks:
            results.extend(runner.run(check))
    except DatabaseError as error:
        return _fail(f"Database problem: {error}")
    finally:
        _leave_database_clean(database)

    if args.write:
        _write_settings_file(config, args.write)
        print(f"Saved these checks to {args.write}. Edit it to use real data.\n")

    if not config.checks:
        print("Nothing could be tested. See the skipped list above.")
        return EXIT_OK
    return _finish(results, args.markdown)


def _print_scan_plan(candidates, checks: list[Check], skipped: list[str]):
    print(f"Found {len(candidates)} action(s) that could change data.\n")
    if checks:
        print(f"Testing {len(checks)}:")
        for check in checks:
            tests = []
            if check.together:
                tests.append("together")
            if check.twice:
                tests.append("twice")
            if check.same_moment >= 2:
                tests.append(f"same moment x{check.same_moment}")
            print(f"  {check.name}  ({', '.join(tests)})")
        print()
    if skipped:
        print(f"Skipping {len(skipped)}:")
        for line in skipped:
            print(f"  {line}")
        print()
    not_repeated = [c.name for c in checks if not c.twice and not c.together]
    if not_repeated:
        print(
            "The twice test was not run on these, because they may be meant to do\n"
            "their work every time (use --twice-all to test them anyway):"
        )
        for name in not_repeated:
            print(f"  {name}")
        print()


def _request_as_dict(request) -> dict:
    data = {"method": request.method, "path": request.path}
    if request.json is not None:
        data["json"] = request.json
    if request.headers:
        data["headers"] = request.headers
    return data


def _write_settings_file(config: Config, path: str):
    checks = []
    for check in config.checks:
        if check.together:
            checks.append(
                {
                    "name": check.name,
                    "together": [_request_as_dict(r) for r in check.together],
                }
            )
        else:
            checks.append(
                {
                    "name": check.name,
                    "request": _request_as_dict(check.request),
                    "twice": check.twice,
                    "same_moment": check.same_moment,
                }
            )
    data = {
        "base_url": config.base_url,
        "database_url": config.database_url,
        "checks": checks,
    }
    Path(path).write_text(yaml.safe_dump(data, sort_keys=False))


def _leave_database_clean(database: Database):
    """Always leave the database exactly as we found it."""
    try:
        database.restore_backup()
        database.drop_backup()
    except DatabaseError:
        pass


# ----------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="twicecheck",
        description="Finds bugs that appear when a request arrives twice "
        "or when several arrive at the same moment.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="test the requests listed in a settings file")
    run.add_argument("config", nargs="?", default="twicecheck.yml")
    run.set_defaults(handler=run_command)

    scan = commands.add_parser(
        "scan", help="find the app's data-changing actions and test them all"
    )
    scan.add_argument("base_url", help="where the app is running, e.g. http://localhost:8000")
    scan.add_argument("--database-url", help="the app's test database")
    scan.add_argument("--schema", default="public", help="database schema (default: public)")
    scan.add_argument(
        "--openapi",
        default="/openapi.json",
        help="where the app publishes its description (default: /openapi.json)",
    )
    scan.add_argument(
        "--same-moment",
        type=int,
        default=10,
        help="how many copies to send at once (default 10)",
    )
    scan.add_argument(
        "--twice-all",
        action="store_true",
        help="run the twice test on every action, not only the ones that look repeatable",
    )
    scan.add_argument(
        "--max-pairs",
        type=int,
        default=10,
        help="most pairs of different actions to test together (default 10, 0 = none)",
    )
    scan.add_argument(
        "--header",
        action="append",
        metavar="'Name: value'",
        help="send this header with every request, e.g. a login token (can repeat)",
    )
    scan.add_argument("--exclude", metavar="REGEX", help="skip addresses matching this pattern")
    scan.add_argument("--write", metavar="FILE", help="save the checks it built to a settings file")
    scan.set_defaults(handler=scan_command)

    for command in (run, scan):
        command.add_argument(
            "--wait",
            type=float,
            default=30.0,
            help="seconds to wait for the app to start answering (default 30)",
        )
        command.add_argument(
            "--markdown",
            metavar="FILE",
            help="also write the report to FILE as Markdown (for pull request comments)",
        )

    args = parser.parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    sys.exit(main())
