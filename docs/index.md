---
title: HiCAgent
status: current
source: "README.md; src/hicrun/USAGE.md; src/hicrun/__init__.py"
---

# HiCAgent

HiCAgent gives AI agents Hi-C analyses whose steps are already verified. The runtime, `hicrun`, is plain Python with
a command line, `hic`. It reads a flat asset set (measures, verified queries, recipes and the images they run in) and
runs each registered recipe in its registered image. Nothing is compiled and there is no plan step.

- A **verified query** answers one type of question end to end. It writes a `REPORT.md` in which every number links
  to its table and to the definition behind it.
- A **measure** is one defined quantity. Its recipe calls the standard tool in a registered image; every parameter
  has a default, a level and a source; it writes a `CARD.md` with the values, the facts to read and the limits.
- A **compare** tests one value between conditions using the dataset's registered design: independent units,
  strata and pairs.

Every job is recorded in the ledger (`src/hicrun/ledger.py`): recipe and image digests, inputs, parameters and output
digests. What an agent reads first is `src/hicrun/USAGE.md`.

## Evaluation

How the runtime is evaluated against a coding agent working on its own is in the [evaluation](evaluation/index.md)
section, starting with [how we score](evaluation/scoring.md).
