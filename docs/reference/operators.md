---
title: Operators
status: current
source: "docs/engine/operators.md:1-112"
---

# Operators and script steps

Read this when writing operators or script steps, or changing operator loading or process pools. How to decide whether
an operator should exist, how it reads both map formats, and when to call a published tool are in [writing
operators](../guides/assets/operators.md).

## Contract, environment, entry

An operator has three parts, as a module of a workflow manager does:

- **Contract**: the operator YAML (inputs and outputs with types, parameters with defaults and their basis, the facts
  it reads, checks, `reference:`).
- **Environment**: exactly one registered image, `environment: <image id>`; without the key, the asset set's
  `execution_environment` (`hicagent-assets` in core). Images are shared per toolchain (the engine's worker image,
  CustardPy 3.6.1), not one per operator. The image's digest is part of the operator's version.
- **Entry**: either a Python function (`impl: file.py` or `file.py:function`, called as `run(inputs, out, params,
  ctx)` in the worker image), or a **script entry** (`impl: file` plus `interpreter: [python3]` or `[bash]`) run
  directly in the operator's own image.

**Script entries.** Each job runs `<interpreter> <file> <job.json>` in one `apptainer exec` of the operator's image
(under `runner: host`, the same command on this machine). The script reads `job.json` (`run_id`, `output_dir`, `tmp`,
`nproc`, `inputs` per slot with object id, type, path and facts, `params`, `references`, and the path of `result`) and
writes the result file: `{files: {slot: path relative to output_dir}, facts: {...}, stats: {...}}`, or
`{unavailable: <reason>}` when the data cannot give a result. There is one job per natural unit (one sample, one
pair); the engine does no chromosome batching, so the script loops or parallelises over `nproc` itself. Scripts live in
the asset set and are mounted at run time, never baked into an image; the script's hash enters the version.
`hic_region_matrix` (a `juicer_tools dump` in the CustardPy image) is the shipped example.

Operators that call a published tool through a `container:` entry (the image plus a command table) keep working, and
move to the direct form when they are next changed; their numbers do not change.

**Workspace operators.** `register_operator(manifest, replace=False)` registers one operator YAML, with its declared
sources, in the workspace's writable layer as a candidate revision: at most one `operators` entry, typed inputs,
outputs and parameters. It cannot take the name of a shipped operator. A Python entry runs in the worker image; a
script entry (`interpreter:`) must also name an `environment:`, a library image or one the same kind of manifest adds.
The manifest may carry an `images:` section (with or without an operator): each image is pinned by content
(`docker://` or `oras://` URI with `@sha256:`, or an absolute `.sif`) and has a `source`; the engine pulls it into
`local/images/<name>.sif` and writes `<name>.yaml` with its sha256 and size, marked `workspace: true`. A workspace
image whose file is missing or changed is kept out with its reason, and the workspace still loads. Runs that rest on a
workspace operator or image list it under "Rests on unreviewed workspace definitions"; nothing a workspace registers
enters the library. `replace=true` makes a new revision; the old one is kept, so runs that used it still resolve.

## Operator registration

Register each operator in `operators/*.yaml`.

```yaml
insulation_at_boundaries:
  impl: insulation_at_boundaries.py
  does: Read each sample's Insulation score at reference boundaries
  inputs:
    tracks:        {type: insulation_track, count: {min: 2}}
    reference_set: {type: boundary_set, count: {min: 1, max: 1}}
  outputs:
    delta:         {type: boundary_delta, files: [boundary_delta.parquet], identity: {reference: inherit, binning: inherit}}
  params:
    window:                 {type: int}
    measure_calling_sample: {type: bool, default: false, basis: Boundaries are strongest in the sample where they were called}
    exclude_chroms:         {type: list, default: [], basis: No exclusions by default}
    reference_condition:    {type: condition}
  reads_facts: {reference_set: [called_on, derivation], tracks: [sample, condition, window, method]}
  checks:
    - {check: refset_provenance, on: [reference_set, tracks]}
    - {check: insulation_consistent, on: [tracks]}
  report: []
  reference:
    source: none
    script: null
    lines: ""
    same: [Fixed boundary measurement]
    differs:
      - No CustardPy script with the same signature was found. This operator implements calling-sample exclusion and handling of exact coordinates and missing values.
```

