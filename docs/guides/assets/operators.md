---
title: Writing operators
status: current
source: "docs/reference/operators.md (Before writing operators); AGENTS.md; docs/engine/operators.md (freeze); assets/operators/overview.yaml (insulation, method custardpy_image), reference_drf_custardpy.yaml, compartment_reference_classes.yaml, structure_overview.yaml; references/images/"
---

# Writing operators

Read this before adding or changing an operator. It covers three rules that decide whether an operator should exist and how it should read its input. The registration fields and the Python interface are in the [Operators reference](../../reference/operators.md); the general rules for all assets are in the [authoring standard](authoring-standard.md).

An operator is a contract (its YAML), an environment (one registered image) and an entry (a Python function, or a
script run directly in the operator's image); the fields are in the [reference](../../reference/operators.md#contract-environment-entry).

## 1. Reuse first

Look for an existing operator before writing one. Registrations are in `assets/sets/*/operators/*.yaml`, and `describe(names=[<name>])` shows each operator's page. If an operator already does the same kind of work, add an option to it instead of creating another one. Two operators that do the same work with incompatible signatures make the list ambiguous for the agent that has to choose between them, and each needs its own review against the original workflow.

Add an option when the output type and columns stay the same and only the method, the input format or a switch differs. Write a new operator when the computation is a new decision with its own parameters and outputs.

Known overlaps in the shipped library, to merge where practical:

- The `boundary_multifactor_*` operators and the `reference_drf_*` operators were written for the CustardPy chains and are used only there.
- Overlap by class, random baselines and enrichment against a background are the same kinds of work as `overlap_intervals`, `random_positions` and `chance_baseline`. The differences are drawing an equal number of positions from the reference boundaries or the tested genes instead of uniformly from all evaluable bins, and reporting by class. Existing operators could offer these as options.

Until they are merged, check whether an existing operator can take an option before adding one.

## 2. Read both Hi-C map formats

An operator that takes a contact matrix must work with cooler/mcool maps and with Juicer `.hic` maps. Choose whichever fits the implementation:

- one operator that reads both formats, or
- one operator per format, with the same output types and the same columns.

Paired operators must expose equivalent outputs, so a downstream step cannot tell which format a result came from.

**How formats are declared.** The `matrix` type has three formats, recorded in the fact `matrix_format`: `cooler` (the default), `juicer_dense` (Juicer dense intra-chromosomal matrices) and `juicer_hic` (a sample that has only a `.hic`). Each operator declares the formats it reads in `matrix_formats` in its YAML; the default is cooler only.

```yaml
operators:
  reference_drf_custardpy:
    impl: reference_drf_custardpy.py
    matrix_formats: [cooler, juicer_dense, juicer_hic]
```

At compile time the engine checks the format of every object bound to a `matrix` slot against the operator's `matrix_formats`. A map the operator cannot read is refused before anything runs, and the message lists the operators that do read that format. Without the declaration the failure would come after earlier steps have already been computed.

**Operators that read Juicer maps.** `insulation` with `method: custardpy_image` (dense and `.hic`; a cooler as VC_SQRT made from its raw counts), `reference_drf` and `reference_drf_cosine` (dense), `reference_drf_custardpy` (dense, `.hic`, cooler) and `compartment_call` (dense and `.hic`; the alternative recipe `method: juicer_eigenvector` reads `.hic` only, a known gap). Every other operator that takes a `matrix` reads cooler only: the compile-time check refuses a Juicer map for it, and `_juicer.require_cooler(obj, name)` gives the same message, naming the readers, if such an operator is reached at run time. Closing that gap, starting with the operators that have a published counterpart (insulation score, DRF, A/B compartments), is open work.

**Pattern for one computation with two formats.** Use a method option on the same operator:

1. Keep the default path, outputs and reuse keys unchanged for the existing format.
2. For the other format, call the original script in its container (rule 3 below), emit the same output type, and register `reference:`.
3. Make the extra input optional (`count: {min: 0}`), as `compartment_call` does with its `hic` slot, and bind it in the template only for the method that needs it (`when: {equals: [$compartment_method, custardpy_juicer]}`).
4. If a sample has only the other format, report why the method is unavailable. Do not fall back silently to a different computation.
5. Compare values against the original script's own output on the same maps in a test (store it as the measure's golden reference).

