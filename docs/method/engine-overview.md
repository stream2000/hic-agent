---
title: Engine overview
status: current
source: "docs/ENGINE.md:1-81 (freeze); lab note on layered agent pages (staged); src/hicagent/{api,mcp_server,finding,planning,executor}.py; assets/sets/core/assetset.yaml; assets/sets/core/tools/find_short.py"
---

# Engine overview

Read this before changing the engine, writing assets (templates, operators, checks, types) or starting runs. It holds only what everyone needs first; details are in the [reference](../reference/index.md) pages. Why the engine is built this way is in [design](../design/problem.md); the shipped questions are in the [library catalogue](../queries/index.md); how a saved workflow enters the library is in [promotion](../guides/assets/promotion.md).

## Three parts

1. **The asset library**: the `assets/` directory. It holds question templates, measures, fragments, operators and checks, plus the type catalogue, the parameter vocabulary, the glossary and the registry of reference resources ([design/asset-layers.md](../design/asset-layers.md)).
2. **The engine**: the Python package `hicagent` (`src/hicagent/`). It reads dataset registrations, compiles and executes templates, writes receipts, and publishes successful measure definitions in the workspace's writable layer. It never writes into the asset set.
3. **The workspace**: a directory that belongs to one dataset and is kept across runs. It holds the dataset's registered data, identity records and receipts; records across runs and reusable intermediate results live here.

The boundaries are strict: the library holds no user data, the workspace holds no judging code, and Hi-C knowledge lives in the library. The engine follows the templates and the registrations.

### Terms

| Term | Name in code | Meaning |
| --- | --- | --- |
| Dataset | dataset | One registration file: the sample table, each file's metadata and hash, condition aliases and default conventions ([reference/data-and-workspace.md](../reference/data-and-workspace.md)) |
| Object, object ID | object, object id | A piece of data registered in the workspace, and the name the engine gives it |
| Type | type | A name in the type catalogue (`types/`); steps connect by type |
| Identity record | identity | The record beside each object: type, content hash, facts, provenance, labels |
| Fact | fact | A checkable statement about an object, with its source |
| Operator | operator | One analysis step in the library, registered with input and output types, parameters and the checks it brings ([reference/operators.md](../reference/operators.md)) |
| Check | check | A step that verifies a precondition; its result is pass, mismatch or unchecked ([design/checks.md](../design/checks.md)) |
| Measure | measure | The definition of one quantity: how it is computed, its baselines, primary reading and verdict rule, shared by every question ([design/asset-layers.md](../design/asset-layers.md)) |
| Question template (query) | query | An explicit, flat list of steps that answers one kind of analysis question ([reference/query-format.md](../reference/query-format.md)). In this library a template names its measures and its steps are generated from them |
| Fragment | fragment | A sequence of steps that can only be included, never run alone (`assets/fragments/<name>/fragment.yaml`); steps used by two or more templates are written once as a fragment |
| Flow | flow | A template file outside the library, written by the agent and handed to "run" |
| Script step | script step | A step in a flow that the agent wrote itself, with declared input and output types and parameters; marked unreviewed ([reference/operators.md](../reference/operators.md)) |
| Compile | compile | What "run" does before computing: expand, check, order the steps ([compile-and-execute.md](compile-and-execute.md)) |
| Reuse key | reuse key | The identity of one computation; if a product with this key is registered, the step is skipped |
| Run | run | One call of "run"; every run has a run ID and a receipt |

## Operations

The engine has one interface. Over MCP an agent calls **ask** (record the request and match it), **explain** (compile
and store a plan without computing), **run** (run the explained plan) and **detail** (read the results); **find**,
**describe** and **catalog** are for discovery, and **compose** plans measures chosen by name. The Python interface
(`Workspace`) has the same methods; the MCP server adds a `dataset` argument and returns text. When a ready template
matches, an analysis takes four calls: ask, explain, run, detail. The tools, their arguments and the client
configuration are in [reference/operations.md](../reference/operations.md).

