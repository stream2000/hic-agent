---
title: HiCAgent
status: current
source: "README.md; src/hicrun/USAGE.md; src/hicrun/__init__.py"
---

# HiCAgent

HiCAgent is a command-line tool, `hic`, and a library of Hi-C analyses that AI coding agents call. The tool
(`hicrun`, plain Python) reads the library (analysis definitions, the scripts that run them and the container images
they run in) and runs each analysis in its registered image. Nothing is compiled and there is no plan step.

- An **analysis** (run with `hic measure`) computes one defined quantity. Its script calls the standard tool in a
  registered image; every parameter has a default, a level and a source; its `CARD.md` is the full record of the call.
- A **composite analysis** (run with `hic query`) answers one kind of question end to end by combining analyses. Its
  result page gives the reading of each part, with the checks and the data-dependent choices it declares; its
  `REPORT.md` holds every line in full and every table.
- A **comparison** (run with `hic compare`) tests one value between conditions using the dataset's registered design:
  independent biological replicates, strata and pairs.

Every call the agent makes writes its result page, `RESULT.md` in the call's folder, and prints it whole when it
ends: its status, the problems to handle, the key choices, where the answer is and which file holds what. The run
log, `<work>/RUNLOG.md`, lists the calls, one line each.

Every job is recorded in the ledger (`src/hicrun/ledger.py`): the analysis script and image digests, inputs,
parameters and output digests. What an agent reads first is `src/hicrun/USAGE.md`.

## Install

One line, requirements, the light and full editions, uninstall and building from a clone: [install](install.md).

## Analyses

How the library designs its analyses (one meaning per name, settings owned by the analysis, parameters with sources,
references computed by the standard tool, robustness readings beside the main one, method notes, analysis keywords),
with the goal each rule serves and the evidence for it, is in the library's `MEASURE-DESIGN.md`; how to write one is
its `AUTHORING.md`.

## Interaction

What the agent is shown at each step, what it decides there and why, with the name of each output (task prompt,
definition page, result page, decision page, …), is in [interaction design](interaction-design.md).

## Evaluation

How HiCAgent is evaluated, with and without HiCAgent on the same coding agent, and where the questions, rubrics and
run trajectories are published: [evaluation](evaluation.md).

## Chinese mirrors

Chinese versions of the main documents are in [zh/](zh/index.md). The English is canonical; each mirror names the
source blob it follows, and `scripts/docs/zh_status.py` lists the stale ones.

## Running as a service

`hic serve` on the machine that holds the data, the MCP endpoint and its tools, handing a question over or running the
analysis from your own agent: [running as a service](serve.md).

## Changing the library

A definition that does not fit your data, a decision tree to change, a new analysis: [changing the library](assets.md).
