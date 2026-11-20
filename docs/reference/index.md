---
title: Field-level reference
status: current
source: "docs/ENGINE.md:104-117 (freeze); docs/reference/*.md"
---

# Field-level reference

These pages list fields, formats and behaviour exactly, for people changing the engine or writing assets. Why things are built this way is in the [design](../design/problem.md) pages; how the engine works as a whole is in the [engine overview](../method/engine-overview.md); how to write assets step by step is in the [asset guides](../guides/assets/index.md).

| Page | What it covers | Read it when |
| --- | --- | --- |
| [library-layout.md](library-layout.md) | The asset library's directory tree, how versions and review status are computed, the reference-resource registry, the full type catalogue | Adding or changing a type or a reference resource; changing the loader or version computation; deciding where a file belongs in the library |
| [query-format.md](query-format.md) | Template fields, parameter types and the order defaults are taken in, `select`, the kinds of step (operator, script, `include`, `for_values`, `when`, `replaces`), a complete example from the shipped library | Writing or changing a template or a flow; changing how the compiler expands templates |
| [runners.md](runners.md) | Runner contract, process isolation, worker images and execution-host memory | Changing how jobs are dispatched |
| [operators.md](operators.md) | Every field of an operator registration, the `StepInput` / `StepOutput` interface, the rules for script steps | Writing or changing an operator or a script step; changing operator loading or the process pool |
| [checks.md](checks.md) | Check manifests and judging functions, how per-unit results are combined, what a run does with each outcome, the shipped checks | Writing or changing a check; changing where checks are placed or how outcomes are handled |
| [../method/compile-and-execute.md](../method/compile-and-execute.md) | The compile steps and the shape of a `needs_input` reply; execution (dependency order, cores, registration, receipt contents); reuse keys; failures | Changing the compiler, the executor, reuse keys or parallelism; finding out why a step was or was not reused |
| [delivery-and-save.md](delivery-and-save.md) | The summary of conclusions and primary results, the files and records delivered to the caller, frozen flow replay, workspace candidate measures and run records | Changing delivery or saving; finding out why a delivery has more or fewer files than expected |
| [data-and-workspace.md](data-and-workspace.md) | Identity-record fields and how product facts are set, object IDs and content hashes, importing external files, the workspace layout, dataset registrations | Changing registration, materialisation or external-set import; reading workspace records; adding a dataset |
| [operations.md](operations.md) | The MCP tools (ask, explain, run, detail, find, describe, catalog, compose, register_assets, register_operator), the client configuration, full inputs and replies of run and detail, refusal pages | Connecting an agent; changing the MCP server; finding out what the agent was given |
| [measure-parameters.md](measure-parameters.md) | A measure's `parameters:` map: levels, derived defaults, sources, whole bins, canonical ids and id parts, variants, golden references, what a refusal says | Writing or changing a measure or a variant; reading why a call was refused |
| [hic-input.md](hic-input.md) | How a Juicer `.hic` map is read: native recipes, conversion to cooler, which recipe a request gets | Registering `.hic` data; adding a recipe for a format |
| [tests-and-env.md](tests-and-env.md) | Which tests cover which behaviour, how a template's status is computed, the environment and lock file | Running tests or finding the test for a behaviour; reading a template's status; setting up the environment |
| [../TESTING.md](../TESTING.md) | Test tiers and how to run them | Before committing or merging |
| [../queries/glossary.md](../queries/glossary.md) | Every term the library uses, generated from `glossary/` | Naming something in an asset or a page |

Before handing work back or launching runs, go through the checklist for your task in [guides/assets/checklist.md](../guides/assets/checklist.md) (assets, interfaces, engine) or [evaluation/checklist.md](../evaluation/checklist.md) (questions and judging), and the table of pitfalls and what guards them in [guides/assets/pitfalls.md](../guides/assets/pitfalls.md).
