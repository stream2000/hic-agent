---
title: Defining measures and question templates
status: current
source: "docs/reference/query-format.md; docs/design/datasets-and-queries.md; glossary/; vocabulary/; assets/measures/decay_slope.yaml; assets/measures/replicate_rule.yaml; assets/fragments/decay-family, decay-slope; assets/queries/structure-change-recovery/query.yaml; assets/tools/render.py"
---

# Defining measures and question templates

A **measure** says how one quantity is read. A **question template** (a *query* in code and files) says which measures answer one scientific question. This page shows how to write each, using the shipped `decay_slope` measure and the `structure-change-recovery` question as the worked example. For the field list of the query manifest see the [Query format reference](../../reference/query-format.md); for why the quantity is defined once and shared, see [Datasets and queries](../../design/datasets-and-queries.md).

## Why a separate measure layer

Structural decisions that belong to the question, such as which samples call the reference boundaries, are fixed in the question's steps. Decisions about how to compute a *valid quantity* are not: the primary readout, the bias correction, the baseline, the criterion. Those go in a measure that every question shares. Then two questions that read the same quantity read it the same way, and a question only chooses measures and fills open parameters.

## Defining a measure

A measure is one file, `assets/measures/<name>.yaml`, with `kind: measure`. Work through these parts in order.

**1. Say what is read.**

| Field | Content |
| --- | --- |
| `measure`, `title` | The name (file name) and a short English title |
| `says` | What the quantity is and how the verdict is reached, in plain sentences, including what it does *not* say and which sibling measure does |
| `user_says` | Several phrasings of the questions this measure answers, in the words of a user, not of the method |
| `unit`, `sign` | The unit of the numbers on its card; `sign: none`, or `{positive: <meaning>, of: [columns]}` when a sign carries direction |
| `source` | `paper:` keys from `references/papers/` and `tool:` the function or column it is computed with. A measure's source is a paper or a tool, never an agent's script |

**2. Say how it is computed.**

