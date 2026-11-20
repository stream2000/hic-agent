---
title: Compile and execute
status: current
source: "docs/engine/compile-and-execute.md:1-65"
---

# Compile and execute

Read this when changing the compiler, executor, reuse keys, or parallel core allocation, or investigating why a step was or was not reused. Documentation names are relative to `docs/`, for example [`engine/operators.md`](../reference/operators.md). Code and asset paths are relative to the repository root. The reference index says when to read this page. [`ENGINE.md`](../reference/index.md)

Run receives a template name with parameters or a template file. It compiles first and computes only if compilation passes. Compilation starts no operators.

## Compile

1. **Settle parameters.** Supplied parameters must be declared in the manifest and have valid value types. Conditions and sample names must exist in the Dataset, with aliases mapped to registered names first. For omitted parameters, take defaults in the documented order. If no default exists and a step or input `select` needs the parameter, mark it unresolved and include allowed values. Caller values are checked for type and presence in the Dataset, without range rejection. [`engine/query-format.md`](../reference/query-format.md), "Fields"
2. **Expand.** Expand `for_values` and included templates in place into one flat layer. Remove steps with an empty `when`. If a replacement input is supplied, remove the replaced step and upstream steps that serve only it.
3. **Match the Dataset.** Expand input `select`, verify the Dataset against `requires`, and check files against their registrations.
4. **Check types and counts.** Every step's input types and counts must fit outputs from upstream steps or objects selected from the Dataset. Operator parameters must be present, with no extras and valid types. For script steps, check that the script file exists. Also require chromosome names in parameters to be in both the assembly and input matrices, and assemblies using arm views to have arm tables. At execution, the engine derives a missing required GC track from the registered FASTA with `bioframe.frac_gc` and caches it by content (`src/hicagent/reference_gc.py`).
5. **Place checks.** Put checks declared by each operator before it, or after it for `after: true`. Put checks from the type catalogue before steps that collectively read two or more related objects. Run a check only once for the same set of objects. Checks with only registered inputs run at compilation.
6. **Compare against the workspace.** For steps with only registered inputs, calculate their reuse keys and mark whether to reuse or compute. If an upstream step must compute, downstream reuse keys can only be calculated after its output is registered. Mark them "determined at runtime."

On problems, computation does not start. Return **all problems at once** down to the step and field.

```json
{
  "status": "needs_input",
  "errors": [
    {"where": "steps.pick.in.tracks", "what": "input types do not match", "got": ["boundary_set"], "expected": "insulation_track"},
    {"where": "steps.ref.params", "what": "include parameters not bound", "missing": ["samples"]},
    {"where": "steps.overview.script", "what": "script file not found", "path": "/…/scripts/overview.py"},
    {"where": "params.conditions", "what": "unknown condition", "got": "NIPBL 96h", "options": ["Control", "…"],
     "hint": "params.conditions='NIPBL 96h' could not be matched. Allowed values: […]."},
    {"where": "dataset./data/hicagent/benchmark-inputs/…/Control_3.mcool", "what": "file does not match its registration", "registered": {"size": 915337031, "mtime_ns": 0}, "now": {"size": 915000000, "mtime_ns": 0}}
  ],
  "needs": [{"param": "reference_samples", "options": ["Control_1", "Control_2", "…"]}],
  "checks": [{"check": "refset_provenance", "result": "mismatch", "line": "…"}],
  "hint": "…"
}
```

`errors` concern the call or template file and are for the agent to fix. `needs` are values that need human decisions, with choices for missing parameters and types and counts for missing inputs. The agent asks the user once. `checks` are results computed at compilation. Mismatches not in `accept` block the run. List all three categories together so the agent can fix the issues and submit once more.

Compilation gives two kinds of warnings that do not block. `reuse_warnings` indicate absolute paths under the caller's working directory in step parameters. Moving directories defeats reuse, so external files should go through external sets. In a script step's parameters any absolute path is an error, not a warning: the step reads files only through declared inputs. `literal_warnings` indicate literals such as the Dataset's sample or condition names in a template file's step parameters. They will not follow a change of Dataset.

## Compute

