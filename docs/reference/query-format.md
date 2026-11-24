---
title: Query format
status: current
source: "assets/queries/*/query.yaml; assets/fragments/*/fragment.yaml; src/hicagent/library/load.py; src/hicagent/compiler.py; src/hicagent/planning.py; src/hicagent/finding.py; src/hicagent/dataset.py; assets/tools/render.py"
---

# Query format

Read this when writing a query or a fragment, or when changing how the compiler expands one. Documentation
paths are relative to `docs/`; code and asset paths are relative to the repository root. The [reference index](index.md)
says when to read which reference page.

A query is a YAML manifest of steps and scientific decisions. The compiler expands its includes into a flat
plan. The caller can fill only the parameters the manifest declares.

The loader (`src/hicagent/library/load.py`) does not validate a query's schema. It reads
`assets/queries/<name>/query.yaml` and `assets/fragments/<name>/fragment.yaml`, joins `auto_measures` and
`measure_switches` into `measures`, and keeps the rest as data. Every other key is read where it is used: by the
compiler (`src/hicagent/compiler.py`), the planner (`planning.py`), the find page (`finding.py`) or the
generator (`assets/sets/core/tools/render.py`).

## How the shipped queries are written

Each shipped query has two parts in one file. The hand-written head gives its identity, text, measures, overrides
and comparison recipe when applicable. The following marker separates it from the generated tail.

```text
# ---- generated below by tools/render.py from measures/ and vocabulary/; not written by hand ----
```

The renderer writes `parameters`, `inputs`, `steps`, `outputs`, `measure_outputs`, `depth_rule`, `delivers` and
`limits` from the head, the measure registry (`measures/`), the comparison recipes (`comparisons/`) and the parameter
vocabulary (`vocabulary/`). Change those inputs and regenerate with `python scripts/assets/render.py`; do not edit the
tail by hand.

## Fields

| Key | Content | Read by |
| --- | --- | --- |
| `format`, `kind` | `1` and `query` (`fragment` in a fragment file) | library loader |
| `name`, `title` | `name` is the directory name and the call name; `title` is a one-line English title | find, planner |
| `question` | The question the query answers, in one sentence | find, planner |
| `questions` | Further phrasings of questions it can answer | find, planner |
| `use_when`, `avoid_when` | When to use it and when not. Text, or a list of texts | find, planner (`planning.py`: matched against a request; shown as "use when" / "avoid when") |
| `requires` | Engine-checked data requirements. Give a list with one requirement per mapping. `conditions: {min: n}` counts compared conditions, `replicates: {min: n}` counts samples per condition, `resolutions: [bp, …]` lists resolutions every sample must register, and `declared: [fact, …]` with `of: <input>` lists facts an input object must carry. Counts also accept `max` or an exact integer. The loader rejects malformed entries. | loader and compiler (`requires`, `requirement_errors`) |
| `find_needs_any` | Vocabulary concepts for a query that answers one specific comparison (a ranking, an effect ratio). Find subtracts one point from its score when the request mentions none of them, so a general overview that shares all the same measures does not win a tie | `assets/sets/core/tools/find_short.py` |
| `measures` | The measures the question names: `{measure, primary?, when?, optional?}`. `when` names a switch parameter | loader, planner, compiler |
| `auto_measures` | Measures the generator adds to every plan that compares conditions (for example the label check); `{measure, when, auto}` | loader (joined into `measures`) |
| `measure_switches` | Maps a measure to the switch parameter that turns it on (`{measure: parameter}`) | loader (becomes `when` on the entry) |
| `measure_outputs` | For each measure, the step outputs it is read from; the plan computes only what the asked measures need | compiler (`compiler.py`), failure reporting |
| `inputs` | Each input's `type`, `select` from the dataset, `count`, optional `replaces: <step id>` | compiler |
| `parameters` | The caller's parameters (below) | compiler |
| `parameter_aliases` | Maps a prefixed name used by an included fragment to the plain parameter name | compiler, `api.py` |
| `steps` | Ordered steps (below) | compiler |
| `outputs` | Each output's `type` and `from` (a step id, or `step id.output name` for several outputs), optional `summary` (the conclusions file) and `answer` (the main table) | compiler, delivery |
| `depth_rule` | Per family seeds parameter: which measures have an equal-depth reading, whether each is depth-sensitive, which comparisons it covers | `src/hicagent/depth_rule.py` |
| `delivers` | The delivered quantities: `{quantity, table, columns?, where?, note?, when?, measure?}`. An included fragment's items come along (their `when` switch gets the `as` prefix); an item of the same name overrides, and `{quantity, drop: true}` removes one | `src/hicagent/delivers.py` |
| `limits` | What the query does not handle | find, cards |
| `standard_defaults` | A parameter default that follows a published workflow's convention: `{parameter: {name, rule, source}}`. The plan states the rule and source when the default was used | compiler, `chrom_scope.py` |
| `examples` | Optional minimal calls: `dataset`, `query` or `flow`, `params`. `flow` is relative to the query directory and find returns an absolute path | find |
| `run_help` | One sentence of usage advice returned by find beside the example | find |
| `implementation` | Optional libraries and versions for the authored question. | asset renderer |
| `parameter_overrides`, `template_limits` | Head keys of generated queries. `parameter_overrides` changes a generated parameter's `default`, `default_from` or `basis`. `template_limits` adds limits specific to the question. | `assets/sets/core/tools/render.py` |
| `comparison` | Name of the comparison recipe used by a generated question. | `assets/sets/core/tools/render.py`, plan and receipt |

