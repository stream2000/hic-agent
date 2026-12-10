---
title: Overview
status: current
source: "README.md; src/hicrun/cli.py; src/hicrun/serve/"
---

# HiCAgent

HiCAgent is a command-line tool, `hic`, and a library of Hi-C analyses that AI coding agents call. You ask a question
about your contact maps in plain words; your coding agent (Claude Code, Codex or another agent with a shell) finds the
analyses that answer it, runs them with `hic`, reads the result pages and writes the answer. It works on `.mcool`,
`.cool` and Juicer `.hic` maps, on the machine that holds them (a lab server or a workstation; a Mac to try it).

Once it is installed, start your agent in your project folder and say what you want, for example:

```text
My maps are in ~/data/hic (mm10): UT is untreated, IAA is after auxin, two independent replicates each. What changes after auxin?
```

[Quick start](quickstart.md) follows one such question to its answer; [Examples](examples.md) shows more.

## Where to go

| I want to… | Read |
|---|---|
| install it and see a first result | [Install](install.md), then [Quick start](quickstart.md) |
| see what people ask and what comes back | [Examples](examples.md) |
| analyse my own contact maps | [Your own data](your-data.md) |
| understand what a call printed | [Reading a result page](results.md) |
| see which analyses exist | [Finding an analysis](analyses.md) |
| use it from the app on my laptop (Claude Code, Codex, the Claude desktop app) | [From your laptop's app](serve.md#from-your-laptops-app) |
| run it on a shared server for colleagues who do not use a terminal | [From your laptop, or as a service](serve.md) |
| find an old run, write its methods, hand it to a colleague | [Coming back and replaying](reproduce.md) |
| change a default or a decision tree | [Defaults and the library](customize.md) |
| look up a command | [Commands](commands.md) |
| fix a problem | [FAQ and troubleshooting](faq.md) |
| cite it, or see how it is evaluated | [Evaluation and citation](evaluation.md) |

## What it solves

An agent that writes its own Hi-C scripts makes many small data-dependent choices on the fly: which eigenvector is the compartment
track on each map, whether to re-call boundaries on every map or read them at fixed positions, whether to read a loop
on the same counts that selected it. Each choice looks reasonable on its own; together they can reverse a conclusion,
and nothing warns.

In HiCAgent each such choice is made inside an analysis, by a **decision tree** stored with its definition: a
default with its source, a default with its reason, a check computed on your data, or two answers side by side. Each analysis runs a standard tool (cooltools, cooler, Juicer, TADCompare, diffHic,
CustardPy and others) in a fixed container image and is checked against a direct run of that tool. The **result
page** of every call prints the problems found and how each data-dependent choice was settled, above the numbers, so
you review the few choices that decide the conclusion instead of reading scripts.

## How it fits with your agent

<figure class="flow">
<svg viewBox="0 0 360 500" role="img" aria-labelledby="flow-title" xmlns="http://www.w3.org/2000/svg">
  <title id="flow-title">From a question to a result page</title>
  <defs><marker id="arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L8,4 L0,8 z" fill="currentColor"/></marker></defs>
  <g fill="none" stroke="currentColor" stroke-width="1">
    <rect x="40" y="8" width="280" height="38" rx="3"/>
    <rect x="40" y="80" width="280" height="52" rx="3"/>
    <rect x="40" y="166" width="280" height="52" rx="3"/>
    <rect x="40" y="252" width="280" height="52" rx="3"/>
    <rect x="40" y="338" width="280" height="52" rx="3"/>
    <rect x="40" y="430" width="132" height="62" rx="3"/>
    <rect x="188" y="430" width="132" height="62" rx="3"/>
    <path d="M180 46 V78" marker-end="url(#arrow)"/>
    <path d="M180 132 V164" marker-end="url(#arrow)"/>
    <path d="M180 218 V250" marker-end="url(#arrow)"/>
    <path d="M180 304 V336" marker-end="url(#arrow)"/>
    <path d="M120 390 V428" marker-end="url(#arrow)"/>
    <path d="M240 390 V428" marker-end="url(#arrow)"/>
    <path d="M40 461 H18 V106 H38" stroke-dasharray="3 3" marker-end="url(#arrow)"/>
  </g>
  <g fill="currentColor" text-anchor="middle" font-size="13">
    <text x="180" y="32">Your question, in plain words</text>
    <text x="180" y="102">Coding agent</text>
    <text x="180" y="188">hic</text>
    <text x="180" y="274">Analysis in the library</text>
    <text x="180" y="360">Standard tool in a fixed image</text>
    <text x="106" y="453">Result page</text>
    <text x="254" y="453">Call log</text>
  </g>
  <g fill="currentColor" text-anchor="middle" font-size="11" opacity="0.72">
    <text x="180" y="121">plans, composes, interprets</text>
    <text x="180" y="207">find · read the definition · call</text>
    <text x="180" y="293">parameters with sources · decision trees</text>
    <text x="180" y="379">cooltools, Juicer, TADCompare, …</text>
    <text x="106" y="471">problems · choices</text>
    <text x="106" y="485">· numbers</text>
    <text x="254" y="471">every job recorded,</text>
    <text x="254" y="485">replays need no agent</text>
  </g>
</svg>
<figcaption>Your question goes to your coding agent. The agent uses <code>hic</code> to find an analysis, read its definition and call it. The analysis settles its data-dependent choices by its decision trees and runs a standard tool in a fixed container image. The call returns a result page, which the agent reads before using the numbers, and adds every job to the call log, from which the run can be replayed without the agent.</figcaption>
</figure>

/// details | What your agent runs: three kinds of call

Each prints its result page when it ends and adds one line to the run log.

| Call | Command | What it does |
|---|---|---|
| analysis | `hic measure` | computes one defined quantity with a standard tool; every parameter has a default and a source |
| composite analysis | `hic query` | answers one kind of question end to end by combining analyses, with the checks and data-dependent choices it declares |
| comparison | `hic compare` | tests one value between conditions over the dataset's design (replicates, strata, pairs) |

///

/// details | The three routes: your agent's chat, the app on your laptop, a browser

HiCAgent is installed on the machine that holds the maps, and your agent runs there. There are three routes: your
coding agent's chat on that machine (recommended; the installer gives the agent a skill that points it at `hic`);
the app on your laptop, through `hic serve`'s MCP endpoint and one SSH tunnel; and a browser, through `hic serve`'s
Submit page and session pages, for colleagues who do not use a terminal ([Install](install.md) says what the agent
can do on each). The same commands also run by hand, and `import hicrun` gives them in Python.

///

/// details | Terms used in these pages

| Term | What it is | Where you see it |
|---|---|---|
| analysis | one defined quantity, computed by a standard tool in a fixed container image | `hic measure <name>`; `[measure]` in `hic describe` |
| composite analysis | several analyses that answer one kind of question end to end | `hic query <name>`; `(query)` in `hic list` |
| comparison | one value tested between conditions over the dataset's independent biological replicates | `hic compare`; `comparison.tsv` |
| call | one run of `hic measure`, `hic query` or `hic compare`, with its own folder and result page | a numbered line of `RUNLOG.md` |
| job | one analysis script run on one input in its container; a job with the same inputs, parameters and image is reused | `jobs.tsv`; the call log (`hic ledger`) |
| session | one question with its calls and its answer | `session <id>` in `hic history` |
| dataset | a set of contact maps described once: which file is which sample, condition and replicate | `hic datasets`; the dataset file `~/.hicagent/registry/<name>.yaml` |
| result page | what a call prints when it ends: problems, choices, result, files | `RESULT.md` |
| value | one number a call computed | a row of the result table, headed `reading \| value \| basis or range` |
| problem | what stops a value from being read as it is, with what to do | `## Problems`; `PROBLEMS.md` |
| data-dependent choice | a choice in an analysis where defensible options can lead to different conclusions | `## Choices`; `F1 open` for one the call left open |
| decision tree | how the library settles a data-dependent choice: a default with its source or reason, a check on the data, or both answers side by side | `(default, a decision)`, `(default, the data decide)` |
| project folder | the folder where you run `hic` or your agent; results go into `./hic` inside it | `<work>` in the output |

///

**Next:** [Install](install.md).
