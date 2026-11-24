---
title: MCP tools and the Python interface
status: current
source: "src/hicagent/mcp_server.py (create_server, the @mcp.tool functions, main); src/hicagent/api.py (Workspace); src/hicagent/runtime_protocol.py"
---

# MCP tools and the Python interface

Read this when you connect an agent to the engine, change the MCP server, or want to know exactly what the agent is
given. The Python interface (`hicagent.open_workspace(...)` returns a `Workspace`) and the MCP server call the same
methods; the server adds a `dataset` argument to every tool and returns the content as text.

## Start the server and connect a client

```sh
python -m hicagent.mcp_server --dataset my_dataset --asset-sets lab
```

The server speaks MCP over standard input and output. Options: `--dataset` (the default dataset; or
`HICAGENT_DATASET`), `--workspace`, `--assets` (the asset repository), `--asset-sets` (the sets to enable, for example
`lab` or `core:lab`; the sets a set requires come along), `--registry`, and `--previous` (the `history.jsonl` of a previous request, which is what
`like="previous"` reads). Paths not given come from the configuration (`CONFIG.md` in the repository root). With no `--asset-sets` (and no
`asset_sets` in the configuration or `HICAGENT_ASSET_SETS`) only the `core` set loads: its measures and operators are
there, but the six question templates are in `lab`, so a client that asks for one of them needs `--asset-sets lab`.

A client that starts MCP servers from a command takes the same line. For example, in a client's JSON configuration:

```json
{"mcpServers": {"hicagent": {"command": "python",
                             "args": ["-m", "hicagent.mcp_server", "--dataset", "my_dataset",
                                      "--asset-sets", "lab"]}}}
```

The server's instructions, which every connection reads first, describe the flow below. They do not name the
library's questions or measures, so they do not grow with the library.

## Confirmation and recovery

Explain compiles in a disposable store. On confirmation, the engine stages external imports in a preview
store and publishes the staged bytes only after checking the approved plan and input identities.
The receipt keeps the plan ID and the approved plan identity. A confirmed inline script is saved with
its statically imported local helpers. The bundled source gives the same version for reuse prediction and
execution. See `src/hicagent/api.py`, `src/hicagent/runtime_protocol.py`,
`src/hicagent/workspace/preview.py` and `src/hicagent/confirmed_sources.py`.

On reopen, the workspace repairs plan and request links from receipts and restores the recorded run
status. If the engine stopped during execution, the run is marked interrupted. An abandoned submission
without a receipt is marked interrupted and needs a new explain. Only the latest plan can update the
request's status. See `src/hicagent/api.py` and `src/hicagent/runtime_protocol.py`.

## The flow

1. **`ask(question, request)`**: `question` is the request as an English domain question, `request` the user's own
   words, kept verbatim. It records both and returns the matching questions and the choices to resolve. With
   `query=<name>` it plans that question directly. Nothing is computed. The reply carries a `request_id`.
2. **`explain(request_id, query, params)`**: compiles the plan and stores it, without running a job. The reply gives
   every parameter's value and where it came from, the decisions still open, and a `plan_id`. Return open choices to
   the user and explain again with their answers.
3. **`run(plan_id=...)`**: runs exactly the explained plan. `choices` may repeat explained values; a changed value,
   a new input or an accepted check needs another explain. A plan whose inputs, library or sources changed since
   explain is refused as stale ("explain again"), and a plan runs once.
4. **`detail(run_id=...)`**: reads the results, steps, checks and verdict cards.

`find`, `describe` and `catalog` are for discovery. `run(query=..., plan_only=true)` and
`compose(..., plan_only=true)` explain in the same way and return a `plan_id`; without `plan_only` they explain and run
in one call. `run` waits until the computation is done, long ones too: the server sends progress every 60 seconds,
so a client does not cut it off.

## The tools

| Tool | Python | What it does |
| --- | --- | --- |
| `ask` | `ws.ask(question, request, query=None, params=None)` | Records a request and matches it (above) |
| `explain` | `ws.explain(request_id=..., query=..., params=..., ...)` | Compiles and stores a plan without running it |
| `run` | `ws.run_plan(plan_id, choices)`; `ws.run(query=..., ...)` | Runs an explained plan, or compiles and runs a template or a flow file |
| `detail` | `ws.detail(run_id=..., ...)` | Reads a run, an object, a plan or a request |
| `find` | `ws.find(question)` | The dataset's facts, the runs already made, and every question and measure in one line each |
| `describe` | `ws.describe(name)` | The full page of one or more registered names |
| `catalog` | `ws.catalog(kind, ...)` | The full rows of every question or every measure, with filters |
| `compose` | `ws.compose(measures, ...)` | Plans or runs a composition of measures chosen by name |
| `register_assets` | `ws.register_assets()` | Validates the configured asset source and activates it as a new revision |
| `register_operator` | `ws.register_operator(manifest, replace=False)` | Registers a workspace-local operator as a candidate revision |

