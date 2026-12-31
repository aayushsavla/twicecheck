# Benchmark: real bugs from public projects

Does twicecheck catch bugs that really happened? Each case here comes
from a real, fixed bug in a public project.

**These are rebuilt copies, not the original projects running.** Each
rebuilt case is a small app with two addresses: one with the code pattern
from before the real fix, one with the pattern from after it.

A case counts as **caught** when twicecheck reports the real bug's harm on
the copy with the bug, and does not report that harm on the copy with the
fix.

## Results so far: 8 of 10 caught

| # | Real bug | What went wrong | Result |
|---|----------|-----------------|--------|
| 1 | [polarsource/polar #14016](https://github.com/polarsource/polar/pull/14016) | Two requests at the same moment both saw "no row yet" and both inserted. A database rule stopped the duplicate, but the losing request failed with a raw error. | **Caught** |
| 2 | [polarsource/polar #14370](https://github.com/polarsource/polar/pull/14370) | The code expected to lose that kind of race and tried to recover, but the failed insert had broken the database transaction, so the recovery failed too. | **Caught** |
| 3 | [medusajs/medusa #2341](https://github.com/medusajs/medusa/pull/2341) | Two cart completions at the same moment: one created the order, the other failed, and its error handler deleted the tax lines of the cart that now had an order. | **Caught** (data loss reported). The fixed copy is still reported for a server error, because after the fix the losing request still fails. |
| 4 | [polarsource/polar #13429](https://github.com/polarsource/polar/pull/13429) | Two checkout confirmations at the same moment both charged the card before the database stopped the second one. | **Missed.** The harm is a second card charge at an outside payment company. twicecheck only sees the database, so the buggy and fixed copies look the same to it. |
| 5 | [polarsource/polar #14199](https://github.com/polarsource/polar/pull/14199) | Two different requests: changing a member's role and transferring ownership to that member at the same moment could leave an organisation with no owner. | **Caught**, by the together test, which was built because this case was first a miss. |
| 6 | [saleor/saleor #17776](https://github.com/saleor/saleor/pull/17776) | Completing a checkout and reporting a payment event at the same moment raced with each other. | **Not rebuilt, counted as a miss.** The real fix is too tangled to copy faithfully in a small app, so there is no evidence the tool catches it. |
| 7 | [medusajs/medusa #18033](https://github.com/medusajs/medusa/pull/18033) | A password reset token meant to work once was accepted by every request that used it at the same moment. | **Caught**, by counting successes: more copies succeeded together than one by one. This check was added because of this case. |
| 8 | [medusajs/medusa #18597](https://github.com/medusajs/medusa/pull/18597) | Stock adjustments at the same moment read the same number and overwrote each other, so updates were lost. | **Caught** |
| 9 | [saleor/saleor #19889](https://github.com/saleor/saleor/pull/19889) | Two adds of the same product at the same moment each created their own checkout line. | **Caught** |
| 10 | [mastodon/mastodon #37879](https://github.com/mastodon/mastodon/pull/37879) | Two posts with the same idempotency key at the same moment both passed the "seen this key?" check and both created a post. | **Caught** |

Cases 1 to 5 and 7 to 10 are rebuilt and checked automatically. Case 6 is
listed from reading the real fix only.

## How to read this number

- **The cases were picked by hand.** They came from searching merged fixes
  in Polar, Saleor, Medusa and Mastodon for words like "race", "duplicate"
  and "concurrent", then choosing ones with different causes. Cases 7 to 10
  were picked after the tool already existed, so they lean towards bugs of
  the kind the tool is built for. This is not a random sample.
- **Small copies are easier than real projects.** A copy keeps the buggy
  pattern and drops everything around it.
- **The originals are in several languages** (Python, TypeScript, Ruby).
  All copies are rebuilt in Python.
- **Three cases changed the tool.** Cases 1, 5 and 7 were misses when
  first tried, and the tool was extended to catch them.

A fair summary: the tool catches the common check-then-act and
read-then-write patterns in small copies of real bugs. For the tool run against a full real
project, see [the real project run](../docs/real-project-run.md).

## What the misses say

- **Harm outside the database** (case 4) needs a stand-in for the outside
  service that counts calls.
- **Large real fixes** (case 6) cannot be judged with small copies. The
  honest test is running the tool against the real project.

## What building this taught the tool

Case 1 exposed two gaps, both now fixed:

- The tool only compared database contents, so it passed an app that
  crashed under same-moment load as long as the data stayed correct. It
  now also reports server errors that only appear under same-moment load.
- It raised a false alarm on the fixed copy when the surviving row got
  ID 2 where it expected ID 1. Columns the database numbers by itself are
  now left out of comparisons.

Case 5 was a miss at first, because the tool could only send copies of one
request. That led to the together test: two different requests at the same
moment must leave a result that one of the two one-after-the-other orders
also gives.

Case 7 was a miss at first too: every copy carried the same new password,
so the database ended up the same. The tool now also counts how many
copies succeed. Identical requests may be refused more often under load,
but must never be accepted more often than one by one.

## A note on timing

Timing bugs do not show on every try. On a slower machine only one or two
of ten requests may collide. The tool repeats the same-moment test (10
tries by default, 25 in this benchmark) and stops at the first failure.
A pass means "not seen in that many tries", not proof.

## Run it

```bash
docker compose -f benchmark/docker-compose.yml up -d --build
python benchmark/verify.py
```

Expected last line: `18 of 18 checks matched.` (That means every rebuilt
copy gave the result recorded above, including the miss in case 4.)