`compartment_call` follows this pattern: `method: cooltools` runs cooltools on a cooler and `method: custardpy_juicer` runs CustardPy's PC1 steps on a Juicer dense matrix or `.hic`; both write a `pc1_track` and phase it by Spearman correlation with the orientation track. The cooltools default chooses the largest absolute ρ per region. `compartment_axis=E1` keeps the first eigenvector, and the Juicer route uses PC1. The `pc1_orientation` check reports the chosen axis and the weakest region. The methods are declared in a `methods:` block, so the compiler knows that `cooltools` reads cooler only and converts a `.hic`-only sample (`hic_to_cooler`) instead of refusing it. The measures declare `compartment_method` as a `runtime_slot` that follows the data (`default_from: dataset.matrix_format_choice:...`): `cooltools` when every selected sample has a cooler/mcool at the bin size, `custardpy_juicer` when they are `.hic`-only (DESIGN 10.2 route 1, no conversion), and a mixed selection gets `cooltools`, with its `.hic`-only samples converted (route 2; the mapping's `mixed=cooltools`, which the plan's `how.params` rule shows); the two recipes are two ids through the id part `e1_recipe` (`cooltools_e1`, `juicer_pc1`). The operator's own default `auto` (cooltools on a cooler, CustardPy on a Juicer map) is kept only for steps that name no method (the lab DRF chain on registered Juicer dense matrices); a measure must not use it, because it puts two recipes under one id (by-use batch 3, 11-20; a call that passes `compartment_method=auto` is refused with the rule now). There is no `auto`: every step names its method. The E1 of a pooled reference map takes the rule `reference_e1_method` (`default_from: reference_e1_method` in the fragment): `cooltools` when two or more control replicates are merged into one cooler, else the single replicate's own format, so the plan record says which rule chose it.

`method: juicer_eigenvector` is a third recipe on the same operator, registered with its own `impl`, `sources`, `container` and `matrix_formats: [juicer_hic]` so the versions of the other methods do not move. It runs Juicer's own `eigenvector -p <norm>` on the `.hic` (the producer of the paper's saved PC1 files), orients the sign by the same GC rule, and writes six decimals as the manuscript did. It is not the default and no compartment measure selects it; the lab reference-DRF chain sets it with `normalization: VC_SQRT` on both of its PC1 steps.

## 3. Call the published workflow when you can

If CustardPy or another published script already performs the computation, call it instead of re-implementing it. A new operator does this with a script entry in the tool's image (`interpreter:` plus `environment: <image>`, as `hic_region_matrix`); the existing operators use a `container:` entry, shown below. Write your own implementation only when the tool cannot be called, and then explain every difference.

A `container:` entry names the image (registered in `references/images/`), declares memory, and lists the commands:

```yaml
    container:
      image: custardpy-3.6.1
      memory:
        java_heap_gb: 4
        basis: Measured peak memory of the largest chromosome at the finest resolution, and what limits it.
      commands:
        insulation: [/opt/micromamba/bin/InsulationScore.py, '{matrix}', '{prefix}', '{chrom}', '{resolution}', --distance, '{window}']
        dump: [java, -Xms512m, '-Xmx{java_heap_mb}m', -jar, /opt/juicer/juicer_tools.1.22.01.jar, dump, observed, '{normalization}', '{hic}', '{chrom}', '{chrom}', BP, '{resolution}', '{dump}']
```

