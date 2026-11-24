---
title: Measure parameters
status: current
source: "src/hicagent/measure_schema.py (module text, LEVELS, strict and variant checks, refusal texts, multiple_errors); src/hicagent/compiler.py (parameter resolution, optional control); assets/sets/core/measures/*.yaml; assets/sets/core/variants/*.yaml"
---

# Measure parameters

A measure's meaning and its parameters have one source: the measure file. The engine enforces it. A template, a
variant or a call can change a parameter only as far as the measure allows, and a result that was computed another way
carries another name. This page lists the fields a measure uses for this and what the engine does with each. How to
write a measure as a whole is in [measures and question templates](../guides/assets/measures-and-queries.md).

## Strict and legacy measures

A **strict** measure has a `parameters:` map, a `family` and at least one `golden` reference. Every parameter its
fragments read is declared there, apart from selections (which samples, conditions, pairs and chromosomes) and
switches (which outputs or branches are on). A measure without the map is **legacy**; it must be listed in its set's
`assetset.yaml` `legacy_measures`. The library loads only when both hold. The list only shrinks: in this release it is
empty in the core and lab sets, so every shipped measure is strict.

## The parameters map

```yaml
parameters:
  <name> | <operator>.<param>:
    level: locked | profile_overridable | runtime_slot
    default: <value>            # or default_from: <rule>
    source: {paper: <key>, where: ...} | {tool: <name>, version: <v>, where: ...} | {library: <reason>}
    alternatives: [{value: ..., source: ...}]   # optional, data only
    multiple_of: <name>                         # optional
    applies_with: {<id part>: [<kind>, ...]}    # optional
```

The key is a vocabulary concept (`window`, `bin_size`) or an operator parameter the measure pins
(`contact_decay.view`). Type, unit and meaning stay in the vocabulary concept. Operator defaults the measure does not
name stay with the operator registration, which records its own source.

### Levels

The level says who may change the value. The table lists the writers and how a change is recorded.

| `level` | Measure file | Variant | Template | Call |
| --- | --- | --- | --- | --- |
| `locked` | sets it | no | no | no |
| `profile_overridable` | sets it | yes, and the result's id changes | no | yes, and the result's id carries the value |
| `runtime_slot` | sets the default | yes | yes (`parameter_overrides`) | yes |

- `locked`: the value is part of what the measure measures. Another value is another measure.
- `profile_overridable`: a convention with an outside origin, for example a thresholding method or a group count.
  Set it in the call with `param=value` in `params`, or choose a named variant. A listed alternative carries its
  source, and other values are marked non-standard. Use `{"value": v, "reason": "..."}` to record a reason.
- `runtime_slot`: a value the caller chooses for the question, for example the distance ranges of a P(s) slope.

### Derived defaults

`default_from: <rule>` instead of `default` derives the value from the data, for example
`dataset.finest_shared_resolution:mcool` (the finest resolution every selected sample has in cooler format) or
`dataset.shared_resolution_near:25000`. Derivation is where a value comes from, not who may change it, so it combines
with any level: a locked derived value is set by the plan alone, a derived runtime slot may be pinned by a call. A
rule is allowed only when results at different resolved values still answer the same quantity. The rules are engine
code; a measure file holds no free code.

### Sources

Every entry has a `source`. `paper` keys must exist in `references/papers/`; `tool` needs a `version`; `where` points
at the section, figure, function argument or file line. `library: <reason>` marks a value the library chose without an
outside source. It is allowed on `runtime_slot` entries, and on a `locked` value whose paper leaves the number open,
next to the paper whose procedure it parameterizes. A `profile_overridable` entry always needs a paper or a tool.

### Whole bins: `multiple_of`

`multiple_of: bin_size` on a length in base pairs says the tool needs it as a whole number of bins (a cooltools
insulation window, a pileup flank). At compile every resolved value, and each element of a list, must be a positive
whole multiple of the resolved `bin_size`. Otherwise the call is refused at `params.<name>` with the nearest valid
values. The value is never rounded, because a rounded value is a different quantity.

## Canonical id

Every delivered measure has a canonical id, which the receipt lists under `how.measure_recipes`:

```text
measure[@variant][part=value,...]        e.g.  boundary_retention[boundary_source=registered,match_tolerance_bins=1,window=200000]
```

- **Qualifiers** (`qualifiers:`, such as `window`) are swept values; each value is part of the id and must be a
  `runtime_slot`.