- **`impl`** names the implementation file, optionally as `filename:function_name`. Default to `run` when the function is omitted. List other source files used by the implementation in `sources`. Their contents contribute to the operator version.
- **`delivery_folder`** (optional) is the first path part of the tables the operator delivers when it is not the operator's own name: a measure names a delivered table as `<operator>/<file>`, and an operator split out of an older one keeps the old folder (`loop_pileup` and `site_pileup` deliver into `measure_loops/`) so the measures' table paths do not move. The compiler keeps a step that writes a table of an asked measure by this name as well as by the operator's name.
- **`reads_facts`** lists what facts the operator reads from each input. Only those facts are passed in and their values enter the reuse key.
- **`reference`** records the original analysis workflow. Use CustardPy for lab standards or the paper when it has a different method. Give the script, version, path, line numbers, identical parts, changes, and reasons. Call the original where possible and leave `differs` empty. In a custom implementation, list each difference. Without a counterpart in the original workflow, use `source: none` and explain the basis. Every operator needs this for the eventual review against original workflows.
- **`references`** declares reference tracks. `[gc, {track: arms, when: {view: arms}}]` requires GC always and an arm table only for `view=arms`. GC is checked at input resolution by default or at the declared `bin_size`. Compile checks declared dependencies only and ordinary missing-track errors point to `steps.<id>.references.<track>`. List switch parameters can use `requires: {operators: [compartment_call], bin_size: $compartment_bin_size}`. A missing track disables that component and returns `unavailable_components` while others continue.
- **`checks`** declares built-in checks. `on` lists inputs, and compilation places checks before execution. `after: true` places checks after each job, with `on` accepting outputs and inputs and outputs winning name conflicts. `after: step` places one check after all jobs, with each name referring to all job objects. For example, checking whether the depth branch downsamples any sample requires all jobs. Skip a check if an optional input in `on` is absent, as with boundary calling without a common cutoff. In YAML write `'on'` to avoid boolean parsing. Checks applicable to any multi-input step, such as assembly or Bin consistency, use `combine_checks` on the type in `types/`. Compilation adds the check when a step reads at least two objects total from inputs carrying it. Cross-resolution summaries such as delivery or table aggregation may declare `combine_checks` on the operator or script step to retain only listed checks, or an empty list to omit all.
- **`report`** lists which returned operator statistics appear in Run.
- **`reuse_inputs`** declares candidate sources of existing calculations for optional inputs, e.g. `reuse_calls: {operator: call_loops, output: loops}`. The compiler only connects steps the request already needs, adding no computations and excluding successors that depend on the current operator. If a candidate is unavailable the operator computes as before. For an available candidate the operator must still check inputs and scientific parameters. When the input declares it reads `computation`, the engine includes the producing operator, parameters, inputs, and whether the implementation is current. File locations do not affect matching.
- **`execution: {cores: all}`** is for composite operators with internal parallelism. It waits for running jobs to finish, then assigns all request cores to one job for distribution through `ctx.nproc`. The request's core budget is unchanged.
- **`execution: {cores: N}`** (a positive integer; `1` for a serial operator) gives each job of the operator at most N cores through `ctx.nproc`. The cores it leaves go to the other ready steps in the same pass. Any other value is refused when the library loads. See [cores](../guides/assets/operators.md#cores) in the guide.
- **`methods:`** registers several implementations of one verb, each with its own `impl`, `container`, `matrix_formats`, outputs, parameters, facts, sources, settings and reference; a measure locks the method it reads ([an operator with several methods](../guides/assets/operators.md#an-operator-with-several-methods)).
- **`settings`** registers values passed to mature libraries (cooltools, cooler, hicreppy, etc.) outside declared parameters. These include constants differing from library defaults and derived values, e.g. saddle `min_diag` from registered `ignore_diags` on the weight column, or balancing settings for pooled matrices from `like`. Each entry gives `value` (card rule), `default` (library default), and `basis` (reason in the first sentence, then source). The operator records actual values in `stats['settings']` using the same keys. The engine reports only recorded values with library defaults and reasons in delivery method notes (README and step parameters.tsv, source computed) and methodology. Declared parameters still appear in actual parameters per step.
  If external KR or other weights lack `ignore_diags`, Expected, E1, saddle, and pileup use analysis mask 2 following cooltools 0.7.0 `eigs_cis` `attrs.get("ignore_diags", 2)`. State the source in settings and cards. Historical balancing settings remain unknown, including whether two diagonals were excluded. If an operator exposes `min_diag`, a caller's explicit value wins. Otherwise read the weight attribute. Import a copy of the matrix with the historic mask registered if it is known.
- **`effective_params` / `unused_params`** in stats. If an operator replaces a declared parameter internally (such as `balance_like` inheriting weight settings), record actual values in `stats['effective_params']` (name → value). For declared parameters unused in a mode, record `stats['unused_params']` (name → reason, e.g. "unused with noise_model=reference_range"). The executor saves both in receipt job rows; parameters.tsv gives actual values or "not used: reason" (`archive/pitfalls/assets.md` 2.14).
- **`params`** defaults need a basis. Exclusions and number of conditions are explicit parameters. Declare adjustable method choices, such as thresholds and windows, as parameters in the query or script interface.
- **Avoid duplicate operators.** Use one operator per computation. When two operators do the same work with incompatible signatures, combine them before writing templates, so the list an agent chooses from is unambiguous. The known overlaps are listed in [writing operators](../guides/assets/operators.md#1-reuse-first).

## Operator interface

An operator reads inputs, writes to staging provided by the engine, and reports what it did. It does not access identity records or know about the workspace. Import `StepInput` and `StepOutput` via `hicagent.asset_api`. `StepContext` below shows ctx fields passed by the engine. Assets need not import the engine's internal context type.

```python
@dataclass(frozen=True)
class StepInput:
    object_id: str
    type: str
    path: Path                 # Main file path resolved by engine, with other files under path.parent
    internal: str | None       # mcool internal path, with .uri giving "path::internal path"
    facts: Mapping[str, Any]   # Declared reads_facts for operators and named scripts

@dataclass(frozen=True)
class StepContext:
    staging: Path              # Write outputs only here
    tmp: Path                  # Local temporary directory deleted at run end
    nproc: int                 # Cores allocated to this job
    references: Mapping[str, Any]   # Assembly to FASTA, chromosome lengths, arm table, and GC tracks by resolution
    run_id: str
    job_cores: int | None = None  # Fixed grant from HICAGENT_JOB_CORES, where configured

@dataclass
class StepOutput:
    files: dict[str, Path]               # Output name to main file under staging
    facts: dict[str, dict[str, Any]]     # Output name to facts recorded by engine
    stats: dict[str, Any]                # Statistics, with report entries returned by Run. See settings above

def run(ctx: StepContext, inputs: dict[str, list[StepInput]], params: dict) -> StepOutput: ...
```

- Pass inputs directly without copying. Operators read only the inputs and write only to `ctx.staging`.
- Each job runs in its own process.
- Operators directly call libraries such as cooltools, specifying weights and reading eigenvectors by column name.

## Script steps

If a step needs an operator the library lacks, the agent writes a script alongside the template file (with a relative path), using the operator interface above. Declare input and output types and parameters in the template's steps. `describe(names=["authoring", "script"])` gives the form and utilities. [Query steps](query-format.md#steps)

- Declared types must already exist in the type catalogue.
- Script steps can declare registered checks in `checks`. The compiler also places checks from the type catalogue, using the same rules as for operators.
- Set `defines: <measure name>` on a top-level script to publish its completed calculation as a workspace candidate. Declare the typed inputs and outputs and a `method` explaining the meaning of a value, the method's source and any scientific limits. A reusable definition reads typed ports from named measures or binds caller-supplied objects directly to its own slots. Use `params` to bind adjustable values through `$parameter` references and to record fixed choices as literals.
- A named script sees only the facts listed in `reads_facts`, for example `{tracks: [condition, sample]}`. Those same facts enter the reuse key. A one-off script without `reads_facts` receives all input facts.
- Confirmation freezes the script and its local helpers. A completed named script can publish its executable and bindings as a workspace candidate. Run evidence identifies the candidate and the downstream outputs that depend on it. Scientific review occurs in promotion. [Workspace measures](delivery-and-save.md#workspace-candidate-measures)
- Scripts define their own delivery structure. Answer cards identify table columns and JSON structures, such as a conclusion table with `statement` and `conditions` or a sample-pair table with SCC. Unrecognized files get generic table or JSON summaries without using filenames.
- For a script failure, `errors` identifies the step, script, line number, and line of code. If another file threw the exception, also give where it was raised.