The query version comes from the resolved definition, including its comparison recipe. `Library.query_status`
uses review and run records for that version. [Versions and review status](library-layout.md)

The agent matches `question`, `questions`, `use_when` and `avoid_when`. The engine verifies `requires`.

### Parameters

A parameter declares `type` and `basis` (the reason for its default or its meaning), and optionally:

| Key | Meaning |
| --- | --- |
| `default` | A literal default |
| `default_from` | A computed default (below) |
| `suggest` | When the parameter has no default, the options offered: `all_samples`, `sample_condition_count`, `condition_groups`, or an option list name known to the dataset (`shared_bin_sizes`) |
| `dataset_key` | The dataset convention to read instead of the parameter's own name (for example a family's `bin_size` read from the dataset's `decay_bin_size`) |
| `dataset_default: false` | Ignore the dataset's value for this name |
| `item_choices` | Allowed entries in a list of names. Repeated names are used once, in caller order. |
| `depth_match: true` | The parameter is an equal-depth switch; the plan names it when depths differ by two-fold or more and none is on |

**Types** are `int`, `float`, `bool`, `string`, `list`, `mapping`, `condition` (a dataset condition, aliases
accepted), `sample` (a dataset sample), `region`, `locus`, `null`, and `list[…]` of these. A list of types allows
any of them.

**Resolution order** for an omitted parameter (`parameter_default`, `src/hicagent/compiler.py`): the caller's value;
the `suggest` shortcuts `all_samples` and `sample_condition_count`; the same-name (or `dataset_key`) entry of the dataset's
`defaults`, unless `dataset_default: false`; the manifest `default`; `default_from`; and, if the parameter has
`suggest` and exactly one option exists, that option. Otherwise the parameter is pending and the call is asked for
it. In a caller flow, a literal `default` takes precedence over the dataset default unless the parameter sets
`dataset_default: true`.

**`default_from` sources**:

| Source | Value |
| --- | --- |
| `dataset.other_conditions` | all conditions except the control; with a `condition_order`, the conditions of the order |
| `dataset.factor_order` | the control, then the compared conditions (treatment factors, not a time order) |
| `dataset.time_order`, `dataset.condition_times`, `dataset.time_unit` | the groups ordered by the registered time axis; their times; the axis unit |
| `dataset.finest_shared_resolution` | the finest bin size every selected sample registers |
| `dataset.shared_resolution_near:<bp>[:<formats>]` | the shared bin size closest to `<bp>`; with formats (`mcool`, `mcool,juicer_dense`), only sizes every sample has in one of them |
| `dataset.shared_resolution_near:<bp>?<switch>:<on-bp>` | with the list switch on, the shared bin size closest to `<on-bp>`, taking precedence over the dataset default. With the switch off, the dataset default or the shared bin size closest to `<bp>` applies. A caller-supplied bin size takes precedence in either case. |
| `dataset.matrix_chroms_except:<chrom,…>` | the chromosomes the registered matrices cover, except those named |
| `dataset.paired_controls`, `dataset.single_samples`, `dataset.library_qc` | the registry's paired controls; samples alone in their condition; on when the registry has library statistics |
| `dataset.registered_loops`, `dataset.registered_boundaries[:<bin>:<windows>]`, `dataset.registered_features:<role>` | switches that are on when every selected sample registers its own loop calls, boundary calls at that scale, or annotations of that role |
| `external_sets.loop_set`, `external_sets.peak_set`, `external_sets.gene_set` | the registered loop sets; the peak sets declared for the selected conditions; the registered gene annotation when exactly one gene set is registered (none or several: empty) |
| `external_sets.role:<role>` | the registered external sets declared with that role (`declare.role`) for the dataset's assembly (a declared assembly must equal the dataset's); none registered = none |
| `loops.sample_calls` | on unless the loop positions are fixed by an external set and no per-sample call was asked for |
| `assembly.autosomes`, `assembly.view` | the assembly's autosomes; its preferred compartment view |
| `assembly.view:<parameter>:<value>=<view>,…` | the named view when the earlier recipe parameter has that value (`compartment_method:custardpy_juicer=chrom`: CustardPy's Juicer PC1 is per whole chromosome), otherwise the assembly's preferred compartment view |
| `groups.reference_members` | the control's members |
| `samples.conditions` | number of conditions selected |
| `query.<query name>.<parameter name>` | another query's default |
| `param:<parameter name>` | the resolved value of an earlier parameter |
| `chroms_of:<parameter>` | the chromosomes of an earlier locus parameter |
| `min_items:<n>:<parameter>` | `[enabled]` when the earlier parameter resolves to at least `n` items, else `[]` (compile-time values, no data read) |

See [compile and execute](../method/compile-and-execute.md), "Compile".

### Inputs

Write input selections in dataset concepts. `select` names parameters, for example
`{conditions: [$reference_condition, $conditions], bin_size: $bin_size}`; the engine expands it to those samples'
matrices at that resolution (`Dataset.select`). The keys:

| Key | Meaning |
| --- | --- |
| `conditions` or `samples` | Select by condition or sample name. With a caller's `groups` (or `confirmed_groups`) the grouped members are used |
| `bin_size` | Resolution |
| `exclude_samples` | Samples to omit. If unset, the same-name parameter is used |
| `include_paired_controls` | Add the registered paired control of each selected sample |
| `feature_roles`, `registered_features` | Keep samples that have (default) or lack (`registered_features: false`) dataset annotations of those roles |
| `file: hic`, `optional` | Select each sample's registered `.hic` instead of a matrix. If none of the selected samples registers one, the selection errors; with `optional: true` (the input is read only by some methods, `count: {min: 0}`) it is empty |
| `external_sets` | Select external sets (peaks, loops, TADs, genes, signal tracks, processed tables) by name |

A matrix object carries its format (`cooler`, `juicer_dense` or `juicer_hic`). An operator reads the formats its
registration lists in `matrix_formats` (default: cooler only); the compiler stops a plan that binds another format
and names the samples and the operators that read it. Callers can pass object IDs through `provide`, checked against
`count` and `type`.

## Steps

Each step takes one of these forms.

```yaml
- id: <step ID>
  operator: <operator name>          # Operator step
  in: [<input or earlier step ID>, …] # In registered input-slot order, or a mapping {input slot: reference}
  params: {<operator parameter>: $query_parameter | literal, …}   # A list passes same-name parameters
  for_each: <input or step ID>        # Optional, run once per object
  why: <one sentence>                # Optional basis for a fixed scientific decision

- id: <step ID>
  script: scripts/<filename>.py  # Script step written by the agent using the interface in the operator reference
  in: {<name>: <input or earlier step ID>, …}
  inputs: {<name>: <type>, …}    # Types read
  environment: <image name>      # Defaults to the set’s execution_environment
  defines: <measure name>       # Optional for a top-level script. Publishes a workspace candidate
  reads_facts: {<input slot>: [<fact name>, …]}  # Facts read by the calculation
  outputs: {<name>: <type>, …}   # Types written
  parameters: {<parameter name>: {type: …}, …}   # Optional type checks
  params: {…}
  method: {does: …, reference: {source: …}, limits: …}   # Optional method and provenance

- include: <query or fragment name>   # Include the full steps of another query or fragment
  as: <prefix>
  bind: {<included query input>: <current query input or step ID>, …}
  params: {<included query parameter>: $current_query_parameter | literal, …}   # Optional. See "Include" below

- id: <step ID>
  for_values: {<variable name>: $list_parameter | [literal, …], …}   # Expand the steps for each value group. Without for_values, one expansion as a named group
  steps: [ …the forms above… ]
  outputs: {<name>: <step ID or output in steps>}        # Export all values' outputs under "step ID.name"
```

See [operators](operators.md), "Operator interface", for the script-step interface.

- Compilation expands the query to one flat manifest. `when` controls switches, `for_values` expands values and
  `for_each` expands jobs per object. The compiler orders the expanded steps by their input dependencies.
  A consumer can appear before its producer in the manifest. Cycles are compilation errors. The executor
  runs a step when its inputs are ready. See `src/hicagent/compiler.py` and `src/hicagent/executor.py`.
- **Write decisions fixed by the algorithm as literals**, for example `params: {measure_calling_sample: false}`, and
  give the basis in `why`. Declare adjustable method choices and sample or condition identities as parameters or
  switches in the authored manifest.
- A `for_each` step runs once per object, with one object in that input in `in`. Later steps referring to the step
  receive the gathered list of outputs across those jobs. To pair another input by sample, write `{from: <reference>, match: <fact name>}`,
  selecting the object with the same fact value. A missing match errors unless `optional: true` is set for objects
  that may lack counterparts (such as a `.hic` for cooler-only samples); the operator then receives an empty slot
  (`count: {min: 0}`). To receive the whole set, for example when downsampling to the shallowest selected sample,
  use `{from: <reference>, all: true}`: the slot receives all objects even when the step expands on this reference.
- `for_each` also takes a list of `{from: <reference>, when: <switch>}`, selecting an item by switch as in input
  binding. Write the same list for the input slot in `in`.
- For a step with several outputs, use `step ID.output name` for one output. The step ID alone refers to all outputs.
- Operator input slots with a minimum `count` of zero may be omitted. Compilation fills them with `[]`. Positional
  lists can omit trailing optional slots and mappings can omit any optional slot.
- If an input declares `replaces: X` and the call supplies it with `provide`, skip X and use the input objects as its
  outputs. Skip steps that only supply X too. Without this input, X runs normally.
- Steps, input references and outer outputs support `when: $list_parameter`, skipping on an empty list. Strings work as
  switches with empty strings off. `when: [$list_A, $list_B]` enables the step, reference or output only when all
  lists are nonempty. For several sources with separate switches, write a list in the slot with plain references or
  `{from: <reference or list of references>, when: ...}` entries; each is selected by its own switch and the retained
  objects are concatenated in list order.
- Steps can declare `passthrough_single: <input>`. When the input contains one object, use it directly and skip the
  step, for example when the reference has a single sample and needs no pooling.
- **Checks are placed by the engine during compilation.** Each operator declares its checks in its registration
  (see [operators](operators.md), "Operator registration" and [checks](checks.md)).
- **Script steps** are treated like operators in a query, with registered outputs and reuse keys. The script content
  and local helper hashes identify the executable. Script steps are marked unreviewed. A top-level script with
  `defines` can publish its calculation as a workspace candidate. [Workspace measures](delivery-and-save.md#workspace-candidate-measures)
- **Include** expands in place at compilation. Included steps are inserted in order with prefixed IDs. Inputs use
  `bind` where given, or outer inputs of the same name and type. Included parameters use explicit `params` first,
  then same-name outer query parameters or outer `for_values` variables, then the included query's defaults. The
  compiler's `includes` marks each source as `explicit`, `inherited`, `caller` or `default`. Parameters used by
  included steps without defaults or same-name outer parameters must be bound in `params`. Parameters used only by
  an included `select` do not need binding because included inputs come from `bind`. Callers can use
  `run(params={"alias.parameter": value})`, where the prefix is the `as` alias or step ID and the suffix is a
  declared included parameter or non-fixed operator parameter. Literals fixed in `params` or steps are reviewed
  choices and cannot be overridden. All included inputs must be wired explicitly in `bind` or automatically by outer
  name and type; supply `[]` for unused inputs with minimum `count` zero. Compilation errors for missing inputs name
  the include alias, slot and `bind` form. Inactive includes are not checked. Refer to included `outputs` as
  `alias.output name`. The expanded query has one layer with no runtime subqueries.
- A measure include names a registered definition or a workspace candidate. For example,
  `{include: {measure: reference_pc1}, as: axis}` makes its typed output available as
  `axis.reference_track`. Another measure can use it with
  `{include: {measure: compartment_strength}, as: strength, bind: {reference_track: axis.reference_track}}`.
  Use `describe(names=["compartment_strength"])` to find its input slots and output ports, the names and types
  a flow can connect. An unbound dataset input uses the measure's registered selection. An explicit binding
  supplies the input directly. A workspace candidate can expose free typed slots that the caller must bind or
  provide. It can also take `revision` alongside `measure` to select an immutable version. The compiler keeps
  the producers needed by the requested outputs and checks.
- List parameters inside lists expand in place to a single list, for example `sample_order: [$samples, extra]`.
- **`for_values`** expands at compilation. Each value group gets a copy of the steps with IDs
  `step ID.vindex.original step ID`; each is a normal step that can be reused separately. Outer `outputs` refer to
  block `outputs`; nested blocks export level by level. Outer output names for several values expand to `name`,
  `name.1`, and so on.
- **Named groups.** Without `for_values`, a block expands once with IDs `step ID.original step ID`; this only names a
  sequence. The delivery identity column `branch` comes from the expanded path. Steps under an include alias or block
  named `depth_baseline` or `depth` take that branch, other steps take `main`; on `depth`, `depth_seed` is the
  block's `seed`. A fragment outside a seed block but with `seed` bound on its include also takes `depth` and the
  bound seed. Outside steps reading a whole seed block combine draws and remain `main`.
- **Fragments** are `assets/fragments/<name>/fragment.yaml` with `kind: fragment`. They use the query format except
  for one `does` in place of `title`, `question`, `use_when` and similar fields, and no input `select`, because the
  including query `bind`s all inputs. Fragments are include-only, cannot `run` alone, and are absent from the find
  catalogue (`find(query="fragments")` lists them). Write a sequence once as a fragment when at least two queries
  use it or one uses it twice.
- An input slot `type` can be a list such as `[track, table]` on an operator or query, accepting any listed type.
  Output slots use one type only.

## Comparison recipes

The asset set defines named recipes in `comparisons/<name>.yaml`. A recipe can inherit from a parent through
`extends`. It can specify a `condition_axis`, a `contrast` with the replicate ruler, a per-measure `course`,
the `readings` to expose, and a `combine` step across measures. The measure entries supply the per-sample source,
value column, scale and unit. For example, `control_replicates` sets `contrast: {within: reference}`.
`time_course_endpoints` uses that control ruler with ordered conditions and `trajectory_steps`.
`treatment_factor_comparison` uses unordered treatment labels and passes endpoints to `factor_comparison`
for effects, similarity, ranking and ratios.

Use `compose(measures=[…], comparison="treatment_factor_comparison", params=…, plan_only=true)` to prepare an
explicit comparison over selected measures. `compose(base=…, add=[…], drop=[…])` carries the base recipe and
its defaults and limits. The receipt records `derived_from`. A derived plan keeps the question's attribution
and has its own review status.

In an authored flow, bind a comparison to measure aliases from earlier includes. This example assumes the
flow has declared `reference_condition` and `condition_order` and has already included compatible measures
as `counts` and `slope`.

```yaml
- include: {comparison: treatment_factor_comparison}
  as: effects
  bind: {measures: [counts, slope]}
  params: {reference_condition: $reference_condition, condition_order: $condition_order}
```

Use typed outputs such as `effects.effects` in an output declaration or downstream input. The recipe uses
the same typed step construction as Compose. It needs the registered per-sample values for each selected
measure. A table of across-pair distances alone cannot supply those readings.

## Prepare and confirm

Use `explain(flow=…, params=…, request_id=…)` to prepare the authored file. The request ID is optional.
Resolve any required choices and explain again. Confirm a ready plan with MCP `run(plan_id=…)` or Python
`ws.run_plan(plan_id)`. The plan fixes the resolved bindings, settings and executable sources for that
submission. [Delivery and redo](delivery-and-save.md#prepare-confirm-and-redo-a-run)

## Example: multifactor boundary classes and enrichment

The shipped query `assets/sets/lab/queries/boundary-multifactor-enrichment/query.yaml`, trimmed where marked with `…`.
It is a thin query: one `include` of the `boundary-multifactor-family` fragment, which holds the operator chain;
the parameters, inputs, outputs and deliveries below the marker are generated from the two measures it names.

```yaml
format: 1
kind: query
name: boundary-multifactor-enrichment
title: Multifactor boundary classes and peak loop gene DE enrichment
question: Which fixed boundaries change under multiple perturbations, and which classes overlap peaks, loops and
  differential genes beyond random backgrounds?
questions:
- Classify boundaries by arbitrary factor groups and annotate loops and differentially expressed genes.
use_when:
- Full pooled-reference CustardPy boundary classification with downstream biological annotation.
avoid_when:
- RNA-seq alignment or fitting differential-expression models is required.
measures:
- measure: custard_boundary_multifactor_classes
  primary: true
- measure: custard_boundary_class_annotation_enrichment
# … template_limits, parameter_overrides, standard_defaults (hand-written head keys)
# ---- generated below by tools/render.py from measures/ and vocabulary/; not written by hand ----
parameters:
  reference_condition: {type: condition, basis: The control condition (the other conditions are compared with it).}
  conditions: {type: 'list[condition]', default_from: dataset.other_conditions, basis: 'The conditions compared with the control, the control itself excluded.'}
  bin_size: {type: int, default_from: 'dataset.shared_resolution_near:25000', dataset_default: false, basis: Analysis resolution. CustardPy and Nakato 2023 Methods use 25 kb; the caller may select another shared resolution.}
  factor_groups: {type: mapping, basis: Arbitrary factor names to lists of measured conditions; never inferred.}
  delta_threshold: {type: float, default: 0.13, basis: Nakato 2023 Methods threshold on CustardPy natural log1p scores; never cooltools log2.}
  mean_score_min: {type: float, default: 0.3, basis: Original get_averagedIS_for_boundaries filters average score across all samples > 0.3.}
  # … further parameters
inputs:
  matrices: {type: matrix, select: {conditions: [$reference_condition, $conditions], bin_size: $bin_size}}
  reference_matrices: {type: matrix, select: {conditions: [$reference_condition], bin_size: $bin_size}}
  peaks: {type: peak_set, select: {external_sets: $peak_sets}, count: {min: 0}}
  tads: {type: tad_set, count: {min: 0, max: 1}, select: {external_sets: $tad_sets}}
  # … degs, tested_genes, loops, genes, processed_de, boundary_background
steps:
- {include: boundary-multifactor-family, as: full, bind: {matrices: matrices, reference_matrices: reference_matrices, tads: tads, peaks: peaks, loops: loops, genes: genes, degs: degs, tested_genes: tested_genes, processed_de: processed_de, boundary_background: boundary_background}}
outputs:
  reference: {type: boundary_set, from: full.reference}
  values: {type: custard_boundary_values, from: full.values}
  # … further outputs
measure_outputs:
  custard_boundary_multifactor_classes: [reference, values, deltas, positions, evidence, summary, scores]
  custard_boundary_class_annotation_enrichment: [annotations, random, enrichment, annotation_summary]
delivers:
- quantity: CustardPy multifactor boundary classes — positions
  table: boundary_multifactor_classify/positions.tsv
  columns: [classification, selected_rule]
  note: 'Primary quantity. '
  measure: custard_boundary_multifactor_classes
# … further delivered quantities
limits:
- 'Descriptive configurable class rules; random enrichment is conditional on the declared universe, not evidence of causality.'
# …
```

In this example:

- `measures` names the two measures the question is read through. `measure_outputs` says which step outputs each
  measure needs, so a call that asks for `measures: [custard_boundary_multifactor_classes]` prunes the annotation
  and enrichment steps.
- `matrices` expands, for the conditions the caller gives, to the cooler or Juicer maps of the control and the
  compared conditions at `bin_size`. `reference_matrices` expands to the control's maps only (a measure's `reference_maps: merged` makes it one map per condition, the registered merged map in place of the replicates it was merged from). Inputs with
  `count: {min: 0}` (`peaks`, `tads`, the gene and loop sets) are empty when their parameter is `[]` and the steps
  that read them are skipped.
- `bin_size` reads the dataset's `defaults` unless `dataset_default: false`, as here; with no value it takes the shared
  resolution closest to 25 kb (`default_from: dataset.shared_resolution_near:25000`). `conditions` defaults to all other
  conditions.
- The single step includes the fragment as `full`; its outputs are referred to as `full.<name>` in `outputs`.
- `delivers` ties each delivered table to the measure it answers and names the main columns.