- **`@variant`** names a variant that sets a conventional parameter, including an exact match from a direct call.
- **Conventional call changes** appear as `parameter=value` with a JSON value, sorted with qualifiers and id parts.
- **Id parts** name which positions or inputs defined the quantity (below).
- Derived values (the resolved bin size) and selections do not enter the id; the receipt records them.

Two results are directly comparable only when their ids are equal. `family:` groups the recipes of one concept for
search.

### Id parts: `id_parts`

An id part names a choice, made by the data or by a switch, of which positions or inputs define the quantity. It is
a list of cases, matched in order against the run's resolved values after the depth plan:

```yaml
id_parts:
  boundary_source:
    cases:
    - {when: {registered_sample_boundaries: 'on', boundary_depth_seeds: 'off'}, kind: registered}
    - {kind: called}
```

`on` and `off` stand for a non-empty and an empty switch or list; other values compare as given. The last case has no
`when`, so every run gets a kind. The kind enters the id, and the receipt row says why.

### Parameters that apply to some kinds only: `applies_with`

`window: {applies_with: {domain_source: [called]}, ...}` says the window shapes the number only when the domains are
called. When the run's kind is not listed, a swept parameter does not fan out (the step runs once), it leaves the
canonical id, and its `how.params` row says `applies: false` with the reason.

## Switches and add-on outputs

- **`switches: [<switch>, ...]`**: the vocabulary switches that naming this measure turns on (for example a recovery
  reading). They gate output, so they are never `parameters` entries. The load check accepts only switches the
  measure's verdict, template or fragments gate on.
- **`needs_control: optional`** on a `secondary_outputs` entry: an output that needs the control condition (a change
  against it) while the measure's own reading does without it. A call that gives no control is then planned without
  that output, and the reply names it. Without the key a measure whose outputs need the control asks for it.

## Variants

A variant is a named file, `variants/<name>.yaml` with `kind: variant`, that sets values for the measures it extends.
It replaces copying a measure to change a convention, and it is how a lab or a pipeline's defaults are registered:

```yaml
kind: variant
name: custardpy_defaults
extends:
- group: boundary-family             # the fragment group whose template parameters receive the values
  overrides:
    windows:
      default: [100000, 500000, 1000000]
      source: {tool: CustardPy, version: 3.5.1, where: scripts_custardPy/cooltools_insulation.py:219}
```

- A call selects it with `preset=<name>`. Every override needs a source.
- An override may touch only `profile_overridable` and `runtime_slot` parameters; a locked one does not load.
- Each block names its `group:`. A block may add `measures:` to say when it is used (one of them is named in the
  call); every named member of the group then receives the value.
- A measure whose `profile_overridable` value changed gets the id `<measure>@<variant>` and needs its own golden
  reference. A variant that changes only runtime slots keeps the core id and is named as the profile in the receipt.
- Everything the variant does not override follows the core measure, so a fix in core reaches the variant.

## Golden references

`golden:` lists reference directories by name. Each holds a direct run of the standard tool: the command, the image
digest or tool versions, the inputs with their sha256, the parameters (equal to the measure's resolved parameters for
those inputs), and the outputs with their sha256, plus optionally which columns are compared and with what tolerance.
The library test runs the measure through the engine on those inputs and compares. The references are kept outside
the asset repository, because their inputs are real datasets; a public install skips these tests and can check only
the recorded hashes.

## What a refusal says

A call that sets a parameter above its level is refused before anything runs, at `params.<name>`:

- **locked**: the parameter is part of what the measure measures, with its value and source; a call cannot change it;
  the measures of the same family are named, or "none is registered"; drop the parameter to run the measure as
  defined.
- **not whole bins**: the value the call gave is not a whole number of bins at the resolved bin size; the nearest
  valid values are given. A default (the measure's or the template's) that is not whole bins on the grid is not
  refused: the nearest whole multiple is used, a tie (x.5 bins) rounds down (500 kb at 40 kb is 12.5 bins, so
  480 kb), a list keeps each value once, and the plan page says it, e.g. "Default windows 200000, 500000 → 200000,
  480000 (whole bins at bin_size 40000: 500000 is 12.5 bins, a tie, rounds down to 480000; …)".

A library that breaks a rule is refused when it loads, with the file and the rule: a missing source or golden
reference, a fragment parameter the measure does not declare, a template `parameter_overrides` entry on a
non-runtime-slot parameter, a variant override of a locked parameter, a variant block without its group, an id part
case that can never match, a switch the measure does not gate on.