- **Find** with the user's request (`question`) returns the first page: this dataset's hard facts, the runs already made, and every question and measure in one line each (fixed order, nothing ranked; `catalog(kind=...)` has the full rows and filters). A name is looked up with `describe(names=[…])`; a chosen question is planned with `ask(…, query=<name>)` and `explain`. A reply over 40,000 characters is kept whole in a file in the workspace and the reply is a short index of it.
- **Run** takes a template name with parameters, or a flow. It compiles first and computes only if compilation passes, then delivers the files, writes the receipt and retains the confirmed sources for replay. Its status is one of `completed`, `running` (a `wait` ran out before the computation finished), `needs_input` (compilation found problems, all listed at once), `stopped` (a check measured a mismatch during computation), `failed` (a step or the delivery failed) or `partial` (a step failed on a fault of its own code; everything else was computed and delivered, and the receipt's `failed_steps` says which quantities are missing). A step whose data cannot give a result (an operator raising a `data_unavailable` error, for example a downsampling target that is too shallow) is not a failure: only the branch that depends on it stops, the run stays `completed`, and the receipt's `unavailable` says which steps and why ([compile-and-execute.md](compile-and-execute.md)).
- **Detail** reads one run or object: the receipt summary, the expanded steps, per-job records, statistics, per-unit check results, the full verdict cards and slices of delivered tables.

Full inputs and replies, size budgets, parameter comparison (`compare_with`) and how a segmented request continues from the previous segment are in [reference/operations.md](../reference/operations.md).

### Python interface

```python
import hicagent
ws = hicagent.open_workspace("example", root=None, assets_dir=None, registry_dir=None, previous=None)
ws.ask(question, request, query=None, params=None)          # -> request_id, matches, choices
ws.explain(request_id=None, query=None, flow=None, params=None, provide=None, accept=None,
           external_sets=None, name=None)                    # -> plan_id, resolved values, decisions
ws.run_plan(plan_id, choices=None, wait=None)                # runs exactly the explained plan
ws.find(question="")
ws.describe(name)
ws.catalog(kind, family=None, needs=None, verdict=None, keywords=None)
ws.run(query=None, flow=None, params=None, provide=None, plan_only=False, accept=None,
       wait=None, question=None, name=None, external_sets=None, compare_with=None)
ws.detail(run_id=None, object_id=None, section=None, check=None, page=0, page_size=20, wait=None,
          step=None, path=None, columns=None, where=None, measure=None)
```

- `run` writes the delivered files under `result/<template name>/` in the caller's current directory (receipt fields `delivery_folder` and `delivery_directory`, the absolute directory the reply's `result/…` paths are relative to). The same request (template, parameters and `compare_with` all equal) writes back to the same directory; a different request does not overwrite and uses `<template name>-2`, `-3` and so on. Tables are delivered as TSV; Parquet stays in the workspace objects and `index.json` points to it.
- Code that does not go through the engine (for example the agent calling cooler in a shell) leaves no record and its products have no object IDs. To bring an external interval file into the engine, declare it as an external set ([reference/data-and-workspace.md](../reference/data-and-workspace.md)).

## What the agent reads: layered pages

An agent makes a sequence of decisions, and each decision has its own page. The engine gives the page that decision needs and says on every page where the next layer is, so nothing has to be read in advance and nothing is out of reach. The layers scale with the library: the first page stays short however many templates exist, and the full text of any one asset is one call away.

| Decision | Page | How to get it |
| --- | --- | --- |
| Which question answers this request? | The first page: dataset facts and every question and measure in one line each (what it answers or is, its measures or unit, whether it runs here; fixed order, nothing ranked); the full rows when needed | `find(question=<the user's words>)`; `catalog(kind="questions")` for full rows |
| Can it run here, and how are the parameters filled? | The plan: each value and where it comes from, what is missing, the compile result | `ask(…, query=<question>, params=…)`, then `explain` |
| What exactly is one parameter or input? | The usage card: inputs (type, selection), parameters (type, default, basis, options), what it delivers one line per measure, switches, limits | `describe(names=[<question>])` |
| Which tables and outputs does it deliver? | Every delivered table with its columns and rows to take, and the outputs with their types | `describe(names=["<question>:delivers"])` |
| Should this method be trusted, and how does it differ from the original pipeline? | An operator's methods and provenance: its original script, what is the same and what differs, the papers | `describe(names=["<operator>:methods"])` |
| How do I compose my own flow? | The flow outline and the include interface; authoring and script notes | `describe(names=["<question>:outline"])`, `:include`; `describe(names=["authoring"])`, `describe(names=["script"])` |
| No template fits: which measures exist? | The measure vocabulary, grouped by family, with how users name each measure | `measures()`, then `compose(measures=[…], explain=true)` |
| What came out of the run? | The run reply: status, how the run went, one line per check, one line per output directory with the columns of each table, and the first screen of each verdict card | the reply to `run` or `compose` |
| The full answer for one quantity | The full verdict card: range across conditions and within conditions, each seed, the other depth branch, each sample's value with numerator and denominator, every limit, the delivered tables | `detail(run_id, section="cards", measure=<name or list>)` |
| A few rows of a table | Selected columns and rows, compact | `detail(run_id, section="table", path=<table>, columns=[…], where={…})` |
| Methods text, limits, steps | The full methods text (in parts when long), every limit the template registers, each step's wiring and reuse | `detail(section="methodology")`, `section="limits"`, `section="steps"`, `step=<id>` |

The shipped library registers its own first page (`assets/sets/core/assetset.yaml`, `response: tools/find_short.py:short_page`): it names the usage text (the server instructions, also `describe(names=["usage"])`) in one line, gives the dataset's hard facts, the latest runs and both lists in one line per item (`listing.compact`; one line per family once they pass 25,000 characters), unranked (decision F1, `graduation/interaction/DECISIONS.md`). The MCP server gives the lists in full on a conversation's first find and again whenever they change; a later find with the same lists says so in one line, and `describe(names=["lists"])` gives them again (decision F4). Every asset set registers one; the server refuses a set without it when it starts. A `describe`, `catalog` or `find` reply longer than 40,000 characters is written whole to `<workspace>/pages/<name>-<hash>.md` and answered with a preview (the path, the parts with line numbers, the start).