(abridged from the `custardpy_image` method of `insulation` in `assets/sets/core/operators/overview.yaml`; `reference_drf_custardpy.yaml` calls `custardpy_differential_DRF` unchanged in the same way, and `compartment_reference_classes.yaml` runs the image's `classifyCompartment.py`).

Rules for container steps:

- **Memory is declared and measured.** `peak_gb`, `java_heap_gb` and thread limits are measured values with a `basis` that says what was measured and under what memory state. With `HICAGENT_MEMORY_ADMISSION=1`, the engine refuses a run with a declared peak above the memory limit, and schedules jobs against the shared memory budget. A failed image command puts the end of its log in the receipt. If a program can exit 0 without writing its result (for example when it runs out of Java heap), have the operator check for the declared output files and any error text in the log, and fail with that text.
- **When several operators share an image,** With memory admission enabled, `peak_gb` reserves memory for every job of the operator. If only one method of the operator uses the image and the other is small, leave `peak_gb` out so the lighter jobs can run concurrently. Say so in `basis` and limit how many chromosomes a job processes at once.
- **Container working directories** cannot be under `/dev/shm` (the container's isolation rejects the bind). Use a tmpfs under the user's runtime directory or a local disk.
- **Pin the image.** Image entries record the published digest and the size and sha256 of the local file. When an image is upgraded, compare the programs the operator calls byte by byte and record the comparison in `images.yaml`.
- **Time container steps at the real concurrency.** A step that takes minutes alone can take several times longer when the host is short of free memory and several copies run together. Check memory pressure before long image steps.

### Register `reference:`

Every operator registers `reference:`, so each can be reviewed against its original workflow:

```yaml
    reference:
      source: CustardPy 3.6.1; Nakato et al. 2023, doi:10.1038/s41467-023-41316-4
      script: /opt/micromamba/bin/custardpy_differential_DRF (image)
      lines: whole script; getCI 23-39, getDRFMatrix 75-88, main 190-245
      same:
        - The same program in the same image, called with the authors' arguments.
      differs:
        - PYTHONHASHSEED is fixed; the authors' run used a random one. This changes the last digit of maxval only.
        - segment_id, n_bins and direction are added to the output table.
```

- `source` is the tool and version, or the paper, whose workflow this follows.
- `script` and `lines` give the script and line numbers inspected. A script called in the image is named with its in-image path.
- `same` lists what is identical to the original. `differs` lists every difference with its reason. When the operator calls the original unchanged, `differs` is short or empty.
- With no counterpart in a published workflow, write `source: none` and explain the basis for the method.
- Parameters the script hard-codes (factor names, sample names, local paths) are parameterized or handled explicitly in the operator. Known bugs in the original are fixed or flagged in `differs`.
- Record fixed script constants that the operator refuses to change (a confidence level, a median filter size) as parameters whose `basis` says "fixed in the script; another value is refused", so a caller sees them.
- A parameter that names a Juicer normalization vector read from a `.hic` declares `stored_in: [<input slots>]` (and `null_reads: <vector>` when a null value makes the operator read one). The compiler then refuses a plan whose vector a bound `.hic` does not hold, naming the samples and the vectors each file registers, instead of the step failing when it opens the file. Neither key enters the operator's version.
- A parameter that only reports how the call gave another one declares `caller_gave: <step parameter>` (rebalance_matrix `chroms_given`, from `chroms`). The planner fills it with true when the caller named that parameter and false when a default filled it (the assembly's autosomes, the dataset's convention, a template literal), and a call cannot set it. It is a step parameter like any other, so it is in the reuse key and the operator's version: a scope the caller named and one a default filled are two jobs.

## Register a workspace operator

To audit the dimensions of a table from a shipped query, put this manifest next to `audit.py`:

```yaml
operators:
  table_dimensions:
    does: Count the rows and columns of one result table.
    impl: audit.py
    inputs:
      table: {type: metric_table, count: 1}
    outputs:
      summary: {type: metric_table, files: [summary.parquet]}
    params: {}
    reads_facts: {}
    reference: {source: none, basis: Table dimensions are a descriptive check.}
```

```python
import pandas as pd

from hicagent.asset_api import StepOutput


def run(ctx, inputs, params):
    table = pd.read_parquet(inputs["table"][0].path)
    path = ctx.staging / "summary.parquet"
    pd.DataFrame([{"rows": len(table), "columns": len(table.columns)}]).to_parquet(path, index=False)
    return StepOutput(files={"summary": path}, facts={"summary": {}})
```

On an open workspace, pass the object ID of a `metric_table` output from a completed run, such as
`bins` from `reference-drf-segments`. The next run loads the registered operator in the same session.

```python
ws.register_operator("operator.yaml")
flow = {
    "format": 1,
    "name": "audit-table-dimensions",
    "inputs": {"source": {"type": "metric_table", "count": 1}},
    "steps": [
        {"id": "audit", "operator": "table_dimensions", "in": {"table": "source"}},
    ],
    "outputs": {"summary": {"type": "metric_table", "from": "audit.summary"}},
}
ws.run(flow=flow, provide={"source": table_object_id})
```

Register again with `replace=True` to activate an updated bundle. Earlier revisions stay in the workspace.
See `src/hicagent/library/registration.py` and [Workspace operators](../../reference/operators.md#contract-environment-entry).

## Fewer than the operator needs

An operator that needs at least k samples, pairs, bins or points for a value, and is handed fewer, writes its normal
table with the value empty, the `n` it saw, `min_n`, and `not_evaluable` (the reason in words: "2 samples needed for a
correlation, 1 given"); it does not stop the step. The engine gives data and flags; the reader concludes, so the row
says what was missing, not that something failed. Use `short_of(n, minimum, unit, needed_for)` from `_common.py`.

Declare the minimum in the operator's YAML: `min_n: {samples: 2}`, or an expression of the operator's own parameters
(`min_n: {bins: 'max_dist // bin_size + 1'}`). The plan-time refusals (`inputs: count`, `preconditions`) stay; `min_n`
covers the n that is known only at run time, such as after filtering. An operator whose code calls a function that needs a
minimum (`pearsonr`, `spearmanr`, `corrcoef`, `ttest_*`, `mannwhitneyu`, `KMeans`, a hidden Markov model fit, `get_scc`)
must declare it: the library test `tests/core/library/test_min_n_class.py` fails otherwise, and runs each declaring
operator just below its minimum.

## Cores

`ctx.nproc` is an upper bound the engine may raise: a step that runs alone, or beside few others, gets more cores than its fair share, and a checked step gets one per job first. It says how many cores the step may use, not how many its work needs.

- Use it for one pool per step, built once over large work. Never pass it to a call that is made again and again inside a loop: cooltools 0.7.0 builds a new `multiprocess.Pool` per call when given `nproc > 1` (and the step worker uses spawn, so each child imports cooltools again). A loop-pileup step measured 75 s serial and over 700 s with `nproc` 6 passed to each call.
- Declare `execution: {cores: 1}` for a serial operator. The scheduler then gives each of its jobs at most one core and hands the rest to the other ready steps in the same pass. Any positive integer `N` is the same cap at N cores per job.
- `execution: {cores: all}` is for composite operators with their own parallelism (it waits for running jobs, then gives one job all the request's cores). No declaration means the fair share.
- The load refuses `cores` that is not `all` or a positive integer. The declaration does not change any result, only which cores run it.

## An operator with several methods

Use this when one verb has more than one implementation of the same measured quantity that differ in what they run or what they output (for example a cooltools implementation and a CustardPy one). A different algorithm that gives a different quantity is another measure, not a method ([Writing operators](#1-reuse-first)). Register one operator with a `methods:` block:

```yaml
insulation:
  inputs: {...}
  params:
    method: {type: string, default: cooltools}   # required: names the default method
    window: {...}
  methods:
    cooltools:
      impl: insulation.py
      matrix_formats: [cooler]
      outputs: {track: {type: insulation_track}}
    custardpy_image:
      impl: custard_insulation.py
      container: {image: ..., commands: {...}}
      matrix_formats: [cooler, juicer_dense, juicer_hic]
      outputs: {track: {type: custard_insulation_track}}
```

- A method sets only `impl`, `container`, `matrix_formats`, `inputs` (they replace the shared inputs whole: `loop_pileup` method `juicer_apa` reads a `.hic` file and a loop set, not matrices and expecteds), `outputs`, `params` (its own parameters, added to the shared ones), `reads_facts`, `sources`, `settings` and its description (`does`, `reference`, `implementation`). Everything else in the registration is shared by all methods. The schema check, the compiler's reference requirements and its format hint read every method (a measure may lock a method's own parameter, e.g. `insulation.normalization`).
- **Versions.** The default method's version hashes exactly what the operator hashed before it had methods: the shared part with the default method's fields in their old place, and the `method` parameter left out. So the version and every step key of the default path stay byte for byte the same. Another method's version hashes the shared part plus its own fields and its name. A step's reuse key leaves `method` out at the default and has it for any other method.
- **Wiring.** The compiler and the runner take `impl`, `container`, `matrix_formats` and the output types from the method the step names, so a measure that locks `<step>.method` gets that method's wiring statically. The method must therefore be known at compile time; an unknown one is refused.
- **Load checks.** The default must name a declared method, every method declares its outputs, and a method's `matrix_formats` must be formats the engine knows (`cooler`, `juicer_dense`, `juicer_hic`).
- Methods that read different formats or return different types are the point of this block; two methods that differ only in a parameter value need no `methods:`, they are one operator with a parameter.

## Measured times of your own hosts

An operator's `cost:` says why a job is slow and when (`basis`, `when`, `explicit_bin`, `alternatives`); a set that runs it on its own hosts
adds the measurements to it, in its own file `costs/<operator>.yaml`, so the operator the set requires names no run, host or dataset of
anyone's:

```yaml
# sets/lab/costs/hiccups_loops.yaml
observations:
  - {wall_s: [163, 163], cores: 8, host: euphonium, workload: "one 2.41 GB .hic, chr21 and chr22", source: "/path/to/run.log", reference_only: true}
methods:                       # the cost a method declares of its own (a `cost:` inside the method)
  custardpy_juicer:
    observations: [...]
```

The rows are appended to the operator's (or the method's) `observations`, in the file's order; the same checks apply (`source`, `host` and
`workload` on each). The operator or method must declare a `cost` already (the file explains a basis, it does not replace one), and a set
may write the file only for an operator it requires. A cost is no part of an operator's version, so adding or editing a row changes no reuse key.

## After writing

Compare a new operator's numbers with the original script or the mature library on the same input, then with the reference answer. Run an edge input as well (an empty chromosome list, a chromosome the assembly does not have, an all-NaN column) and check that it errors with a clear message, or reports the problem, and does not go silently wrong. Put checks on the steps the main path actually uses, with a trap case for each ([Checks](checks.md)).