`catalog` exists only when the asset set registers lists (`assetset.yaml` `listing:`), and `compose` only when it
composes by measure names (`composition:`). The shipped sets have both.

**Arguments a tool does not take are refused**, with the closest argument names, instead of being dropped. Without
this a mistyped `plan_only` would run the whole computation.

**A refusal is a page, not an exception.** Its first line is `Not run: <tool> <name> | nothing was started or
written`, then the reason with what to give instead. Parameter refusals come from the compiler and name the parameter
(`params.<name>`), its level and source, and the registered ways to get another value ([measure
parameters](measure-parameters.md#what-a-refusal-says)). An unexpected engine error is said as such ("a fault of the
engine, not of your values") with the place it was raised.

**Long replies go to a file.** A reply longer than 40,000 characters is kept whole in a file in the workspace; the
reply names the file, says what it holds with line numbers, and shows its start.

### ask and explain

`ask(question, request, query=None, params=None)` needs a non-empty English `question`. The original `request` is
stored as given and never interpreted. `explain(request_id=None, query=None, flow=None, params=None, provide=None,
accept=None, external_sets=None, name=None)` takes the same inputs as `run` below, minus waiting. It is a preview: it
imports no files for good and lifts no coordinates. `detail(plan_id=..., section="parameters")` pages the resolved
values and their sources, `section="decisions"` the decisions, and `section="limits"` every limit the template
registers.

### find

`find(question)`: `question` is the user's request word for word. It returns this dataset's hard facts (conditions and
their samples, replicates, time axis, registered sets, how to declare the user's own file, parameter sets), the runs
already made in this workspace, and, on a set with lists, every scientific question and every measure in one line
each. Nothing is ranked: the order is fixed. The lists are given in full on the conversation's first `find` and
whenever they change; otherwise one line says they are unchanged. `find` takes no `query`: a chosen question is
planned with `ask(..., query=<name>)` and `explain`; a name is looked up with `describe`.

The page itself is the asset set's (`assetset.yaml` `response: file.py:function`, called as
`respond(question, context, tools)`); a set without one is refused when the server starts.

### describe and catalog

`describe(names=[...])` (or `name=` for one) gives the page of each registered name: a question (its parameters with
defaults and their basis, inputs, what it delivers one line per measure, switches, limits, the call that plans it;
`<name>:delivers`, `<name>:outline` and `<name>:include` give the parts), a measure (what it is, unit, how users ask
for it, which parameters a call may set, switches, limits, the compose call), an operator (`<operator>:methods` gives
its methods and provenance), a type, condition, registered external set, file format or parameter set. Keywords:
`usage`, `catalog`, `measures`, `preset`, `external_sets`, `authoring` (how to write a query file), `script` (how to
write a script step), `operators`. A name nothing registers is refused, in a batch only that entry.

`catalog(kind="questions" | "measures", family=None, needs=None, verdict=None, keywords=None)` gives the full rows:
for questions, what each answers and delivers, its measures, what it gives beyond composing them, whether it runs on
this data; for measures, what each is, how users say it, what it reads, the inputs it needs and whether this dataset
has them. The filters only narrow the list. A row this dataset cannot run is listed with what it lacks, not hidden.

### compose

`compose(measures=[...], params=None, plan_only=False, preset=None, base=None, add=None, drop=None, comparison=None,
...)` plans or runs the measures chosen by name. `base=<question>` with `add` and `drop` keeps a question's measures
and what it gives beyond them, changing only those listed. `preset=<variant>` applies a registered variant to the
measures it extends ([measure parameters](measure-parameters.md#variants)); results whose recipe it changes carry
the id `<measure>@<variant>`. `plots: ["enabled"]` in `params` draws each measure's default plot. A composition is
not a reviewed question, so get its plan first (`plan_only=true`) and run it with `run(plan_id=...)`.

### register_assets and register_operator

`register_assets()` validates the workspace's configured asset source (the scope check and the build tool's check over
the whole library) and activates it as an immutable revision; the next request reads it. It refuses another source:
open another workspace for that. `register_operator(manifest, replace=False)` registers one operator YAML with its
declared Python sources in the workspace's writable layer as a candidate revision; it cannot replace a shipped
operator's name ([operators](operators.md)).

### Run history

Workspace `history.jsonl` appends one line per executed run: run ID, start and end, status, template name and
version, whether it is a flow, library path and content hash, asset sets, the actual parameters and their sources,
and `compare_with`. Failed and stopped runs are recorded; compile-only calls are not. It holds no result tables.

## run

`run(plan_id=..., choices=...)` runs an explained plan. The expert form takes the inputs below directly and
compiles before it computes; `plan_only=true` explains instead of running and returns a `plan_id`.

Inputs

| Key | Content |
| --- | --- |
| `query` or `flow` | Supply exactly one. `query` is a template name in the asset library and `flow` is a template file path |
| `params` | Declared template parameters and values. Condition aliases are accepted |
| `like` | Optional existing run ID or `"previous"` (latest run of the same template in the preceding request). Inherit parameters traceable to the caller and override with new `params`. Preserve caller choices that use `[]` to disable components. Resolve plan-generated values, retired parameters, and `after_results` anew under the current plan. `replay.not_replayed` lists excluded parameters, original sources, and reasons, also shown in MCP. Inherit `provide` and `external_sets` from the original call, with new values taking precedence |
| `provide` | Optional existing object IDs for inputs declaring `replaces` |
| `external_sets` | Optional `{set name: {path, type, adapter, declare, options}}` for read-only import of unregistered files before compilation. [data-and-workspace.md](data-and-workspace.md), "Importing external files" |
| `compare_with` | Python interface only. Optional `{parameter name: comparison value}`. Use `"default"` to omit that parameter from the comparison call and resolve the default normally. The engine compiles the expansion for `params` and one with these values substituted, then executes them together. Steps with identical operator, version, parameters, and inputs occur once. Other comparison steps get prefix `compare.`. Compare declared outputs when complete (see below) |
| `plan_only` | Optional explain-only mode. Return after compilation without starting operators |
| `accept` | Optional list of checks to allow |
| `wait` | Optional maximum wait in seconds. Omission waits for the end |
| `question`, `name` | Optional original request and display name |

The Python interface returns the structure below. When a run completes with delivery, MCP renders readable per-file summaries, methods, judgment prompts, Provenance index, and saved assets.

```json
{
  "status": "completed | running | needs_input | stopped | failed | partial",
  "run_id": "run-…",
  "query": {"name": "boundary-diff", "status": "ran", "version": "sha256:…"},
  "how": {
    "samples": {"matrices": ["Control_1", "…", "CTCFKD_2"], "reference_matrices": ["Control_1"]},
    "params": [{"name": "conditions", "value": ["CTCFKD"], "from": "caller"},
               {"name": "reference_condition", "value": "Control", "from": "dataset"},
               {"name": "window", "value": 500000, "from": "query"}],
    "steps": {"total": 13, "reused": 7, "skipped_by_provided": 0},
    "methods": ["…one line per operator used…"], "methods_detail": {"path": ".../methods.json", "total": 5, "shown": 5}
  },
  "summary": {"n_boundaries": 7088, "frac_weakened": 0.52, "frac_strengthened": 0.22, "median_delta": 0.114},
  "outputs": [{"name": "delta", "object_id": "bdl-…",
               "paths": {"boundary_delta.parquet": "…", "summary.json": "…"},
               "label": {"origin": "ran_query", "checks": "all_passed"}}],
  "checks": [{"check": "refset_provenance", "result": "pass", "line": "1 pass, 0 mismatch, 0 unchecked"}],
  "values": [],
  "errors": [], "needs": [],
  "hint": "",
  "saved_asset": {"name": "boundary-diff", "version": "sha256:…", "run_id": "run-…", "path": "…"},
  "progress": {"steps_done": 6, "steps_total": 6},
  "delivery": "…", "delivery_info": {}, "deliverables": [], "methodology": {}, "judgment": {}, "basis": [],
  "receipt_path": "…/receipt.json",
  "asset_coverage": {"untracked_files": [], "hint": "…"},
  "reuse_warnings": [],
  "unavailable_components": []
}
```

- **`needs_input`** means compilation found problems. Return all `errors`, `needs`, and compilation check mismatches at once. [compile-and-execute.md](../method/compile-and-execute.md), "Compile"
- **`stopped`** means a check found a mismatch during computation. The line in `checks` shows what was measured and required, and `hint` gives one instruction to follow.
- **`partial`** means a step failed on a fault of its own code while everything else was computed and delivered; `failed_steps` names the missing quantities.
- **`failed`** means a step or delivery erred. `errors` identifies where. Whether or not cards were delivered, the answer starts with each error (`where`, `what`, and `path` and `hint` if available). MCP marks only this status as a tool error. `needs_input` and `stopped` return normally.
- **`how` always appears.** It gives sample expansion, parameter values and origins (`caller`, `measure`, `variant <name>`, `dataset`, `query`, `data`, `assembly`, `confirmed_groups`), each row with the parameter's `level` (and `rule` for a derived value), the recipe of each delivered measure (`how.measure_recipes`, by canonical id), job and reuse counts, and one line per method. **`summary`** is the digest of the conclusions. `plan_only` returns `how` and compilation check results with status `completed`. [delivery-and-save.md](delivery-and-save.md), "Conclusions summary and primary results"
- **`unavailable_components`** lists components disabled for missing reference tracks. Each has `component`, `assembly`, `operator`, `track`, `bin_size` if needed, original `requested` value, and `reason`. The switch becomes an empty list with parameter source `unavailable_reference`. Both find cards and run receipts show this. Disabled components do not count as completed scientific analyses.
- **Where the files are.** Delivered files go to the caller's directory, not the workspace. The reply states that directory as an absolute path once ("Delivered files are under …"), every `result/…` path is relative to it, and the receipt keeps it as `delivery_directory`. The report for the user (`README.md` of the delivery) is named by its absolute path, however many files were delivered.
- **With delivery**, include `deliverables` (readable summaries per file), `methodology` (actual methods and checks), `judgment` (how to fill back human judgments), `basis` (source objects and sha256 per file), and `delivery_info` (files delivered and existing caller files preserved).
- **Waiting.** Without `wait`, wait for the end. Through MCP, the engine sends progress every 60 seconds with completed and total steps, preventing the harness from cutting off long computations for lack of output. If time runs out with `wait`, return `running`, run ID, and progress. The run continues in the background and can be followed with `detail`.
- **Size.** One line per parameter, error, unresolved item, and check. Group per-sample outputs into one line with a count and a manifest with all object IDs and paths. For many-file outputs list only primary files and the manifest. Conclusions, methods, and per-file summaries have character limits, with paths for the rest. Per-unit check details, identity records, and expanded steps are in `detail`.
- Report every constraint that can be checked at compilation. When one object appears twice in a step's input slot (for example reference and comparison choosing the same sample), show the objects and source inputs. Check only objects selected by template inputs. Do not block steps sharing an output object because operators, inputs, and parameters agree. This overlap is visible during compilation only with full reuse and would make an identical second request fail to compile. On wrong step input counts, name the source template input, selected samples, and parameters that selected them.
- A confirmed flow can be repeated from the frozen source in its receipt. A successful script with `defines` can publish a workspace measure. Its revision appears in `published_measures`. [Delivery and frozen redo](delivery-and-save.md)
- **Staged requests build on the previous stage.** If a template declares `confirmed_groups` (grouping confirmed by the user) and the call omits it, find the latest completed run with it in the workspace. Defaults for this call come from the caller's choices in that run (groups, controls, exclusions, and so on, limited to parameters also declared by the current template). `how.params` gives the previous stage and run ID as their source.
- **Parameter comparison** (with `compare_with`). Deliver current results normally and comparison results under `compare/<parameter=value>/` in the same template delivery directory. Align declared table outputs by key. Interval tables use type catalogue coordinate columns. Other tables use nonnumeric, nonboolean columns. If keys are nonunique, add low-cardinality numeric columns with matching value sets on both sides, then low-cardinality integer columns and interval table label columns. Align remaining duplicates in order of appearance. Mark rows `both`, `compare_only`, or `current_only` and give comparison, current, and difference values for numeric columns in `compare/tables/<output name>.<original basename without extension>[.<sample or index>].tsv`. Deliver each output separately and put actual paths per table in `contrast.json`. Write each conclusion-summary field to `compare/scalars.tsv`. Put counts by status and group-count changes in `compare/counts.tsv`. Record methodology, including parameter changes, keys for each table, and shared jobs, in `compare/contrast.json`. These files use the standard indices, Provenance, and hashes. The returned `contrast` fits one screen, with parameter changes, job counts for both expansions and shared jobs, one line per table (key, counts for the three statuses, number of differing columns, path), and different scalars. It omits interpretation of direction.

## detail

`detail` reads only runs made in this workspace. Supply a run ID `run_id` or object ID `object_id` (which finds the run that
produced it), plus one of the following. With `plan_id` or `request_id` it reads that lifecycle record instead
(sections `parameters`, `decisions` and, for a plan, `limits`).

| Additional input | Return |
| --- | --- |
| None | Receipt digest, like Run, plus one line per logical step (job count and reuse count). An object ID also returns its identity record |
| `section`: `steps`, `jobs`, `values`, or `checks` | Expanded steps, per-job records, statistics, or checks, paginated (`page` and `page_size`, default 20 entries per page) |
| `section`: `cards`, optionally `measure` (Measure name or list) | For runs with Verdict cards registered by the asset set, full cards for these Measures (between- and within-condition ranges for the Verdict, seeds, the other depth branch, values and numerators and denominators per sample, all registered Limitations, and delivered tables). Run returns only the first screen. Omit `measure` for all cards. Invalid names produce an error and list Measures with cards |
| `check`: check name | Paginated per-unit results of that check, one line per unit |
| `wait`: seconds | While running, the engine waits until progress or status changes or time runs out and then returns the receipt digest, so the agent does not need to poll |
