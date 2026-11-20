---
title: HiCAgent
status: current
source: "README.md; docs/design/claims.md; docs/design/contribution.md; docs/design/asset-layers.md"
---

# HiCAgent

HiCAgent is an engine and a library of analysis definitions for Hi-C data, used by AI agents; each measure in the library is checked against a direct run of the standard tool. A user asks a question in one sentence ("after CTCF depletion, how many boundaries remain, and do they recover?"). The agent finds a question template that answers it, the engine compiles it against the user's registered dataset, runs it end to end with the checks its steps need, and delivers the conclusions with the evidence and a methods text traceable to a receipt. When no template fits, the agent composes one from the library's measures and operators; the engine runs and saves it, and workflows that prove themselves are promoted into the library for the next request.

The point is that what accumulates is executable: the engine runs a checked definition of how each quantity must be computed, instead of handing a model expert documentation to read and redo. In database terms, the library is a semantic layer for Hi-C, with statistical validity and data identity added ([design/contribution.md](design/contribution.md)).

## How an agent uses it

The engine has one interface, the same in Python and over MCP:

- **ask** records the request and matches it to the question templates; **explain** compiles a plan and shows every
  parameter's value and where it came from, without computing; **run** runs the explained plan; **detail** reads the
  receipt, steps, checks, verdict cards and slices of delivered tables.
- **find**, **describe** and **catalog** list and look up the dataset's facts, the questions and the measures.
- **compose** plans and runs measures chosen by name, for requests no template answers.

The full list, with the client configuration, is in [reference/operations.md](reference/operations.md).

## Three asset layers

| Layer | Holds |
| --- | --- |
| **Operators** | How a quantity is computed: one step each, calling mature libraries (cooltools, cooler) or published lab pipelines such as CustardPy |
| **Measures** | What makes a number an answer: the definition, baselines, primary reading and verdict rule of each quantity, written once and shared by every question |
| **Questions** | What a kind of question needs: which measures, which parameters, how the answer is read |

See [design/asset-layers.md](design/asset-layers.md). The question templates this release ships are listed in the [library catalogue](queries/index.md). The library at this commit:

<!-- generated:library-counts -->
Counted from the core and lab sets in `assets/sets/` by `scripts/docs/gen_docs.py`.

| Item | Count |
|---|---:|
| Queries (question templates) | 6 |
| Measures | 80 |
| Qualifiers | 1 |
| Verdict rules | 1 |
| Fragments | 108 |
| Operators | 130 |
| Operators with a recorded reference (`reference:`) | 130 |
| Operators that run a published tool in a container (`container:`) | 8 |
| Operators that run a script in their own image (`interpreter:`) | 6 |
| Library checks | 9 |
| Glossary terms | 106 |
<!-- /generated -->

## Where to start

| You want to | Read |
| --- | --- |
| Run an analysis | The repository README (install, configure, run a query; the six question templates need the `lab` asset set, `--asset-sets lab`), then [method/engine-overview.md](method/engine-overview.md) and the [library catalogue](queries/index.md) |
| Write or change assets | [guides/assets/index.md](guides/assets/index.md), then the [field-level reference](reference/index.md) |
| Understand why it is built this way | [design/problem.md](design/problem.md), [design/claims.md](design/claims.md), [design/principles.md](design/principles.md), [design/decisions.md](design/decisions.md) |
| Evaluate it, or read the evaluation | [evaluation/index.md](evaluation/index.md): the main comparison is the first request, engine with the general library against a coding agent with nothing; the second request is a control |
| Know what this release contains and lacks | [release/0.1.0.md](release/0.1.0.md) and [design/roadmap.md](design/roadmap.md) |
| Write documentation | [guides/contributing-docs.md](guides/contributing-docs.md) |

Code and documentation are released together under the Apache License 2.0.