1. **Execute by dependency.** Start steps together as soon as their inputs are ready, regardless of earlier unrelated steps in the manifest. First calculate each job's reuse key. Use objects with the same key already in the workspace directly, recording the run they came from in the receipt. Otherwise invoke the operator, writing outputs to `runs/<run ID>/staging/` and intermediate files to a local temporary directory under `HICAGENT_SCRATCH`, deleted at run end.
2. **Allocate cores.** Jobs run in a process pool. The concurrency ceiling is `HICAGENT_MAX_PROCS`, defaulting to the machine's core count minus four. Distribute idle cores among ready steps first, prioritizing the longest downstream dependency chain, then among jobs of a step. Pass the number of cores to each operator in `ctx.nproc`. An operator that declares `execution: {cores: N}` gets at most N cores for each of its jobs, and the cores it leaves go to the other ready steps in the same pass.
3. **Register.** When a job completes, rename its staging directory into `objects/` and write `identity.json` last. Only objects with identity records count as registered. Interrupted jobs do not appear in the objects directory. Each output of a multi-output step has a full file. Copy and hash once, using hard links for the rest.
4. **Checks** execute once when their positions are reached and determine what happens next. Check results are recomputed on each run. [`engine/checks.md`](../reference/checks.md), "Result of one check"
5. **Deliver and archive.** After all steps complete, deliver files under `result/` and save the template file or append a successful-run record. [`engine/delivery-and-save.md`](../reference/delivery-and-save.md), "Conclusions summary and primary results" and "Saving a successful template file"
6. **Write a receipt.** Include the template and version, Dataset, asset library version, environment lock hash, parameters and their sources, expanded steps, each job (inputs, parameters, reuse key, reuse status, start and end times, duration, machine, peak memory, allocated cores, bytes and time spent copying and hashing during registration), each check result, outputs, compilation time, computation time (union of job intervals, without double counting), and whether a new template was saved.

There is no plan ID. Each Run recompiles against the current asset library version and data.

**Reuse keys include only what the step uses.** The step's operator name and version (for a script step, the script hash and declared outputs), each input object's content hash (and internal path for external matrices), the values of facts the step registration declares in `reads_facts`, the parameter values actually used, and the reference resource digest for the inputs' assembly. The digest uses only each registration file's sha256 and size and excludes paths. Dataset-provided annotations follow the same rule for object IDs. Normalize the information and take sha256. Parameter changes in other steps do not affect reuse of this step. Identical input, parameters, and operator version mean identical computation across templates and runs. Later requests can therefore reuse previously computed per-sample outputs within the workspace.

**Failures.** Report operator errors as usual. The step and the run fail, `errors` names the step, and already registered outputs are kept and reused on rerun. Distinguish two types of failure (`src/hicagent/failure.py`).
- **Input error** (operator rejects the input, for example `ValueError` or a missing file). Changing caller parameters can fix it. The receipt `hint` lists parameters the step accepts. The entire run fails and nothing is delivered.
- **Internal failure** (lookup, type, arithmetic, or assertion failure in the operator, such as `KeyError`, `TypeError`, or a required fact missing). Changing parameters does not help, and the same call fails in the same way. The entry in `errors` has `fault: internal`, `error_type`, the `measures` that read it (entries in the template's `measure_outputs` that depend on the step), `without` (a call with those Measures omitted and the caller's parameters retained, using run for templates and compose for compositions), and a `hint` advising against repeating the original call.
- **Partial delivery** (on by default, with `HICAGENT_PARTIAL_DELIVERY=0` stopping the whole run). Internal failure stops just that step. Independent steps finish normally, and dependent steps do not run (`failed_steps[].left_out`, separate from `unavailable` for data Limitations). Status is `partial`. Tables and cards are delivered normally for completed Measures, and the run is not saved as a successful template. Receipt `failed_steps` (step, quantity, Measure, error, and blocked steps) and `without` (a call omitting all failed Measures) say what is missing. The first screen (reply and `cards.md`) shows a PARTIAL line indicating the omitted quantities, that absence is not a result, and the call that omits them. Failed Measures have only a FAILED line, without cards. Input errors still stop the whole run because parameters can resolve them and partial results are easier to misread.

Composite operators can use `reuse_inputs` to accept intermediates already requested as optional candidates, without adding jobs or accepting successors that would create cycles. Operators use only candidates compatible with the current implementation, inputs, and scientific parameters. If candidates are missing or unusable, run the original calculation. `condition_merged_loops` uses this to read existing Expected values, original Loop calls, and matrices with the same seed, per-chromosome targets, and balancing settings. For singleton conditions the pooled map is the original sample. Multi-Replicate conditions still pool first and compute afterward. Reuse keys still derive from content, declared facts, scientific parameters, and implementation version, excluding absolute file paths.

**Data can be unable to yield a result without failing the run.** An operator raises an exception with `data_unavailable = True` (defined by the asset set, for example `DataUnavailable` in the layered set's `operators/_limits.py`). The engine only recognizes the attribute, and assets need no engine import. This indicates that the data itself cannot yield a result, for example because sampling Downsampled to equal depth is too shallow and the matrix cannot be balanced. Handle it as follows.
- Mark the job `unavailable`, with the exception text as the reason. Mark jobs waiting on it with the same reuse key identically.
- If jobs within a step are unavailable and the rest complete, mark the step unavailable. Bind its references to empty.
- If all references for an input slot of a downstream step are unavailable, or the `for_each` reference is unavailable, mark that step unavailable without computing. `because` identifies the upstream step.
- If the input slot still has available references such as `pairs: [full.x, depth.x]`, compute as usual with only available references.
- Complete the run. Receipt `unavailable` lists each step, reason, and `because`. Cards use this on the first screen to say which branch is unavailable and why (`tools/cards.py` in the layered set).
- Use this only for actual data Limitations. Code and parameter errors still report errors. If delivery fails, the hint names the target path and completed computations are still reused.