| Field | Content |
| --- | --- |
| `fragment`, `output` | The fragment that computes it, and the output of that fragment holding the primary result |
| `secondary_outputs` | Other outputs delivered with it. An entry may carry `needs_control: optional`: an output that needs the control condition (a change against it) and that the measure's reading does without. A call that names the measure and gives no control is then planned without it; the output is left out and named. Without the key a measure whose output needs the control still asks for it (the P(s) ratio's ratios and verdict) |
| `depends` | The operators it needs |
| `needs` | Data requirements, for example `samples: 2` |
| `parameters` | Every parameter that decides the number, each with its `level` (`locked`, `profile_overridable`, `runtime_slot`), its `default` or `default_from` rule and its `source`. Selections and switches are not declared here. Field by field: [Measure parameters](../../reference/measure-parameters.md) |
| `fixed` | Prose: the choices that make this quantity what it is, with the reason (the values themselves are `locked` entries in `parameters`) |
| `applies` | `{when: <text>, not_needed: [<premise>, ...]}`: when the measure applies and which premises it does not need (for example that a caller's gene tables come from the Hi-C cultures). The describe page shows it as given; the engine does not evaluate it. The same map may sit once on a vocabulary input (`vocabulary/inputs/<slot>.yaml`) and then shows on every measure that reads it, unless the measure has its own. How each caller file is matched to the Hi-C maps is not written here: the page derives it from the compiled flow (`inputs_matched`, `src/hicagent/input_matching.py`), and `tests/core/library/test_inputs_matched.py` requires every measure that reads a caller's file to have those lines or an `applies` |
| `switches` | Vocabulary switches that naming the measure turns on, for example a recovery reading |
| `family`, `golden` | The concept the measure belongs to (for search; may equal its name), and the golden reference directories its numbers are checked against |
| `qualifiers` | Qualifiers that split the quantity into blocks, for example `window` for a measure computed once per insulation window |

**3. Say how it is judged.**

| Field | Content |
| --- | --- |
| `primary`, `secondary`, `baselines` | The primary readout, secondary readouts, and the baselines the verdict is read against |
| `verdict` | `none` for a descriptive measure, or `{by: pair_contrast, value, direction, directional, within, result_key}` for the replicate-against-replicate rule |
| `pair_value` | The scale of the pair difference the verdict compares (log2 ratio, fraction, correlation, difference or distance). Required when `verdict.by` is `pair_contrast` |
| `bias` | What can mislead a reader of this number |
| `depth_sensitive` | `{sensitive: true|false, basis, source}`: whether sequencing depth moves the result; descriptive measures are not declared sensitive |

**4. Say what it delivers and what it cannot say.**

| Field | Content |
| --- | --- |
| `delivers` | One entry per table: `quantity`, `table`, `columns`, optional `where` to pick rows and `note` |
| `limits` | `text` and `when` entries stating what the measure cannot say |
| `card_value` | The table and column the card's headline number comes from |
| `status`, `missing` | `status: not_implemented` with a `missing` list registers a measure that is planned but not computable; a query cannot name it |

### Worked example: `decay_slope`

`assets/sets/core/measures/decay_slope.yaml`, abridged:

```yaml
kind: measure
measure: decay_slope
title: P(s) slope change
says: >-
  Each sample's P(s) slope in each distance range: the balanced curves of the chromosomes combined
  weighted by n_valid, and a least-squares fit of log10 P against log10 s over the log bins in the range.
  Pairs of samples are compared as |slope difference|, cross-condition pairs against within-condition
  pairs, one verdict per distance range. It says whether P(s) falls faster or slower across the range;
  whether contacts at some distances are more or fewer than the control is decay_ratio.
user_says:
  - is the P(s) slope steeper or shallower after treatment, does the distance decay fall faster or slower
unit: slope (log10 P against log10 s, negative, more negative = faster decay)
sign: none
direction_words: {higher: shallower, lower: steeper, says: "a P(s) slope is negative, so a higher slope is shallower"}
source:
  paper: [lieberman_aiden2009, open2c2024, schwarzer2017, gassler2017]
  tool: cooltools.logbin_expected and cooltools.combine_binned_expected; decay_band_slopes
pair_value: absolute difference of the P(s) slopes of two samples
fragment: decay-slope
output: pairs
depends: [contact_decay, decay_band_slopes, sample_pair_difference, pair_contrast]
needs: {samples: 2}
bias: The choice of distance range changes the conclusion, so each range is decided separately.
baselines: [pairs of control replicates, pairs of treated replicates]
verdict:
  by: pair_contrast
  value: difference
  direction: distance
  directional: false
  within: both
  result_key: decay_slope
fixed:
  curve: balanced, chromosomes combined weighted by n_valid
  log bins: 10 per decade
  fit: at least 3 log bins in the range, otherwise empty
family: decay_slope
golden: [decay_measures, decay_curve_plot]
parameters:
  slope_ranges:
    level: runtime_slot
    default: [[100000, 1000000], [1000000, 10000000]]
    source: {library: 'distance ranges have no common default in the field; the researcher sets them'}
  bin_size:
    level: runtime_slot
    default_from: dataset.finest_shared_resolution:mcool
    source: {library: 'the finest resolution shared by the selected data in cooler/mcool'}
  contact_decay.view:
    level: locked
    default: chrom
    source: {tool: cooltools, version: 0.7.0, where: 'expected_cis view_df=None'}
  contact_decay.bins_per_decade:
    level: locked
    default: 10
    source: {tool: cooltools, version: 0.7.0, where: 'logbin_expected bins_per_order_magnitude=10'}
delivers:
  - quantity: P(s) slope difference per pair
    table: sample_pair_difference/pairs.tsv
    columns: [branch, depth_seed, low_bp, high_bp, sample_a, condition_a, sample_b, condition_b, value_a, value_b, difference]
    where: {analysis: decay_slope}
limits:
  - text: Bins are judged range by range; a change at loop scale and one at compartment scale can be opposite.
    when: {}
```

Points to notice:

- `says` and `user_says` are written for a reader and a matcher, not as method names. The measure also tells the reader which sibling (`decay_ratio`) answers the neighbouring question.
- The slope is negative, so the unit says so and `direction_words` is required: the card must say in words which way a quantity moved ("shallower"), not print a sign.
- `fixed` says in prose what makes this *this* quantity; `parameters` holds the values with their levels. `slope_ranges` is a `runtime_slot` because a method may read several distance ranges; the log-bin layout is `locked` because curves binned differently cannot be divided bin by bin. `bin_size` is derived from the data (`default_from`) and a call may pin it.
- `golden` names the direct cooltools runs the measure's numbers are checked against.
- `verdict` uses the library's replicate rule, the measure `replicate_rule`: an effect is "beyond replicate variation" only when every cross-condition pair is further apart than every within-condition pair. A measure never writes its own threshold for this.
- The measure does not name a question, a dataset or a published finding.

Before you add a measure, check that no existing measure answers the same user phrasing. If a published workflow defines the same quantity, follow its default as the primary readout and add other readings beside it.

## Adding or changing a parameter

Every parameter that appears in a query or a fragment is a concept in `vocabulary/`:

```yaml
- name: slope_ranges
  type: list
  unit: '[[bp, bp], ...]'
  means: Distance ranges of the P(s) slope [[lo, hi], ...] (bp, ends included), one verdict per range.
  in_question: genomic distance ranges of the P(s) slope, [[lo, hi], ...] bp
```

`means` is the single definition. `render.py` copies it into the start of the parameter's `basis` wherever the parameter is used, and a fragment may add its own words after it. The default lives in the measure that reads the parameter (`parameters:` above). When every measure of a fragment group declares it, the composer takes the group's shared default from them, so the fragment and the vocabulary entry carry no default; measures of one group must agree on a shared parameter's level and default. A default needs a source, a unit where it has one, and no mention of any question or dataset.

## Defining a question template

A question template is `assets/queries/<name>/query.yaml`, with an optional `README.md` for method notes. It has two halves, and you write only the first.

### The head (hand-written)

From `structure-change-recovery`, abridged:

```yaml
format: 1
kind: query
name: structure-change-recovery
title: <what it answers, in a sentence a user would say>
question: <the question in full, with the quantities named>
questions:
  - <other phrasings, in the words of a user>
use_when: <data the question needs and the request it fits>
avoid_when: <the neighbouring question to use instead, and when it does not apply>
requires: []
measures:
  - measure: boundary_retention
    primary: true
  - measure: loop_recovery
    primary: true
    when: recovery
  - measure: decay_slope
    primary: true
  - measure: decay_slope_recovery
    primary: true
    when: recovery
parameter_overrides:
  recovery:
    default: [enabled]
    basis: <why this question turns the switch on>
```

- **`question`, `questions`, `use_when`, `avoid_when`** are what a request is matched against. Write them in the user's words; name the neighbouring question in `avoid_when`.
- **`measures`** lists the measures. `primary: true` marks the ones the answer leads with. `when: <switch>` includes a measure only when that list parameter is non-empty; `optional: true` lets it be skipped when its inputs are absent. A measure registered as `not_implemented` cannot be named.
- **`parameter_overrides`** changes the default or the basis of a parameter for this question only, and states why. It may touch only `runtime_slot` parameters (or the template's own); a lab convention is a variant, which a call selects with `preset=`. `standard_defaults` records a published or standard default (name, rule, source) where the question defaults to one.
- **`template_limits`** states what this question alone cannot say. What each measure cannot say comes from the measure.
- **Optional head keys:** `ruler: control_replicates` reads the noise ruler only from the control's replicate pairs, for questions where treated conditions may differ in depth or noise from the control; `find_needs_any` lists vocabulary concepts a request must mention for the question to rank first.

### The generated half

Below the marker line `render.py` writes `parameters`, `inputs`, `steps`, `outputs`, then `delivers` and `limits`:

- `parameters`: the union of the parameters of the named measures' fragments, with `basis` taken from the vocabulary.
- `steps`: each measure's fragment is included (`include: decay-family`, `include: same-depth`, …) and wired. Verdict steps get their parameters from the measure's `verdict`.
- `delivers`: every `delivers` entry of every measure named, tagged with the measure name and the switch that enables it.
- `limits`: the template's own `template_limits`, then each measure's and each parameter's limits.

Run `python scripts/assets/render.py` after any change to the head, the measures, the fragments or the vocabulary. One command rewrites every generated part, in the set that holds it: the build tool's parameter text, then the engine's own generator (`python -m hicagent.library.check --write`, the code that composes the half below the marker) for every `queries/*/query.yaml`. A measure that gains or changes a `summary:` (or `verdict:`, `delivers:`, a switch) moves the half below the marker of every template that names it, so run the command and commit the rewritten templates with the measure. `--check` fails if the generated half is out of date. Do not edit the half below the marker.

## Checklist for a new measure or question

1. No existing measure or question covers the phrasing; neighbours are named in `says` and `avoid_when`.
2. Every parameter is in the vocabulary; every default has a source; no default names a dataset, run or paper's conclusion.
3. Every parameter the measure's fragments read is in `parameters` with a level and a source; what makes it the same quantity is `locked`; a value from a pipeline's convention is `profile_overridable` and other values go into variants; it has a `family` and a `golden` reference.
4. A verdict uses the replicate rule; `pair_value`, `unit` and (for negative levels) `direction_words` are present; `source` names papers registered in `papers.yaml` and a tool.
5. `limits` say what the number cannot show.
6. `render.py` and `render.py --check` pass; the core tier passes.
7. The question's `measures:` list and text were reviewed against the question a user would ask ([how a change reaches a release](index.md)).
