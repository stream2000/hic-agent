---
title: Metrics
status: current
source: "docs/BENCH.md:71-95"
---

# Metrics

**Base conclusions on these two primary metrics alone.**

| Metric | How it is measured |
| --- | --- |
| Whether conclusions are correct | Judge each conclusion as correct, incorrect, undelivered, or pending judgment. Report raw counts. Give a specific reason for pending judgments and list program errors separately. Neither counts as zero. Do not say which arm is more accurate if judgments are still pending |
| What each request cost | Wall time runs from start to finish of the systemd unit, measured the same way in both arms. Later judging time is excluded. Task cost is the model gateway's recorded usage per request multiplied by the frozen rate card. Price input, output, cache writes, and cache reads separately instead of relying on total tokens. List compute core-time (unit CPU usage) separately |

Report the cost of accumulating assets separately, including the first run and the model cost of preparing the review recipe at promotion. It does not count towards second-request cost and must be reported at actual cost.

**Diagnostic metrics only help identify causes.**

| Metric | How it is measured |
| --- | --- |
| Interaction overhead | Total duration minus computation time |
| Computation time | In the engine arm, take the union of job execution intervals in the receipt, avoiding double counting parallel jobs. In the coding-agent arm, take the union of tool-call intervals in which it runs analysis scripts in the shell. State the different measurements in the report |
| Number of turns, tool calls, and reads of the engine source | Harness streaming records |
| Human intervention | Count scheduled stage replies and unscheduled additional intervention separately |
| Whether a retained workflow matched | In the engine arm's second request, check whether Run used the workflow saved from the first request or promoted to the library. Check whether only parameters changed or the workflow was rewritten |
| Whether reuse was correct | Check whether the coding agent delivered results directly with old parameters hardcoded in the old script, or the engine arm reused a step that needed recomputation. Indicate for each error whether it came from using something stale |
| Decision basis, differences, and stability | Basis → choice → actual execution → effect. Distinguish analysis choices, interpretations, calculations, and reruns of the implementation. Report unchecked items and use the raw evidence. [JUDGING.md](judging.md) |

"No more than five minutes excluding computation" and "one or two Find calls and one Run call per stage" are references for the ideal path. Passing does not depend on them.
