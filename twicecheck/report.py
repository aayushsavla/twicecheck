"""Turns the results into something a person can read."""

from __future__ import annotations

from .checks import BUG, PASS, UNSURE, Result

LABEL = {PASS: "PASS", BUG: "BUG FOUND", UNSURE: "COULD NOT JUDGE"}


def as_text(results: list[Result]) -> str:
    lines = []
    for result in results:
        lines.append(f"[{LABEL[result.verdict]}] {result.check_name} ({result.test} test)")
        lines.append(f"    {result.summary}")
        if result.statuses:
            lines.append(f"    App answered: {result.statuses}")
        for detail in result.details:
            lines.append(f"    {detail}")
        if result.reproduce:
            lines.append("    How to see it yourself:")
            number = 0
            for step in result.reproduce:
                if step.startswith("    "):
                    lines.append(f"    {step}")
                else:
                    number += 1
                    lines.append(f"      {number}. {step}")
        lines.append("")

    bugs = sum(r.verdict == BUG for r in results)
    unsure = sum(r.verdict == UNSURE for r in results)
    passed = sum(r.verdict == PASS for r in results)
    lines.append(
        f"{len(results)} test(s): {bugs} bug(s) found, {passed} passed, "
        f"{unsure} could not be judged."
    )
    return "\n".join(lines)


def as_markdown(results: list[Result]) -> str:
    """The same report, formatted for a comment on a GitHub pull request."""
    bugs = [r for r in results if r.verdict == BUG]
    lines = ["## twicecheck report", ""]
    if bugs:
        lines.append(f"**{len(bugs)} bug(s) found** in {len(results)} test(s).")
    else:
        lines.append(f"No bugs found in {len(results)} test(s).")
    lines += ["", "| Result | Check | Test |", "| --- | --- | --- |"]
    for result in results:
        lines.append(
            f"| {LABEL[result.verdict]} | {result.check_name} | {result.test} |"
        )

    for result in bugs:
        lines += ["", f"### {result.check_name} ({result.test} test)", ""]
        lines.append(result.summary)
        if result.statuses:
            lines.append(f"\nApp answered: {result.statuses}")
        lines += ["", "```"]
        lines += result.details
        lines += ["```", "", "How to see it yourself:", ""]
        number = 0
        for step in result.reproduce:
            if step.startswith("    "):
                lines += ["", "```bash", step.strip(), "```", ""]
            else:
                number += 1
                lines.append(f"{number}. {step}")
    return "\n".join(lines) + "\n"
