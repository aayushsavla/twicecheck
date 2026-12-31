# Benchmark: real bugs from public projects

Does twicecheck catch bugs that really happened? Each case here copies the
code pattern of a real, fixed bug from a public project.

**These are rebuilt copies, not the original projects running.** Each case
is a small app with two addresses: one with the code pattern from before
the real fix, one with the pattern from after it. A case counts as
**caught** only when twicecheck reports the copy with the bug and passes
the copy with the fix.

## Results so far

| # | Real bug | What went wrong | Caught? |
|---|----------|-----------------|---------|
| 1 | [polarsource/polar #14016](https://github.com/polarsource/polar/pull/14016) | Two requests at the same moment both saw "no row yet" and both inserted. A database rule stopped the duplicate, but the losing request failed with a raw error. | Yes |

**1 of 1 caught.** More cases are being added. Misses will be listed here
too, with the reason.

## What building this taught the tool

Case 1 exposed two gaps, both now fixed:

- The tool only compared database contents, so it passed an app that
  crashed under same-moment load as long as the data stayed correct. It
  now also reports server errors that only appear under same-moment load.
- It raised a false alarm on the fixed copy when the surviving row got
  ID 2 where it expected ID 1. Columns the database numbers by itself are
  now left out of comparisons.

## Run it

```bash
docker compose -f benchmark/docker-compose.yml up -d --build
twicecheck run benchmark/cases.yml --wait 90
```

Expected last line: `2 test(s): 1 bug(s) found, 1 passed, 0 could not be judged.`