Every verdict line on a card says how clear it is in fixed words (clear change, marginal, clear change on one depth draw, no clear change, not clear, depth branches disagree, not evaluable; for trends: monotonic, plateau, non-monotonic), by one rule written in `assets/sets/core/measures/replicate_rule.yaml`. A branch the data could not give is named "unavailable" at the top of the page. When the inputs look wrong (the similarity groups do not follow the labels, an expected enrichment is absent) the card names the likeliest input problem.

Character counts of these pages are tracked as diagnostics, not targets: the aim is that nothing the agent needs is missed, and that each layer stays readable as the library grows.

## How a run proceeds

1. **Compile** (no operator starts). Parameters are settled (caller > dataset default conventions > template defaults), `include`, `for_values` and `when` are expanded into one flat list of steps, the steps are bound to the dataset, types, counts and parameters of every step are checked, checks are placed, and the workspace is consulted to mark which steps will be reused. Any problem stops here, all of them listed at once, down to step and field ([compile-and-execute.md](compile-and-execute.md)).
2. **Compute.** Steps whose inputs are ready start together. Each job first computes its reuse key; if the workspace already has the product, it is used; otherwise the operator runs and its products are registered. Checks run where they are placed, and their results decide whether the run stops or continues ([design/checks.md](../design/checks.md)).
3. **Deliver and save.** The files under each output object's `result/` are delivered to `result/<template name>/`, with an index, the methods text and the receipt; the receipt names the frozen flow for replay and records each candidate measure published by this run ([reference/delivery-and-save.md](../reference/delivery-and-save.md)).
4. **Receipt.** Written to `runs/<run id>/receipt.json` in the workspace, with each job's time, the machine it ran on and its peak memory ([provenance-and-reproducibility.md](provenance-and-reproducibility.md)).

## Asset sets and the writable layer

An asset set is entered through `assetset.yaml`: `name`, the declared `version`, the declared `format`, and `environment` (its dependency file). It points to files in the set that the engine reads itself: `response` (the page `find(question)` returns, written `file.py:function`; required) and, optionally, `composition` (the names the engine's composer reads to expand registered measures into typed steps), `build` (the build-time checker) and `cards` (verdict cards for runs). The base set is named `core`; a set's declared version and its content hash are kept separately and are not interchangeable.

Asset code imports from the engine only the public module `hicagent.asset_api` (`StepInput`, `StepOutput`, `Verdict`, `sha256_file`); operators and shared modules in the library use relative imports such as `from ._common import output`. Each asset set is loaded into its own package, named after a hash of its absolute path, so the asset directory can have any name.

**Several sets make one library.** The asset repository (`assets_dir`, `--assets`) holds the sets under `sets/<name>/`; the shipped repository has `core` (the computations, the tools and the image environment) and `lab` (the six registered questions and their own operators). Sets are enabled by `asset_sets` (the `open_workspace(asset_sets=[…])` argument, the config key `asset_sets`, or `HICAGENT_ASSET_SETS`, names or directories separated by `:` or `,`); with none configured, the repository's sets that require nothing are loaded. Each set's `assetset.yaml` lists the sets it `requires`; the closure is enabled in dependency order, and a cycle or a missing set is refused by name. The engine names no set: each tool role (`environment`, `execution_environment`, `build`, `composition`, `cards`, `response`, `listing`) is declared by exactly one enabled set. A set may use only names that it or a set it requires defines. Every definition is a file of its own, so two sets defining one thing have the same path; that is refused unless the later set lists the path under `overrides:`. Each set is registered as its own revision; the library version hashes the ordered list of set versions, and receipts list every set (`asset_sets`). Operator, check and template versions depend only on content. An operator registered with `methods:` has one version per method, and a step's version is its chosen method's; the default method keeps the version and the step keys the operator had before it gained methods ([guides/assets/operators.md](../guides/assets/operators.md), "An operator with several methods"). Writing a set: [guides/assets/write-a-set.md](../guides/assets/write-a-set.md).

**One session uses one library.** It is chosen when the workspace is opened or the MCP server starts, and it does not change during the session. To compare libraries, or versions of one, run one process each. In evaluation the harness fixes the library per arm, and the agent under test has no tool to switch it.

**The engine does not write into the asset set.** Each workspace has a writable layer, `<workspace>/local/`, kept with the run history `history.jsonl`. A successful script step with `defines` publishes a candidate measure there. A later flow or compose call can use its name. Redo a whole run with `run(like=run_id)`, using its frozen flow and sources. Authored and composed flows both follow this rule. Use `ws.add_local(directory)` to install an authored template explicitly. Operators, types and checks come from the asset set. To carry "how it was done last time" to a new request without results, pass the previous run's `history.jsonl` (`previous=`, `--previous`). Entry into the main library goes through promotion, never automatically ([guides/assets/promotion.md](../guides/assets/promotion.md)).

Directories, versions and review status, reference resources and the type catalogue: [reference/library-layout.md](../reference/library-layout.md).
