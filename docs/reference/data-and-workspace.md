---
title: Data and workspace
status: current
source: "docs/engine/data-and-workspace.md:1-155"
---

# Identity records, workspaces, and Datasets

Read this when changing registration, materialization, object IDs, or external set import, or when reading workspace records. Documentation names are relative to `docs/`, for example [`engine/operators.md`](operators.md). Code and asset paths are relative to the repository root. See the reference index for when to read this page. [`ENGINE.md`](index.md)

## An identity record

An identity record is `identity.json` in the object directory. It is immutable after registration. Changes produce a new object.

```json
{
  "format": 1,
  "object_id": "bnd-3f9a1c2b7d10",
  "type": "boundary_set",
  "content": {"hash": "sha256:…", "files": [{"path": "data/boundaries.parquet", "hash": "sha256:…"}]},
  "facts": {
    "reference": {"value": {"assembly": "hg38", "chroms": [["chr1", 248956422]], "lengths": "exact"}, "source": "engine"},
    "binning":   {"value": {"bin_size": 25000, "digest": "sha256:…"}, "source": "data"},
    "sample":    {"value": "CTCFKD_1", "source": "declared"},
    "condition": {"value": "CTCFKD", "source": "declared"},
    "called_on": {"value": [{"sample": "CTCFKD_1", "condition": "CTCFKD", "matrix": "mat-91c0…"}], "source": "engine"},
    "derivation": {"value": {"method": "cooltools.insulation", "window": 500000, "threshold": "Li"}, "source": "engine"}
  },
  "unknown": {"replicate": "not available"},
  "provenance": {"kind": "query", "query": "boundary-diff", "query_version": "sha256:…", "step": "ref.boundaries",
                 "operator": "call_boundaries", "operator_version": "sha256:…", "run": "run-20261111-093012-a1b2c3",
                 "inputs": {"track": ["ins-7d21…"]}, "params": {"window": 500000, "threshold": "Li"},
                 "reuse_key": "sha256:…", "library": "sha256:…", "output": "boundaries", "stats": {}},
  "label": {"origin": "candidate_query", "checks": "all_passed"}
}
```

