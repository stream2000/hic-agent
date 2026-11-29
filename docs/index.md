---
title: HiCAgent
status: current
source: "README.md; src/hicrun/USAGE.md; src/hicrun/__init__.py"
---

# HiCAgent

HiCAgent gives AI agents Hi-C analyses whose steps are already verified. The runtime, `hicrun`, is plain Python with
a command line, `hic`. It reads a flat asset set (measures, verified queries, recipes and the images they run in) and
runs each registered recipe in its registered image. Nothing is compiled and there is no plan step.

- A **verified query** answers one type of question end to end. Its result answer block gives the reading of each
  sub-question it runs; its `REPORT.md` holds that block and every table.
- A **measure** is one defined quantity. Its recipe calls the standard tool in a registered image; every parameter
  has a default, a level and a source; its `CARD.md` is the full record of the call.
- A **compare** tests one value between conditions using the dataset's registered design: independent units,
  strata and pairs.

Every call the agent makes writes its result, `RESULT.md` in the call's folder, and prints it whole when it ends:
its status, the problems to handle, the key choices, where the answer is and which file holds what. The run log,
`<work>/RUNLOG.md`, lists the calls, one line each.

Every job is recorded in the ledger (`src/hicrun/ledger.py`): recipe and image digests, inputs, parameters and output
digests. What an agent reads first is `src/hicrun/USAGE.md`.

## Measures

How the asset set designs its measures (one meaning per name, measure-owned settings, sourced parameters, golden
references, robustness readings beside the primary, method notes, families), with the goal each rule serves and the
evidence for it, is in the asset set's `sets/light/MEASURE-DESIGN.md`; how to write one is its
`sets/light/AUTHORING.md`.

## Interaction

What the agent is shown at each step, what it decides there and why, with the name of each output (task prompt,
asset definition page, call result, result answer block, …), is in [interaction design](interaction-design.md).

## Evaluation

How the runtime is evaluated against a coding agent working on its own is in the [evaluation](evaluation/index.md)
section, starting with [how we score](evaluation/scoring.md).

## Chinese mirrors

Chinese versions of the main documents are in [zh/](zh/index.md). The English is canonical; each mirror names the
source blob it follows, and `scripts/docs/zh_status.py` lists the stale ones.