- **`facts`** gives every fact a source: `data` (from the data or file facts recorded in Dataset registration), `engine` (recorded by engine or operator), or `declared` (user declaration). Source is recorded for checks to consider at their discretion.
- **`unknown`** lists missing sample, condition, Replicate, reference assembly, and binning values. An unknown field is absent from `facts`. Unknown does not mean consistent.
- **`provenance`** identifies the source. Template-step outputs record template and version, step, operator (script path for script steps) and version, run ID, input objects, parameters, reuse key, library version, the step output, and operator statistics. Matrices from Dataset registration and imported external sets use `kind: dataset`. External sets also record set name and source file path, size, modification time, and hash. Engine delivery bundles use `kind: engine_delivery`.
- **`label`** has two fields.
  - `origin` records Provenance: `reviewed_query` for reviewed templates, `shipped_query` for templates of the asset release (not the workspace's own library), `ran_query` for workspace templates that ran, and `candidate_query` for candidates or unsaved template files. Script outputs have at most `candidate_query`. If upstream outputs have a lower grade, use the weakest upstream grade. Dataset-registered objects and external sets have `dataset` and do not lower downstream grades. Bundles have `engine_delivery`.
  - `checks` records the checks through this step in the run that produced the object. Subsequent reuse runs put their check status in their own receipts and Run returns. Values are `all_passed`, `some_unchecked`, `some_accepted`, and `none_recorded` (no check ran through this step; written from 11-21, earlier objects say `all_passed` for an empty list). If the latter two apply, use `some_accepted`. Dataset objects and delivery bundles have empty `checks`.

**Facts shared by all types** are assembly `reference` (name and analyzed chromosome names and lengths), `binning` (resolution and Bin table digest), `sample`, `condition`, and `replicate`.

**How output facts are determined**

- Inherit sample, condition, and Replicate from the one source object, either the `for_each` object or the sole input. Outputs of multiple objects leave these uninherited and rely on engine records written by the operator, for example samples participating in measurement.
- Inherit reference assembly and binning from inputs when the operator registration or script step output declares `inherit`. Record `engine` as source. For binning inherit only resolution. On types with declared coordinate columns, compute Bin table digest anew from output coordinates and record `data` as source.
- At registration, for types with coordinate columns, check every interval ends within the inherited chromosome length and interval width equals inherited resolution except at chromosome ends. A mismatch is an operator error, failing the step without registration.
- Values from operator `StepOutput.facts` are registered as engine records, for example calling condition, derivation, or per-region eigenvector.
- The calling condition `called_on` is a list even for one source. Leave unreadable conditions null. Checks treat null conditions as unknown without inferring from sample names.

## Object IDs and content hashes

- **Object IDs** have a type prefix followed by twelve hexadecimal digits.
  - For a step output, use the type catalogue `prefix` and take hex digits from sha256 of type, content hash, the step's reuse key, and output name. Run ID and time are excluded, so rerunning the same calculation returns the same object ID.
  - For a Dataset matrix, take hex digits from sha256 of type, file content hash, mcool internal path, and declarations (sample, condition, Replicate, etc.).
  - For an imported external set, take hex digits from sha256 of type, content hash, derivation, and declaration. Content hash comes from source sha256, adapter, type, and options, excluding paths. Reimporting the same file and declaration from a different path gives the same ID. Different declarations give different objects.
- **Output content hash** hashes sorted relative paths and file sha256 values for every data file.
- **External matrix files** (e.g. mcool under `/data/hicagent/benchmark-inputs`) take whole-file sha256 from Dataset registration. On use, compare only size and modification time. Compilation names mismatching files and a person updates the registration. A changed hash creates a new object, and outputs depending on the old object are not reused. Each mcool resolution is a matrix object identified by file hash and internal path. See "Datasets."
- **Run IDs** use `run-YYYYMMDD-HHMMSS-<six hexadecimal digits>`.

## Importing external files

Matrices are objects generated directly from Dataset registration (see "Datasets"). Unregistered interval files (external Loop tables, ChIP-seq Peaks, boundary or TAD tables) can be imported as **external sets** in two ways with the same rules.

- Add them ahead of time to `external_sets` in Dataset registration.
- Declare them in Run's `external_sets`. The engine imports read-only before compilation, recording the declaration in the Dataset workspace's `external_sets.json`. Future runs use the set name directly without altering the original registration or files. [`engine/operations.md`](operations.md), "Run"

A declaration gives a file path, type, adapter, `declare`, and `options`.

| Adapter | Type built | Required coordinate columns |
| --- | --- | --- |
| `loop_bedpe` | `loop_set` | `chrom1, start1, end1, chrom2, start2, end2` |
| `peak_bed` | `peak_set` | `chrom, start, end` |
| `boundary_table` | `boundary_set` or `tad_set` if explicitly selected | `chrom, start, end` |
| `gene_bed` | `gene_set` | `chrom, start, end` |
| `motif_bed` | `motif_set` | `chrom, start, end` |

- `declare` requires `coordinate_system`, `condition`, `cell`, `source`, and current `role`. Supply optional `assembly` only when the file's source (GEO, ENCODE, or paper) specifies it. A declared assembly that differs from the Dataset errors. Examples do not prefill the assembly. When an example once carried the matrix's version, an agent copied it without verification.
- Assembly check (`hicagent/assembly_check.py`). Compare every imported set's coordinates against candidate assemblies registered in `assets-layered/references/assembly_check/` with chromosome lengths and RefSeq TSS.
  - Length. A row starting at or beyond a chromosome end rules out that assembly. All rows within length only indicate compatibility.
  - Known Loci. Compare fractions of row centers within 3 kb of TSS on two assemblies of the same species with paired rows (McNemar). Say coordinates are likely on one version only if it has significantly more and is itself above chance. Without enrichment draw no conclusion.
  - Store the result as object fact `assembly_fit`. If the assembly is undeclared or evidence points elsewhere, add a line to `how.coordinates`. If a row starts at or beyond a matrix chromosome end and stops import, the error also shows which assemblies' bounds it fits.
  - The engine retains the declared assembly and reports evidence.
  - Stop at compilation (`compiler.assembly_mismatch`). When an imported input's `assembly_fit.likely` differs from the matrix, add a mismatch check `assembly`. run, run(plan_only), and compose including explain stop before computing and return "Not run". Only existing import facts are read, so there is no added time without such sets. On stopping, `hicagent/lifting.py` maps sets to the matrix assembly using the chain in `references/liftover.yaml` and UCSC liftOver (image in `references/images/`). Write under delivery `lifted/` while preserving originals. Reuse the lifted output on the next stop for the same set. The page gives row counts lifted and not lifted, chain, and copyable `params` and `external_sets`. If coordinates really are on the matrix assembly, run unchanged with `accept=["assembly"]`. Without a chain, state what disagrees and omit a call.
- Chromosome scope (`src/hicagent/chrom_scope.py`). For chromosomes in registered sets (tracks or intervals) and matrices but absent from `chroms` or `*_chroms` (excluding `exclude_chroms`), compilation records names, row counts, and set names in `how.chroms_excluded`. The plan, reply, and card tops each mention it. In result tables the classifying operator (currently `compartment_domain_coverage`) labels those objects `excluded_by_chroms` with no class. Default `chroms` stays the assembly autosomes, and callers include chrX explicitly. Sex chromosome copy number varies between samples, so following registered files as the default would make the same question mean different things across Datasets. Tested in `tests/core/engine/test_input_checks.py`. ([pitfalls](../guides/assets/pitfalls.md))
- `options.columns` maps the table's coordinate columns to the source columns. `options.header: false` indicates no header. Read by column name and leave coordinates as supplied.
- If `options.header` is absent and fields two and three of the first line are integers, read without a header. Headerless BED and BEDPE need no option. Take coordinates from the first columns, with subsequent BED fields `name`, `score`, `strand` or BEDPE fields `name`, `score`, `strand1`, `strand2`. Retain extra columns by number (`"9"`). For headerless files `options.columns` accepts zero-based columns (`{"chrom": 0, "start": 1, "end": 2}`) or names in file order, naming only the first columns if shorter.
- Report only the first validation issue per set. Stop further validation on bad column count or index. For invalid coordinate columns report the row count, first five row numbers, and verbatim first row. (a headerless BED6 once put every row of a 559,000-character file in the error).
- If a set's declaration fails, its selecting inputs (`inputs.<slot>.select`) are listed under `then` in that set's first error ("as a consequence: … these go away once the declaration is fixed") instead of separate "the dataset has no external set" errors. Declaration field errors (assembly, adapter, type, etc.) for all sets still return together. Content validation stops for that set after reporting a missing coordinate column or its first invalid one (lead, 11-15).
- Imported objects store `coordinates.parquet` (coordinates) and `annotations.parquet` (remaining source columns and source row numbers). Facts record six declaration fields, derivation (adapter, coordinate convention, choices, coordinates unmodified), calling conditions (declared condition, cell, and source), and row count.
- Validate the whole batch first: required fields, adapter and type compatibility, readability, coordinate columns, nonempty chromosomes, and integer coordinates. Report all problems at once and import only when all pass.

## An earlier run's objects as inputs

A later request in the same workspace may take objects an earlier run made (loops, boundaries, a track, a table) as
inputs, by content (decision D77; `hicagent/earlier_objects.py`). One reference form names the object:
`{"object": "<object id>"}`, `{"hash": "sha256:<content hash or a unique prefix of at least 12 hex characters>"}`, or `{"run": "<run id>", "output":
"<run output, step id, step.output or operator>"}`; keys may be combined (they must agree), and `type` may be added.
`detail(run_id=..., section="steps")` lists the objects each step made.

- `external_sets={name: reference}`: the name stands for the object wherever a set name goes (`anchor_sets`,
  `boundary_sets`, a flow input's `select.external_sets`), in compose and in flows. It holds for that call only: it is
  not written to `external_sets.json`, so it never becomes a default of a later run. A registered set's name is not
  taken.
- `provide={input: reference}`: a flow input without `select`; or a step output as the plan lists it (step id,
  `step.output`, an include's `alias.output` that stands for one step), which the object then replaces. The replaced
  step, and the steps only it needed, are not run. The plan shows that input as `given:<name>`. One object is not given
  for every copy of a `for_values` block: each copy is named by its own step id.

The compiler refuses, before anything runs, a reference that names no object or several (it lists them), keys that
disagree (it names the one: not an output of that run, another content hash), an object of another type than the input or the replaced output, an object no run made, and an object whose files no longer
hash to its content hash. A fresh workspace (an evaluation's) holds no earlier object, so such a reference is refused
there. The object is used as it is (no copy). The receipt's `earlier_objects` records, per object, its content hash,
the run and step that made it, that run's plan identity, and the inputs that took it; the run's `position_sources`
name it with its run. A downstream step's reuse key reads the content hash, not the run, so the same content named
another way reuses the same job.

At delivery `earlier_differences` compares the sets of positions and tracks the run made or reused (objects whose
table has coordinates: boundaries, loops, peaks, a position set, an insulation track; not a measure's table, as
unrelated measures share a type and an operator) with the objects, of other content, earlier runs in the workspace
made of the same kind (type, operator, output) from the same sources (the same objects no run made at the
root of the lineage): the parameters that took effect along each lineage (effective values, e.g. balancing inherited
from `like`; parameters with no effect and sample, condition, replicate left out), the steps only one ran, the row
counts, and the positions both have (up to 500,000 rows a side; an unreadable earlier file is not compared). A value
held only by a step one side alone ran is that step's; a parameter one side set on a step both ran is named when
nothing else differs. Per object, the latest earlier run is named whose closest object of the kind was made with other
settings; a run that made one with the same settings or the same content (another window of the same operator
aside) is passed over, and a
pair with the same settings and other content (another library version) is not named. Only the most downstream such
objects are named. The reply says it in one line
per kind and earlier run, so neither reuse nor a recomputation hides that an earlier run did it with other settings.

## Workspace layout

The default workspace root is `$HICAGENT_RUNS/workspaces/<Dataset name>/`. Set the parent with `HICAGENT_WORKSPACES` or supply a path when opening the workspace.

```text
<workspace>/
  workspace.json               Format version, creation time, and the database path and UUID
  .metadata/workspace.sqlite3  Authoritative metadata (objects, reuse, receipts, lifecycle records, asset revisions)
  .metadata/writer.lock        One engine process owns the workspace at a time
  dataset.json                 Dataset registration, Dataset name and file sha256
  external_sets.json           Runtime external sets (see "Importing external files")
  history.jsonl                Executed run assets, parameters, and sources, without results (`engine/operations.md`, "Find")
  local/                       Writable layer of local templates, retained like history (`engine/delivery-and-save.md`, "Saving a successful query file")
    queries/<query name>/       Saved successful workflows or manually added templates (layout as asset set queries/<query name>/)
    ran/<query name>/ran.yaml   Successful runs of asset set templates in this workspace
    .query-staging/, .query-history/   While saving and for old directories replaced by same-name versions
  objects/<object ID>/
    identity.json              Identity record, whose presence registers the object
    data/                      Data, with external matrices only pointed to by identity record
  reuse/<reuse key>.json        Reuse index from keys to object IDs and runs
  runs/<run ID>/
    receipt.json               Receipt
    staging/                   Running outputs, renamed into objects/ on registration
    checks.json                Per-unit details for each check
    methods.json               Method cards for each operator used
    outputs/, reports/         Per-object output lists and per-job statistic lists
    delivery-files.json        Files delivered to caller and hashes
```

- The database is created at the current schema and is the authority; the JSON files beside it are exports written after each commit (replayed on reopen if interrupted). Queries read directories directly.
- A workspace the engine did not create (an older file-only or host-local-database workspace, or a database the manifest does not name) is refused, never upgraded in place: start a new workspace. This repository has no import path for older workspaces.
- Write JSON under temporary names and then rename.
- One engine process owns a workspace at a time: it holds `.metadata/writer.lock`, and a second engine on the same workspace is refused. The filesystem must support `flock`.

## Datasets

A Dataset is a YAML file in the registry directory, which the engine reads directly. The name is the file name
without its extension. People register it before asking questions and update it only when the data change;
registration is outside the agent's operations. No dataset ships with the engine. The fields, a minimal example and
a snippet that fills the file facts from an mcool are in `data/registry/FIELDS.md`; how a Juicer `.hic` is read is in
[hic-input.md](hic-input.md).

How the engine uses it follows.

- **One workspace per Dataset.** `dataset.json` in the workspace root names the registration. The workspace persists with the Dataset across runs.
- **Generate matrix objects directly from registrations.** One object's scope is a sample at one resolution. Content hash, chromosome lengths, weight columns and attributes come from registration with source `data`, without file reads or hashing. Sample, condition, Replicate, paired control, and annotation files are user-declared. A file's `sha256` is required.
- **Identify files that disagree with registration.** Compilation compares size and modification time of used files. On mismatch list the file and start no computations.
- **Aliases and defaults** come from people who know the data. Explicit caller values take precedence, and the return gives each parameter's source. Parameters lacking Dataset and template defaults are unresolved at compilation.
- Select matrices by Dataset, condition name or alias, or sample name. Select external sets by set name.
