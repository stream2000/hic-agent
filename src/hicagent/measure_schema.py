"""A measure's parameters have one source, enforced by the engine (D95; design notes are not public).

A measure file may carry `parameters:`, one entry per parameter that decides its number:

    parameters:
      <name> | <operator>.<param>:
        level: locked | profile_overridable | runtime_slot   who may change it (the ladder below)
        default: <value>  |  default_from: <rule>            the value: a literal, or a derived rule (compiler.parameter_default)
        source: {paper: <key>, where} | {tool, version, where} | {library: <reason>}   or a list of them
        alternatives: [{value, source, already_computed}]    optional; already_computed compares delivered columns
        multiple_of: <name>                                  optional: a length (bp) that must be a whole number of the
                                                             resolved parameter <name> (normally bin_size), checked at
                                                             compile; a value the call gives is refused, never rounded;
                                                             a default that is not whole bins takes the nearest whole
                                                             multiple, a tie (x.5 bins) rounds down (500 kb at 40 kb is
                                                             12.5 bins -> 480 kb), and the plan page says so
        logbin_range: <name>                                 optional: this measure's range parameter for
                                                             dataset.shared_resolution_for_log_bins
        applies_with: {<id part>: [<kind>, ...]}             optional: the parameter applies only when the run's kind
                                                             of that id part is listed; otherwise a swept parameter
                                                             does not fan out (the step runs once), it leaves the
                                                             canonical id, and its how.params row says applies: false
                                                             with the reason

    level                the measure   a variant   a template   a call
    locked               sets it       no          no           no
    profile_overridable  sets it       yes (id @v) no           yes (the id carries the value; non-standard when not in alternatives)
    runtime_slot         default       yes         yes          yes

A strict measure may also carry `switches: [<vocabulary switch>, ...]`: the switches that naming the measure turns on
(the composer reads them as a legacy measure's `open`); switches are never `parameters` entries.

A measure without `parameters:` is legacy: it must be listed in its set's `assetset.yaml` `legacy_measures`. The list
only shrinks; a new measure is strict (a map, every entry with a source, a `family`, at least one `golden:` reference
directory). For a legacy measure the engine maps `fixed_params` to locked and leaves every other parameter as today
(a call or template may set it).

Variants (`variants/<name>.yaml`, kind: variant) replace the named parameter sets: blocks of overrides, each for a
fragment group or a list of measures; an override may touch only profile_overridable and runtime_slot parameters
(a legacy measure: anything but its fixed_params). A variant that changes a profile_overridable parameter of a
measure makes a new recipe, `<measure>@<variant>`; one that changes only slots keeps the core id and is named as the
profile in the receipt (`how.measure_recipes`).

A measure may also name id parts: inputs or parameters whose resolved value decides which positions or inputs define
the quantity (a data-dependent default may choose between recipes, D95 rule 3, DESIGN §12 Q1). Each is a list of cases
matched in order against the run's resolved values, after the depth plan; the first that matches gives the kind, the
word the id carries:

    id_parts:
      <name>:
        cases:
        - {when: {<parameter>: on | off | <value>, ...}, kind: <word>, why: <optional text for the receipt>}
        - {kind: <word>}                                     the last case has no when: every value maps to a kind
        note: <optional text the receipt row always carries>

`on` / `off` hold for a switch or list that is non-empty / empty (or absent); any other value is compared as given.
A `when` names parameters the measure's template or its fragments read; a switch stays undeclared in `parameters`.

A measure may declare `readings:`, a map of named axes: the choices its conclusions can rest on, each with two or more ways to
compute the quantity (the declared readings, DESIGN-READINGS §2). An axis exists only where the library has a case for it; a
parameter that is only a plain choice stays a parameter with its `alternatives`.

    readings:
      e1_grouping:                          # the axis: one choice the conclusion can rest on
        kind: school                        # school | scenario | sensitivity
        question_names: true                # optional: two published schools, the question names one
        says: whose E1 groups the bins into A and B
        options:
        - name: shared                      # an id, unique in the axis
          says: bins grouped by the E1 of the pooled control map
          sets: {saddle_groupings: shared}  # the parameter values that define it ({} when the step writing the primary writes it)
          rows: {table: saddle/strength.tsv, where: {metric: compartment_strength}, value: value, contrast: compartment_strength}
          source: {library: ...}            # a source, as a parameter entry's
          cost: none                        # none | cheap | moderate | expensive
          default: true                     # exactly one option of the axis
        - name: own
          sets: {saddle_groupings: own}
          rows: {...}
          source: {paper: schwarzer2017, where: methods}
          cost: moderate
          computed: beside                  # beside | listed (listed when left out)
        disagree: ...                       # optional texts and flags the card reads
        agree: ...

Checked at load: an axis has a `kind`, a `says` and two or more options; each option has a unique `name`, a `says`, a
`source` and a `cost`, and exactly one option per axis is the `default`; a key of `sets` is a declared parameter or a switch of the measure and
its value one of the concept's choices (one element of a list parameter's choices); `rows.table` is a table the measure delivers,
with the columns it names; `computed: beside` is not for an `expensive` option and is for an option that sets nothing (the
primary step writes it) or one whose parameter takes a list; no two axes set one parameter. The old two-key form (`primary` /
`secondary`) is not accepted: an axis with `rows` on its options is what the card reads.

A measure may declare `summary:`, where its numbers are (stage 3, DESIGN-IMPL §2.2): one list of row specs, one shape for every
reader. The summary step (`measure_summary`) reads the delivered tables the specs name and writes the per-condition levels and
the contrasts; a card reads those, not the tables.

    summary:
      rows:                                 # one entry per quantity: {table, where, value, by}
      - {table: saddle/strength.tsv, where: {metric: compartment_strength}, value: value, by: [condition]}
      - {reading: e1_grouping:own, table: ..., where: {...}, value: value, by: [condition]}   # a reading's row
      - {table: ..., count: direction, by: [condition]}   # counts the rows of each value of a column instead of reading a value
      - {table: ..., value: random_mean, by: [...], beside: true}   # a number printed beside a quantity: levels only, no contrast
      - {table: ..., value: ..., optional: true}   # a table that may be absent writes nothing
      - {table: ..., value: verdict, verdict_of: {reference: from_condition, condition: to_condition, verdict: verdict, strength: strength}}   # a table that states its own verdict: one contrast row each, printed as the primary's verdict
      - {table: ..., value: ..., per_replicate: true}   # also one contrast row per replicate: its sign and whether it lies in the reference's replicate range
      - {table: ..., value: plateau_distance_bp, by: [chrom, condition], key: true}   # a key reading of a measure whose rows all carry a region (no one number): the card's opening line and the answer sheet state its values with their table, region by region
      - {table: ..., value: ..., beside: true, source: Gu 2026}   # a reading beside the primary names the paper or method it comes from (never "secondary")
      - {table: ..., value: n_significant, depth_dependence: {below: 0.3333, basis: ...}}   # a count: when every equal-depth seed is below that share of the full-depth count, the card says the call set depends on depth
      positions: {table: ..., value: ...}   # optional: the per-position table; its presence makes the unit "positions"
      effect: difference                    # difference | log2_ratio
      test: {pin: rank_sum_samples, source: {paper: ...}}   # optional: the source's test (a verify query's pin)
      from: {table: ..., columns: {p: ..., q: ..., p_floor: ..., effect: ...}, unit: ..., test: ...}   # an operator's own test, mapped; unit and test say what it counts and is
      headline: {order: levels}             # or {extremes: [max, min]}: describes the levels instead of testing
      nulls:                                # S3-8: the tables of association_null steps the measure serves (list them in secondary_outputs)
      - {table: association_null/x.tsv, where: {tolerance_bins: 1}, condition: sample, reference: against, region: class}

A `nulls` entry turns each row of a spatial-null table (type spatial_null) into one contrast row of design `association`: the
observed value, the effect over the null (fold or difference), the p the operator names with its floor, B and the seed.
`condition`, `reference` and `region` name the columns that supply those labels. The table must be a delivered one, with the
spatial_null columns (`observed`, `effect`, `effect_kind`, `p`, `p_floor`, `B`, `seed`, `method`, ...).

Checked at load (`row_spec_problems`): `table` is a table the measure delivers, `value` and `by` are columns it declares, and
the keys of `where` are columns. A row spec's `reading: <axis>:<option>` names a declared option, once for each quantity of a table (a reading
option has no `rows` of its own, and a measure no `card_value`: the summary rows are the card's numbers). A non-default option that is computed beside, or that sets nothing, has a row spec tagged with it; the default option's row is
the primary one, untagged.

The receipt: every `how.params` row carries `level` (and `rule` when its value came from a `default_from`), and
`how.measure_recipes` names each delivered recipe by its canonical id `measure[@variant][q=v,...]`, the qualifiers,
id parts and conventional call changes sorted together. The row gives `id_parts: {name: kind}` and `changed`
(the conventional parameters the call changed).
"""
import re
import json
from pathlib import Path

LEVELS = ('locked', 'profile_overridable', 'runtime_slot')
RANK = {level: i for i, level in enumerate(LEVELS)}
SLOT = 'runtime_slot'
CONVENTION = 'profile_overridable'
LEGACY_KEY = 'legacy_measures'
READING_KINDS = ('school', 'scenario', 'sensitivity')
READING_COSTS = ('none', 'cheap', 'moderate', 'expensive')
READING_COMPUTED = ('beside', 'listed')
AXIS_FIELDS = {'kind', 'says', 'question_names', 'options', 'disagree', 'agree', 'compare_direction'}
OPTION_FIELDS = {'name', 'says', 'sets', 'source', 'cost', 'computed', 'default', 'short', 'track', 'why'}
ROWS_FIELDS = {'table', 'where', 'value', 'contrast', 'unpair'}
SUMMARY_FIELDS = {'rows', 'positions', 'effect', 'direction', 'orientation', 'test', 'from', 'headline', 'nulls'}
SUMMARY_NULL_FIELDS = {'table', 'where', 'condition', 'reference', 'region', 'reading', 'label', 'note'}
# what a summary step reads of a spatial-null table (association_null): its columns are declared by the measure that delivers it
SUMMARY_NULL_COLUMNS = {'observed', 'effect', 'effect_kind', 'p', 'p_floor', 'B', 'seed', 'method', 'n_observed', 'n_against', 'source', 'unit'}
SUMMARY_ROW_FIELDS = ROWS_FIELDS | {'by', 'reading', 'label', 'note', 'count', 'beside', 'optional', 'per_replicate', 'unit', 'reason', 'left_out', 'verdict_of', 'depth_dependence', 'key', 'source'}
POSITIONS_FIELDS = {'table', 'where', 'value', 'by'}
SUMMARY_EFFECTS = ('difference', 'log2_ratio')
SUMMARY_DIRECTIONS = ('distance', 'similarity')
SUMMARY_ORIENTATIONS = ('reference_to_condition', 'condition_to_reference')
SUMMARY_TESTS = ('rank_sum_positions', 'rank_sum_samples', 'replicate_permutation', 'distance_permutation', 'sign_flip')
SUMMARY_FROM_COLUMNS = ('p', 'q', 'p_floor', 'effect', 'ci_low', 'ci_high', 'statistic')
SUMMARY_EXTREMES = ('max', 'min')
# Parameters that choose what is compared, not how a quantity is computed: a call's selection, never a measure's
# (their concepts' types are conditions or samples, or they are the scope names the composer lists first).
SELECTION = {'chroms', 'groups', 'confirmed_groups', 'exclude_samples', 'condition_order', 'condition_times',
             'paired_controls', 'pair_by', 'measures', 'split_half_samples'}
SELECTION_TYPES = {'condition', 'list[condition]', 'sample', 'list[sample]', "['condition', 'null']"}


class MeasureSchemaError(ValueError):
    """The library's measures, variants or templates break the parameter schema; the message lists every problem."""


def _yaml(path):
    from .library.load import _memo, parse_yaml
    return _memo('yaml', Path(path), lambda p: parse_yaml(p.read_text())) or {}


def registry(root):
    return {m.get('measure', p.stem): m for p in sorted((Path(root) / 'measures').glob('*.yaml')) if (m := _yaml(p))}


def variants(root):
    return {v.get('name', p.stem): v for p in sorted((Path(root) / 'variants').glob('*.yaml')) if (v := _yaml(p))}


def legacy_list(manifest):
    return set(manifest.get(LEGACY_KEY) or [])


def declared(m):
    """The measure's parameter entries, or None for a legacy measure."""
    p = m.get('parameters')
    return p if isinstance(p, dict) else None


def _concepts(root):
    from .library.sets import entities
    out = {}
    for c in entities(root, 'vocabulary/concepts').values():
        out[c['name']] = c
        if c.get('list'):
            out[c['list']] = c
    for s in entities(root, 'vocabulary/scales').values():
        out[s['name']] = s
    return out


def is_selection(name, concepts):
    c = concepts.get(name) or {}
    return name in SELECTION or str(c.get('type')) in SELECTION_TYPES


def template_names(key, concepts):
    """The template parameter names a declared key stands for: itself, and a list concept's list name (window ->
    windows; the composer's block variable)."""
    c = concepts.get(key) or {}
    return [key] + ([c['list']] if c.get('list') and c['list'] != key else [])


# ---- load time ----

def _source_problems(where, source, level, papers):
    items = source if isinstance(source, list) else [source]
    if not source or not all(isinstance(s, dict) for s in items):
        return [f'{where}: source is required: {{paper: <key>, where}}, {{tool, version, where}} or {{library: <reason>}}']
    out = []
    for s in items:
        kinds = [k for k in ('paper', 'tool', 'library') if k in s]
        if len(kinds) != 1:
            out.append(f'{where}: each source names exactly one of paper, tool, library (got {sorted(s)})')
        elif kinds[0] == 'paper' and papers is not None and s['paper'] not in papers:
            out.append(f"{where}: paper {s['paper']!r} is not registered in references/papers/")
        elif kinds[0] == 'tool' and not s.get('version'):
            out.append(f"{where}: tool {s['tool']!r} needs a version")
        elif kinds[0] == 'library' and level == 'profile_overridable':
            out.append(f'{where}: a profile_overridable parameter is a convention with an outside origin: it needs a '
                       'paper or a tool (D95 rule 2), not a library choice')
        elif kinds[0] == 'library' and level == 'locked' and not any('paper' in o or 'tool' in o for o in items):
            out.append(f'{where}: a locked library choice names, beside it, the paper or tool whose procedure leaves '
                       'the value open (D98); the measure\'s golden reference pins the value')
    return out


def _fragment_refs(root, name, seen=None):
    """The `$parameters` the steps of fragment `name` and of the fragments it includes read."""
    seen = set() if seen is None else seen
    if name in seen:
        return set()
    seen.add(name)
    path = Path(root) / 'fragments' / name / 'fragment.yaml'
    if not path.is_file():
        return set()
    doc = _yaml(path)
    text = json.dumps([s for s in doc.get('steps') or []])
    import re
    refs = set(re.findall(r'"\$([A-Za-z_]\w*)"', text)) | set(re.findall(r'\$([A-Za-z_]\w*)', text))
    for step in doc.get('steps') or []:
        if 'include' in step:
            refs |= _fragment_refs(root, step['include'], seen)
    return refs


def measure_problems(root, manifest, operators=None):
    """Every load-time problem of the library at root: legacy list, measure schema, the strict rule for new measures,
    variants, and templates' parameter_overrides. operators: {name: spec} (the loaded library's), for <op>.<param>."""
    from .library.sets import entities
    root = Path(root)
    measures = registry(root)
    if not measures:
        return []
    legacy = legacy_list(manifest)
    papers = set(entities(root, 'references/papers')) if (root / 'references/papers').is_dir() else None
    concepts = _concepts(root)
    problems = []
    for name in sorted(legacy - measures.keys()):
        problems.append(f'assetset.yaml {LEGACY_KEY}: {name!r} is no registered measure (take it off the list)')
    for name, m in measures.items():
        where = f'measures/{name}'
        if m.get('kind') not in (None, 'measure') or m.get('status') == 'not_implemented':
            continue
        if 'card_value' in m:
            problems.append(f'{where}: card_value is no longer read (S3-20): the card prints the summary rows; declare the '
                            'number as a summary.rows entry')
        problems += summary_problems(where, m)
        problems += beside_problems(where, m)
        problems += applies_field_problems(where, m)
        entries = declared(m)
        if entries is None:
            if 'parameters' in m and name not in legacy:
                problems.append(f'{where}: parameters must be a map of parameter entries')
            elif name not in legacy:
                problems.append(f'{where}: a new measure declares its parameters (D95: each with its level and source, '
                                'and the measure with a family and a golden reference); only the measures listed in '
                                f'assetset.yaml {LEGACY_KEY} may go without')
            continue
        if name in legacy:
            problems.append(f'{where}: it declares parameters, so it is migrated: take it off assetset.yaml {LEGACY_KEY}')
        problems += _entry_problems(where, entries, papers, concepts, operators, m.get('delivers') or [])
        if not isinstance(m.get('family'), str) or not m['family']:
            problems.append(f'{where}: family is required (the concept name search uses; it may equal the measure name)')
        golden = m.get('golden')
        if not isinstance(golden, list) or not golden or not all(isinstance(g, str) and g for g in golden):
            problems.append(f'{where}: golden lists at least one reference directory (command, image digest, input hash, '
                            'parameters, output hash; kept under the lab golden_root)')
        for q in m.get('qualifiers') or []:
            q = next(iter(q)) if isinstance(q, dict) else q
            if q not in entries:
                problems.append(f'{where}: qualifier {q!r} needs a parameters entry (level runtime_slot)')
            elif entries[q].get('level') != SLOT:
                problems.append(f'{where}: qualifier {q!r} is runtime_slot whatever its tier: its values are part of the id')
        for key in (m.get('fixed') or {}) if isinstance(m.get('fixed'), dict) else ():
            if key in entries:
                problems.append(f'{where}: fixed.{key} names a declared parameter; say it once, in parameters')
        for key in ('open', 'fixed_params'):
            if key in m:
                problems.append(f'{where}: {key} is retired for a measure that declares parameters (levels say it)')
        for o in m.get('secondary_outputs') or []:
            if o.get('needs_control', 'optional') != 'optional':   # the only value: an add-on the engine may plan without the control
                problems.append(f"{where}: secondary_outputs {o.get('output')}: needs_control is {o['needs_control']!r}; "
                                "the only value is optional (an output that needs the control, left out when the call gives none)")
        frags = [m.get('fragment'), *[o.get('fragment') for o in m.get('secondary_outputs') or []]]
        names = {n for k in entries if '.' not in k for n in template_names(k, concepts)}
        for ref in sorted(set().union(*(_fragment_refs(root, f) for f in frags if f))):
            c = concepts.get(ref)
            if c is None or is_selection(ref, concepts) or c.get('switch') or ref in names \
                    or ref in ('depth_seed', 'depth_seeds'):
                continue
            problems.append(f'{where}: its fragment reads ${ref}, which it does not declare (D95: the measure owns '
                            'every parameter that decides its number; selection parameters and switches excepted)')
        problems += id_part_problems(root, name, m)
        problems += applies_with_problems(name, m)
        problems += switches_problems(root, name, m, concepts)
        problems += readings_problems(where, m, entries, concepts, papers)
        problems += answers_problems(where, m, entries, concepts)
    problems += takes_problems(concepts)
    for stem, entry in entities(root, 'vocabulary/inputs').items():
        problems += applies_field_problems(f'vocabulary/inputs/{stem}', entry)
    problems += mixed_group_problems(root, measures)
    problems += variant_problems(root, measures, legacy)
    problems += template_problems(root, measures, concepts)
    return problems


def applies_field_problems(where, m):
    """Load-time problems of a measure's (or a vocabulary input's) `applies`: {when: <text>, not_needed: [<premise>, ...]} (read by the describe page,
    which shows it as given; the engine does not evaluate it)."""
    if 'applies' not in m:
        return []
    spec = m['applies']
    at = f'{where}: applies'
    if not isinstance(spec, dict) or set(spec) - {'when', 'not_needed'}:
        return [f'{at} is a map {{when: <text>, not_needed: [<premise>, ...]}}']
    out = []
    if 'when' in spec and not (isinstance(spec['when'], str) and spec['when'].strip()):
        out.append(f'{at}.when is a sentence')
    if 'not_needed' in spec and not (isinstance(spec['not_needed'], list) and all(isinstance(x, str) and x.strip() for x in spec['not_needed'])):
        out.append(f'{at}.not_needed is a list of premises, each a sentence')
    if not spec:
        out.append(f'{at} is empty: give when, not_needed or both')
    return out


def mixed_group_problems(root, measures):
    """A fragment group whose vocabulary scale has no default of its own (migrated: its defaults were deleted, the
    composer reads them from the members, render.strict_members) must have every member declare its parameters. A legacy
    member would leave the group without a bin_size default and the composer would fail at render time."""
    from .library.sets import entities
    out = []
    for scale in entities(root, 'vocabulary/scales').values():
        family = scale.get('family')
        if not family or 'default_from' in scale or 'default' in scale:
            continue
        legacy = [n for n in group_members(root, family, measures)
                  if declared(measures[n]) is None and measures[n].get('status') != 'not_implemented']
        if legacy:
            out.append(f"vocabulary/scales/{scale.get('name')}: the group {family} takes its defaults from its members "
                       f"(the scale has no default of its own), but {', '.join(sorted(legacy))} "
                       f"{'is' if len(legacy) == 1 else 'are'} legacy: migrate {'it' if len(legacy) == 1 else 'them'} "
                       'with the group (declare parameters, family, golden), or give the scale its default again')
    return out


def _verdict_switches(value):
    """The switch names a verdict's `when` entries carry (a string, or a list of them), at any depth."""
    if isinstance(value, dict):
        when = value.get('when')
        names = set(when if isinstance(when, list) else [when]) if isinstance(when, (str, list)) else set()
        return {n for n in names if isinstance(n, str)} | set().union(*(_verdict_switches(v) for v in value.values()))
    if isinstance(value, list):
        return set().union(set(), *(_verdict_switches(v) for v in value))
    return set()


def switches_problems(root, name, m, concepts):
    """Load-time problems of a strict measure's `switches`: the vocabulary switches naming the measure turns on (a
    legacy measure held them in `open`). Each is a concept with `switch: true` that the measure gates on: its own
    verdict names it (`verdict` ... `when: <switch>`, e.g. a recovery comparison), or its template or fragments read
    it. It gates output, so it stays undeclared in `parameters`."""
    names = m.get('switches')
    if names is None:
        return []
    where = f'measures/{name}: switches'
    if not isinstance(names, list) or not names or not all(isinstance(n, str) and n for n in names):
        return [f'{where} lists the vocabulary switches naming the measure turns on']
    out, read = [], ()
    for n in names:
        if not (concepts.get(n) or {}).get('switch'):
            out.append(f'{where}: {n} is no vocabulary switch (a concept with switch: true)')
            continue
        if n in (declared(m) or {}):
            out.append(f'{where}: {n} is declared in parameters too; a switch gates output and is not declared there')
        if n in _verdict_switches(m.get('verdict')):
            continue
        if read == ():
            read = template_reads(root, name, m)
        if read is not None and n not in read:
            out.append(f"{where}: {n} is no switch the measure's verdict, template or fragments gate on")
    return out


ID_PART_KIND = re.compile(r'^[A-Za-z0-9_.-]+$')


def _including(root, fragment):
    """The fragments whose steps include `fragment` (its group fragments, e.g. boundary-family for boundary-retention)."""
    return [p.parent.name for p in sorted((Path(root) / 'fragments').glob('*/fragment.yaml'))
            if any(s.get('include') == fragment for s in _yaml(p).get('steps') or [])]


def template_reads(root, name, m):
    """The parameter names a measure's template or its fragments read: the `$parameters` of its fragments and of the
    group fragments that include them, a group's own same-depth seeds parameter (the template names it
    <family>_depth_seeds where the fragment reads same_depth_seeds; depth_rule reads the same names), and the
    parameters of the shipped templates (queries/) that deliver the measure. None when the library holds no template
    for it (no group fragment includes its fragment and no shipped template delivers it): nothing to check against."""
    frags = [f for f in (m.get('fragment'), *[o.get('fragment') for o in m.get('secondary_outputs') or []]) if f]
    out, found = set(), False
    for f in frags:
        out |= _fragment_refs(root, f)
        for group in _including(root, f):
            found = True
            refs = _fragment_refs(root, group)
            out |= refs
            if 'same_depth_seeds' in refs:
                out.add(group.removesuffix('-family') + '_depth_seeds')
    for path in sorted((Path(root) / 'queries').glob('*/query.yaml')):
        q = _yaml(path)
        if any(isinstance(e, dict) and e.get('measure') == name for e in q.get('measures') or []):
            found = True
            out |= set(q.get('parameters') or {})
    return out if found else None


def _want(value):
    return {True: 'on', False: 'off'}.get(value, value) if isinstance(value, bool) else value


def _matches(when, values):
    for key, want in (when or {}).items():
        want, have = _want(want), values.get(key)
        if want in ('on', 'off') and (have is None or isinstance(have, list)):
            if bool(have) != (want == 'on'):
                return False
        elif isinstance(have, list) and not isinstance(want, list):
            # a list of readings (domains_from: [control, each_condition]) is the reading its first element names
            if not have or have[0] != want:
                return False
        elif have != want:
            return False
    return True


def id_part_problems(root, name, m):
    """Load-time problems of a measure's `id_parts`: the shape, a `when` naming a parameter the measure's template does
    not read, a last case with a `when` (some value would map to no kind), and a case an earlier one always shadows."""
    parts = m.get('id_parts')
    if parts is None:
        return []
    where = f'measures/{name}: id_parts'
    if not isinstance(parts, dict) or not parts:
        return [f'{where} is a map {{<name>: {{cases: [{{when, kind}}, ..., {{kind}}]}}}}']
    out = []
    read = ()   # not looked up yet
    quals = {next(iter(q)) if isinstance(q, dict) else q for q in m.get('qualifiers') or []}
    for part, spec in parts.items():
        at = f'{where}.{part}'
        if part in quals:
            out.append(f'{at}: an id part cannot share a qualifier\'s name')
        cases = spec.get('cases') if isinstance(spec, dict) else None
        if not isinstance(cases, list) or not cases or not all(isinstance(c, dict) for c in cases):
            out.append(f'{at}: cases lists maps {{when: {{<parameter>: on | off | <value>}}, kind: <word>}}, the last '
                       'without when')
            continue
        if set(spec) - {'cases', 'note'}:
            out.append(f"{at}: unknown fields {sorted(set(spec) - {'cases', 'note'})}")
        for i, case in enumerate(cases):
            c_at = f'{at}.cases[{i}]'
            when, last = case.get('when'), i == len(cases) - 1
            if 'kind' not in case or (case['kind'] is not None and (
                    not isinstance(case['kind'], str) or not ID_PART_KIND.match(case['kind']))):
                out.append(f'{c_at}: kind is one word or null to omit the part (got {case.get("kind")!r})')
            if set(case) - {'when', 'kind', 'why'}:
                out.append(f"{c_at}: unknown fields {sorted(set(case) - {'when', 'kind', 'why'})}")
            if last and when is not None:
                out.append(f'{c_at}: the last case has no when, so every resolved value maps to a kind')
            if not last and (not isinstance(when, dict) or not when):
                out.append(f'{c_at}: every case but the last names a when {{<parameter>: on | off | <value>}}')
                continue
            if read == ():
                read = template_reads(root, name, m)
            for key in sorted(when or {}) if read is not None else ():
                if key not in read:
                    out.append(f"{c_at}: when.{key} is no parameter the measure's template or its fragments read")
                for group in _group_not_passing(root, m, key):
                    out.append(f"{c_at}: when.{key} is read inside fragments/{group} but not declared by it, so the "
                               f"template's value never reaches the step that reads it (kind {case.get('kind')!r} is "
                               'unreachable): declare it in the group fragment\'s parameters')
            for j, earlier in enumerate(cases[:i]):
                first = earlier.get('when')
                if isinstance(first, dict) and isinstance(when, dict) and all(
                        k in when and _want(when[k]) == _want(v) for k, v in first.items()):
                    out.append(f"{c_at}: never matches, cases[{j}] matches first (kind {case.get('kind')!r} is "
                               'unreachable here)')
                    break
    return out


def _group_not_passing(root, m, key):
    """The group fragments including the measure's fragment that read `key` in their steps or included fragments but
    do not declare it: an include binds a same-named parameter of the including level only, so the reading fragment
    takes its own default whatever the template sets."""
    out = []
    for group in _including(root, m.get('fragment')):
        doc = _yaml(Path(root) / 'fragments' / group / 'fragment.yaml')
        if key in _fragment_refs(root, group) and key not in (doc.get('parameters') or {}):
            out.append(group)
    return out


def id_part_values(m, values):
    """({id part: kind}, [why]) of a measure for a run's resolved values (after the depth plan)."""
    kinds, why = {}, []
    for part, spec in (m.get('id_parts') or {}).items():
        case = next(c for c in spec['cases'] if _matches(c.get('when'), values))
        if case['kind'] is not None:
            kinds[part] = case['kind']
        why += [t for t in (case.get('why'), spec.get('note')) if t]
    return kinds, why


def part_kinds(m, part):
    """The kinds an id part's cases can resolve to (empty when the measure declares no such part)."""
    spec = (m.get('id_parts') or {}).get(part)
    cases = spec.get('cases') if isinstance(spec, dict) else None
    return {c.get('kind') for c in cases if isinstance(c, dict)} if isinstance(cases, list) else set()


def applies_with_problems(name, m):
    """Load-time problems of `applies_with` on a measure's parameter entries: the shape, an id part the measure does
    not declare, and a kind none of that part's cases can produce."""
    out = []
    for key, e in (declared(m) or {}).items():
        if not isinstance(e, dict) or 'applies_with' not in e:
            continue
        at = f'measures/{name}: parameters.{key}.applies_with'
        spec = e['applies_with']
        if not isinstance(spec, dict) or not spec or not all(isinstance(v, list) and v for v in spec.values()):
            out.append(f'{at} is a map {{<id part>: [<kind>, ...]}}')
            continue
        for part, allowed in spec.items():
            if part not in (m.get('id_parts') or {}):
                out.append(f'{at}: {part} is no id part of the measure (declare it under id_parts)')
                continue
            kinds = part_kinds(m, part)
            for kind in allowed:
                if kind not in kinds:
                    out.append(f'{at}: no case of id part {part} gives the kind {kind!r} (its kinds: '
                               f'{", ".join(sorted(map(str, kinds)))})')
    return out


def not_applying(m, kinds):
    """{parameter: reason} of a measure's declared parameters whose `applies_with` misses the run's kinds."""
    out = {}
    for key, e in (declared(m) or {}).items():
        for part, allowed in ((e.get('applies_with') or {}) if isinstance(e, dict) else {}).items():
            if kinds.get(part) not in allowed:
                out[key] = f'does not apply with {part}={kinds.get(part)}'
                break
    return out


def _named(query):
    named = [e['measure'] for e in query.get('measures') or [] if isinstance(e, dict)]
    return list(dict.fromkeys(named + list(query.get('measure_outputs') or {})))


def _sweep_name(q, concepts, values):
    """The template parameter a qualifier's values are read from (the list name first: window -> windows)."""
    return next((n for n in reversed(template_names(q, concepts)) if n in values), None)


def _sweep_use(library, query, values):
    """[(measure name, measure, qualifier, sweep template parameter, reason or None)] of the run's named measures: for
    each swept qualifier, whether it applies (None) or why not (`applies_with` misses the kinds `id_part_values` reads
    from the resolved values)."""
    measures = registry(library.root)
    concepts = _concepts(library.root)
    out = []
    for name in _named(query):
        m = measures.get(name)
        if not m:
            continue
        dropped = not_applying(m, id_part_values(m, values)[0])
        for q in m.get('qualifiers') or []:
            q = next(iter(q)) if isinstance(q, dict) else q
            sweep = _sweep_name(q, concepts, values)
            if sweep is not None:
                out.append((name, m, q, sweep, f'{q} {dropped[q]}' if q in dropped else None))
    return out


def sweeps_not_applying(library, query, values):
    """{template parameter: reason} of the swept qualifiers that apply to none of the run's named measures (their
    `applies_with` misses the kinds `id_part_values` reads from the same resolved values): the compiler runs such a
    sweep on one value, before the steps are built. A sweep any named measure still reads stays."""
    applies, reasons = set(), {}
    for _, _, _, sweep, reason in _sweep_use(library, query, values):
        if reason:
            reasons.setdefault(sweep, reason)
        else:
            applies.add(sweep)
    return {k: v for k, v in reasons.items() if k not in applies}


def own_switch(root, m):
    """(group fragment, switch) of the switch that turns a measure's fragment on in its fragment group (the group's
    step `{include: <the measure's fragment>, when: $<switch>}`), or None when the fragment is included without one
    switch (always on, or under a compound condition)."""
    for group in _including(root, m.get('fragment')):
        for step in _yaml(Path(root) / 'fragments' / group / 'fragment.yaml').get('steps') or []:
            if step.get('include') != m.get('fragment'):
                continue
            when = step.get('when')
            when = when[0] if isinstance(when, list) and len(when) == 1 else when
            if isinstance(when, str) and when.startswith('$') and when[1:].isidentifier():
                return group, when[1:]
    return None


def _block_switch(steps, group, switch, params):
    """The template parameter that feeds `switch` into the includes of `group` in these (block) steps: the include's
    explicit `$name`, else the switch's own name when the template has it; None when an include fixes it."""
    for step in steps:
        if 'steps' in step:
            found = _block_switch(step['steps'], group, switch, params)
            if found is not False:
                return found
        elif step.get('include') == group:
            given = (step.get('params') or {}).get(switch, '$' + switch)
            ref = given[1:] if isinstance(given, str) and given.startswith('$') else None
            return ref if ref in params else None
    return False


def measures_not_applying(library, query, values):
    """What the compiler does per measure when a sweep still runs (another named measure applies it) but does not
    apply to this measure (DESIGN §14.2, the mixed call): (later_copies, unapplied).

    - later_copies {sweep template parameter: {switch template parameter: []}}: in every copy of a block over that
      sweep but the first, the measure's own switch (`own_switch`) is off, so its steps are built once, in the first
      copy, not once per value;
    - unapplied {fragment: {qualifier: reason}}: where the measure's fragment is included, the qualifier is bound to
      null, so its tables say the value was not applied (an empty window_bp) instead of labelling them with the
      first value.
    A sweep cut to one value (`sweeps_not_applying`) needs no later copies; its measures still get unapplied. A measure
    the sweep still copies (no own switch) gets neither: each copy keeps its value as the label. A fragment or switch
    another named measure still applies the sweep to is left as it is."""
    use = _sweep_use(library, query, values)
    applying = {(m.get('fragment'), sweep) for _, m, _, sweep, reason in use if not reason}
    switches_on = {(own_switch(library.root, m), sweep) for _, m, _, sweep, reason in use if not reason}
    later, unapplied = {}, {}
    for name, m, q, sweep, reason in use:
        if not reason or (m.get('fragment'), sweep) in applying:
            continue
        once = not isinstance(values.get(sweep), list) or len(values[sweep]) <= 1   # the sweep was cut to one value
        own = own_switch(library.root, m)
        if not once and own is not None and (own, sweep) not in switches_on:
            group, switch = own
            blocks = [s for s in query.get('steps') or [] if f'${sweep}' in (s.get('for_values') or {}).values()]
            for block in blocks:
                top = _block_switch(block['steps'], group, switch, query.get('parameters') or {})
                if top:
                    later.setdefault(sweep, {})[top] = []
                    once = True
        # null only where the measure is built once; a measure the sweep still copies (no own switch: the
        # domain family's strength, which the other members read) keeps each copy's value as its label, so its
        # copies do not deliver the same rows twice under one name
        if once:
            unapplied.setdefault(m['fragment'], {})[q] = reason
    return later, unapplied


def _takes_list(concept):
    return str((concept or {}).get('type', '')).startswith('list[') or bool((concept or {}).get('list'))


def _choice_ok(concept, value):
    """Whether `value` is one of the concept's choices: a list parameter's value is one element of a choice (a list)."""
    choices = (concept or {}).get('choices') or (concept or {}).get('item_choices')
    if not choices:
        return True
    if _takes_list(concept):
        return value in {x for choice in choices for x in (choice if isinstance(choice, list) else [choice])}
    return value in choices


def _delivered_tables(m):
    """{table: the columns the measure declares for it} from its `delivers:` (a table listed twice unions its columns)."""
    tables = {}
    for item in m.get('delivers') or []:
        if item.get('table'):
            tables.setdefault(item['table'], set()).update(item.get('columns') or [])
    return tables


def row_spec_problems(at, spec, tables, *, fields=ROWS_FIELDS, shape='{table, value, where?, by?}'):
    """Problems of one row spec {table, where, value, by} (`summary.rows`, `summary.positions`): the shape, the table is one
    the measure delivers, `value` and the `by` columns are columns it declares for it, and every key of `where` is one.
    `tables`: {table: set of declared columns}; a table that declares no columns is not column-checked; `fields`: the keys a
    spec may carry (None: no check of the others)."""
    if not isinstance(spec, dict) or not isinstance(spec.get('table'), str) or ('value' not in spec and 'count' not in spec):
        return [f'{at}: rows is {shape}']
    out = []
    if fields is not None and (extra := sorted(set(spec) - fields)):
        out.append(f'{at}: unknown fields {extra}')
    table = spec['table']
    if table not in tables:
        return out + [f'{at}: table {table!r} is not declared in this measure\'s delivers']
    columns = tables[table]
    where = spec.get('where') or {}
    if not isinstance(where, dict):
        return out + [f'{at}: where is a map of column to value']
    grouping = spec.get('by') or []
    if not isinstance(grouping, list) or not all(isinstance(c, str) for c in grouping):
        out.append(f'{at}: by lists grouping columns')
        grouping = []
    value = spec.get('value', spec.get('count'))
    if 'value' in spec and 'count' in spec:
        out.append(f'{at}: a row reads a `value` column or counts the rows of a `count` column, not both')
    for flag in ('beside', 'optional', 'per_replicate', 'key'):
        if flag in spec and not isinstance(spec[flag], bool):
            out.append(f'{at}: {flag} is true or false')
    if 'unit' in spec and (not isinstance(spec['unit'], str) or not spec['unit'].strip()):
        out.append(f'{at}: unit is a non-empty string')
    if 'source' in spec and (not isinstance(spec['source'], str) or not spec['source'].strip()):
        out.append(f'{at}: source is the paper or method a beside reading comes from, a non-empty string')
    extra_cols = set()
    if 'reason' in spec:
        if not isinstance(spec['reason'], str) or not spec['reason'].strip():
            out.append(f'{at}: reason is the name of a column in {table}')
        else:
            extra_cols.add(spec['reason'])
    if 'depth_dependence' in spec:
        dd = spec['depth_dependence']
        if (not isinstance(dd, dict) or set(dd) != {'below', 'basis'} or not isinstance(dd['below'], (int, float))
                or isinstance(dd['below'], bool) or not 0 < dd['below'] < 1 or not isinstance(dd['basis'], str) or not dd['basis'].strip()):
            out.append(f'{at}: depth_dependence is {{below: a fraction between 0 and 1, basis: why}}: the card says the count depends on '
                       'depth when the equal-depth count of every seed is below that fraction of the full-depth count')
    if 'verdict_of' in spec:
        vo = spec['verdict_of']
        if not isinstance(vo, dict) or not {'reference', 'condition', 'verdict'} <= set(vo) \
                or not set(vo) <= {'reference', 'condition', 'verdict', 'strength', 'margin', 'noise', 'source'} \
                or not all(isinstance(x, str) and x.strip() for x in vo.values()):
            out.append(f'{at}: verdict_of is {{reference, condition, verdict, strength?, margin?, noise?, source?}}: the columns of {table} '
                       'that hold the earlier condition, the later condition and the verdict the table states (source: what the verdict is)')
        else:
            extra_cols |= {c for k, c in vo.items() if k != 'source'}
    if 'left_out' in spec:
        lo = spec['left_out']
        if isinstance(lo, str) and lo.strip():
            extra_cols.add(lo)
        elif isinstance(lo, dict) and isinstance(lo.get('table'), str) and isinstance(lo.get('column'), str) \
                and set(lo) <= {'table', 'where', 'column'} and (lo.get('where') is None or isinstance(lo.get('where'), dict)):
            lo_cols = tables.get(lo['table'])
            if lo_cols and lo['column'] not in lo_cols:
                out.append(f"{at}.left_out: column {lo['column']!r} is not declared for {lo['table']}")
        else:
            out.append(f'{at}: left_out is a column name or {{table, column, where?}}')
    named = {value} if isinstance(value, str) else set()
    unpaired = spec.get('unpair')
    if isinstance(unpaired, dict):
        # a table of sample pairs read per sample: `value` and the `condition` grouping are the unpaired names; the table's own
        # columns are the ones `unpair` maps from (a pair of columns per name)
        derived = set(unpaired)
        named = {c for pair in unpaired.values() if isinstance(pair, list) for c in pair if isinstance(c, str)}
        grouping_in_table = [c for c in grouping if c not in derived]
        columns_to_check = named | extra_cols | set(where) | set(grouping_in_table)
        if columns and (missing := sorted(columns_to_check - columns - {'analysis'})):
            out.append(f'{at}: columns {missing} are not declared for {table}')
        return out
    # `analysis` names which analysis of a shared table a row belongs to; no delivers entry lists it
    if columns and (missing := sorted((named | extra_cols | set(where) | set(grouping)) - columns - {'analysis'})):
        out.append(f'{at}: columns {missing} are not declared for {table}')
    return out


def nulls_problems(at, nulls, tables, m):
    """Problems of `summary.nulls` (S3-8): a list of {table, where?, condition?, reference?, region?, reading?}, each naming a table the
    measure delivers that declares the columns the summary step reads of a spatial null (association_null), and the columns the spec
    names; a `reading` is a declared <axis>:<option>."""
    if not isinstance(nulls, list) or not nulls:
        return [f'{at}.nulls: lists one or more specs {{table, where?, condition?, reference?, region?}}']
    readings = m.get('readings') if isinstance(m.get('readings'), dict) else {}
    options = {f"{axis}:{o.get('name')}" for axis, spec in readings.items() if isinstance(spec, dict)
               for o in spec.get('options') or [] if isinstance(o, dict)}
    out = []
    for i, spec in enumerate(nulls):
        here = f'{at}.nulls[{i}]'
        if not isinstance(spec, dict) or not isinstance(spec.get('table'), str):
            out.append(f'{here}: a spec is {{table, where?, condition?, reference?, region?}}')
            continue
        if extra := sorted(set(spec) - SUMMARY_NULL_FIELDS):
            out.append(f'{here}: unknown fields {extra}')
        table = spec['table']
        if table not in tables:
            out.append(f"{here}: table {table!r} is not declared in this measure's delivers")
            continue
        where = spec.get('where') or {}
        if not isinstance(where, dict):
            out.append(f'{here}: where is a map of column to value')
            where = {}
        named = {spec[k] for k in ('condition', 'reference', 'region') if isinstance(spec.get(k), str)}
        columns = tables[table]
        if columns and (missing := sorted((SUMMARY_NULL_COLUMNS | named | set(where)) - columns - {'analysis'})):
            out.append(f'{here}: columns {missing} are not declared for {table} (a spatial-null table of association_null)')
        if spec.get('reading') is not None and spec['reading'] not in options:
            out.append(f"{here}: reading {spec['reading']!r} is no <axis>:<option> this measure declares")
    return out


def beside_problems(where, m):
    """Problems of a `beside:` on a delivered table (`delivers[].beside`): the card prints that table as a pointer line after the
    block of numbers it names, so it names a reading tag of the summary rows (`primary` or the `reading` of a row spec) or the table
    of one of them. Without it the card derives the block from the summary rows read from that table, or from a table of the
    same folder."""
    rows = ((m.get('summary') or {}).get('rows') or []) if isinstance(m.get('summary'), dict) else []
    known = {'primary'} | {spec.get('reading') for spec in rows if isinstance(spec, dict) and spec.get('reading')} \
        | {spec.get('table') for spec in rows if isinstance(spec, dict) and spec.get('table')}
    out = []
    for i, item in enumerate(m.get('delivers') or []):
        if isinstance(item, dict) and 'beside' in item and (not isinstance(item['beside'], str) or item['beside'] not in known):
            out.append(f"{where}: delivers[{i}].beside {item['beside']!r} is neither `primary`, a reading of the summary rows, "
                       f"nor the table of one: {sorted(known - {None})}")
    return out


def summary_problems(where, m):
    """Problems of the measure's `summary:` (the module doc, DESIGN-IMPL §2.2): the shape, every row spec against the delivered
    tables, the optional positions table, effect, direction and orientation (a table of sample pairs; the verdict's own are the same),
    pinned test, mapped test (`from`) and headline, and each tagged row's
    reading against the declared `readings:` (named once, not also listed as the option's own `rows`; a non-default option
    the summary has to carry has a row, tagged here or its own; the default option's row is the untagged primary one)."""
    summary = m.get('summary')
    if summary is None:
        return []
    at = f'{where}: summary'
    if not isinstance(summary, dict):
        return [f'{at}: a map (rows, and optionally positions, effect, test, from, headline)']
    out = []
    if extra := sorted(set(summary) - SUMMARY_FIELDS):
        out.append(f'{at}: unknown fields {extra}')
    tables = _delivered_tables(m)
    rows = summary.get('rows')
    if not isinstance(rows, list) or not rows:
        return out + [f'{at}.rows: lists one or more row specs {{table, where, value, by}}']
    for i, spec in enumerate(rows):
        out += row_spec_problems(f'{at}.rows[{i}]', spec, tables, fields=SUMMARY_ROW_FIELDS,
                                 shape='{table, where, value, by}')
        if isinstance(spec, dict) and not isinstance(spec.get('value', spec.get('count')), str):
            out.append(f'{at}.rows[{i}]: value is the name of a column (so is count)')
        if isinstance(spec, dict) and 'contrast' in spec and not (isinstance(spec['contrast'], str) or spec['contrast'] is False):
            out.append(f'{at}.rows[{i}]: contrast is the analysis of the verdict the row is graded by, or false (no verdict applies)')
    if 'positions' in summary:
        out += row_spec_problems(f'{at}.positions', summary['positions'], tables, fields=POSITIONS_FIELDS,
                                 shape='{table, value, where?, by?}')
    if 'effect' in summary and summary['effect'] not in SUMMARY_EFFECTS:
        out.append(f"{at}.effect: one of {', '.join(SUMMARY_EFFECTS)} (got {summary['effect']!r})")
    verdict = m.get('verdict') if isinstance(m.get('verdict'), dict) else {}
    for key, allowed, verdict_key in (('direction', SUMMARY_DIRECTIONS, 'direction'), ('orientation', SUMMARY_ORIENTATIONS, 'orientation')):
        if key in summary:
            if summary[key] not in allowed:
                out.append(f"{at}.{key}: one of {', '.join(allowed)} (got {summary[key]!r})")
            elif verdict.get(verdict_key) and verdict[verdict_key] != summary[key]:
                # the verdict and the summary read the same table of sample pairs the same way
                out.append(f"{at}.{key}: {summary[key]!r} differs from the verdict's {verdict_key} {verdict[verdict_key]!r}")
    if 'test' in summary:
        test = summary['test']
        if not isinstance(test, dict) or set(test) - {'pin', 'source'} or test.get('pin') not in SUMMARY_TESTS:
            out.append(f"{at}.test: {{pin: one of {', '.join(SUMMARY_TESTS)}, source?}}")
        else:
            if 'source' in test:
                out += _source_problems(f'{at}.test.source', test['source'], None, None)
            if test['pin'] == 'rank_sum_positions' and 'positions' not in summary:
                out.append(f'{at}.test: pin rank_sum_positions needs `positions:` (the per-position table it ranks)')
    if 'from' in summary:
        mapped = summary['from']
        columns = mapped.get('columns') if isinstance(mapped, dict) else None
        if not isinstance(mapped, dict) or not {'table', 'columns'} <= set(mapped) <= {'table', 'columns', 'unit', 'test'} \
                or not all(isinstance(mapped.get(k, ''), str) for k in ('unit', 'test')) or not isinstance(mapped['table'], str) \
                or not isinstance(columns, dict) or 'p' not in columns \
                or set(columns) - set(SUMMARY_FROM_COLUMNS) or not all(isinstance(c, str) for c in columns.values()):
            out.append(f"{at}.from: {{table, columns: {{p: <column>, and any of {', '.join(SUMMARY_FROM_COLUMNS[1:])}}}, unit?, test?}}")
        elif mapped['table'] not in tables:
            out.append(f"{at}.from: table {mapped['table']!r} is not declared in this measure's delivers")
        elif tables[mapped['table']] and (missing := sorted(set(columns.values()) - tables[mapped['table']])):
            out.append(f"{at}.from: columns {missing} are not declared for {mapped['table']}")
    if 'nulls' in summary:
        out += nulls_problems(at, summary['nulls'], tables, m)
    if 'headline' in summary:
        head = summary['headline']
        if not isinstance(head, dict) or len(head) != 1 or not (
                head.get('order') == 'levels'
                or (isinstance(head.get('extremes'), list) and head['extremes']
                    and all(x in SUMMARY_EXTREMES for x in head['extremes']))):
            out.append(f'{at}.headline: {{order: levels}} or {{extremes: [max, min]}}')
    readings = m.get('readings') if isinstance(m.get('readings'), dict) else {}
    options = {f"{axis}:{o.get('name')}": o for axis, spec in readings.items() if isinstance(spec, dict)
               for o in spec.get('options') or [] if isinstance(o, dict)}
    tagged = {}
    for i, spec in enumerate(rows):
        tag = spec.get('reading') if isinstance(spec, dict) else None
        if tag is None:
            continue
        if tag not in options:
            out.append(f'{at}.rows[{i}]: reading {tag!r} is no <axis>:<option> this measure declares')
            continue
        # a reading carries the rows of its primary (one row spec for each quantity and table it reads); the same quantity
        # of the same rows twice is a copy
        same = (tag, spec.get('table'), repr(sorted((spec.get('where') or {}).items(), key=str)), spec.get('value', spec.get('count')))
        if same in tagged:
            out.append(f'{at}.rows[{i}]: reading {tag!r} already has a row for {same[3]} of {same[1]} (rows[{tagged[same]}])')
        tagged.setdefault(same, i)
    for tag, option in options.items():
        # the default option's row is the primary row, which carries no tag
        if tag not in {k[0] for k in tagged} and option.get('default') is not True \
                and (option.get('computed') == 'beside' or option.get('sets') == {}):
            out.append(f'{at}: reading {tag!r} is computed beside the primary but has no row spec (a `reading: {tag}` row)')
    return out


# ---- targets a parameter takes, targets a measure answers (stage 2.3b, DESIGN-2.3B §2.1-2.2) ----

# the six types of a part's target and, for each, the forms a parameter may take it in
TARGET_TAKES = {'region': ('regions', 'region', 'point', 'span'), 'domain': ('regions', 'region', 'span'),
                'element': ('regions', 'region', 'point', 'span'), 'contrast': ('conditions',),
                'series': ('conditions',), 'features': ('sets',)}
# what the concept's type must be for each form
FORM_TYPES = {'regions': lambda t: t.startswith('list['), 'region': lambda t: t == 'string', 'point': lambda t: t == 'string',
              'span': lambda t: t == 'string', 'conditions': lambda t: t == 'list[condition]',
              'sets': lambda t: t.startswith('list[')}
# a measure answers these by the rows of its positional tables (columns chrom, start, end), with no declaration
SCOPED_TYPES = ('region', 'element', 'domain')
# the cost class of a measure that answers a target type: the planner adds it for a part only when cheap or moderate
ANSWER_COSTS = ('cheap', 'moderate', 'expensive')


def takes_of(concept):
    """{target type: (form, options)} of a concept's `takes:` (form `span: {flank: ...}` carries its options), {} when none."""
    out = {}
    for kind, form in ((concept or {}).get('takes') or {}).items():
        if isinstance(form, dict) and len(form) == 1:
            name, options = next(iter(form.items()))
            out[kind] = (name, options if isinstance(options, dict) else {})
        else:
            out[kind] = (form, {})
    return out


def takes_problems(concepts):
    """Problems of the `takes:` of vocabulary concepts: a known target type and form, the form fitting the type of the
    target and of the parameter, and `span` flanks a number or a name."""
    out, seen = [], set()
    for name, c in sorted(concepts.items()):
        if not isinstance(c, dict) or c.get('name') != name or 'takes' not in c or name in seen:
            continue
        seen.add(name)
        where = f'vocabulary/concepts/{name}: takes'
        taking = c['takes']
        if not isinstance(taking, dict) or not taking:
            out.append(f'{where}: a map of target type to form')
            continue
        for kind, form in taking.items():
            at = f'{where}.{kind}'
            options = {}
            if isinstance(form, dict) and len(form) == 1:
                form, options = next(iter(form.items()))
            if kind not in TARGET_TAKES:
                out.append(f"{at}: the target types are {', '.join(TARGET_TAKES)}")
            elif form not in FORM_TYPES:
                out.append(f"{at}: the forms are {', '.join(FORM_TYPES)} (got {form!r})")
            elif form not in TARGET_TAKES[kind]:
                out.append(f"{at}: a {kind} target is taken as {', '.join(TARGET_TAKES[kind])}, not {form}")
            elif not FORM_TYPES[form](str(c.get('type'))):
                out.append(f"{at}: form {form} does not fit a parameter of type {c.get('type')}")
            flank = options.get('flank')
            if options.get('needs', 'control') != 'control':
                out.append(f"{at}: needs is control (the target is taken only when the dataset names a reference condition)")
            if set(options) - {'flank', 'needs'} or ('flank' in options and (form != 'span' or not (
                    isinstance(flank, (int, str)) and not isinstance(flank, bool)))):
                out.append(f'{at}: only span takes options {{flank: bp or a parameter name}}; any form may add {{needs: control}}')
    return out


def answers_problems(where, m, entries, concepts):
    """Problems of a measure's `answers: [<target type>]`: known types, each one taken by a parameter of the measure (the
    concept's `takes`) or scoped (a delivered table with chrom, start and end), so the planner has a way to give the target
    to the measure; and no parameter of a readings axis takes a target (DESIGN-READINGS §3 owns those parameters)."""
    out = []
    answers = m.get('answers')
    if m.get('cost') is not None and m['cost'] not in ANSWER_COSTS:
        out.append(f"{where}: cost is one of {', '.join(ANSWER_COSTS)} (got {m['cost']!r})")
    if answers is not None:
        if not isinstance(answers, list) or not answers or not all(a in TARGET_TAKES for a in answers):
            return [*out, f"{where}: answers is a list of target types ({', '.join(TARGET_TAKES)})"]
        if m.get('cost') is None:
            out.append(f"{where}: a measure that answers a target type declares its cost ({', '.join(ANSWER_COSTS)}): the planner "
                       "adds it for a part's target only when it is cheap or moderate")
        taken = {kind for key in (entries or {}) for n in template_names(key, concepts) for kind in takes_of(concepts.get(n))}
        positional = any({'chrom', 'start', 'end'} <= set(d.get('columns') or []) for d in m.get('delivers') or [])
        for kind in answers:
            if kind not in taken and not (positional and kind in SCOPED_TYPES):
                out.append(f'{where}: answers {kind}, but no parameter of the measure takes a {kind} target and no delivered '
                           'table is positional (chrom, start, end)')
    axes = m.get('readings') if isinstance(m.get('readings'), dict) else {}
    for axis, spec in axes.items():
        for option in (spec or {}).get('options') or []:
            for parameter in (option or {}).get('sets') or {}:
                if any(takes_of(concepts.get(n)) for n in [parameter, *template_names(parameter, concepts)]):
                    out.append(f"{where}: readings.{axis} sets {parameter}, which takes a target: a parameter of a readings axis "
                               "never takes one")
    return out


def readings_problems(where, m, entries, concepts, papers):
    """Problems of the measure's `readings:` axes (the module doc, DESIGN-READINGS §2.1): the shape, one default per axis, `sets`
    against the declared parameters and the concepts' choices, `rows` against the delivered tables, `beside` only where the
    option is computed with the primary, and one axis per parameter."""
    readings = m.get('readings')
    if readings is None:
        return []
    at = f'{where}: readings'
    if not isinstance(readings, dict) or not readings:
        return [f'{at}: a map of axis name to axis']
    tables = _delivered_tables(m)
    out, owner = [], {}
    # a vocabulary switch (a concept with switch: true) gates output and is not in `parameters`: the measure lists it under
    # `switches:` or only its fragment reads it (saddle_groupings), and a reading can be defined by its value
    known = set(entries or {}) | set(m.get('switches') or []) | {k for k, c in concepts.items() if (c or {}).get('switch')}
    for axis, spec in readings.items():
        a = f'{at}.{axis}'
        if not isinstance(spec, dict):
            out.append(f'{a}: an axis is a map (kind, says, options)')
            continue
        if extra := sorted(set(spec) - AXIS_FIELDS):
            out.append(f'{a}: unknown fields {extra}')
        if spec.get('kind') not in READING_KINDS:
            out.append(f"{a}: kind is one of {', '.join(READING_KINDS)} (got {spec.get('kind')!r})")
        if not isinstance(spec.get('says'), str) or not spec['says'].strip():
            out.append(f'{a}: says names the choice in words')
        for key in ('question_names', 'compare_direction'):
            if key in spec and not isinstance(spec[key], bool):
                out.append(f'{a}: {key} is true or false')
        options = spec.get('options')
        if not isinstance(options, list) or len(options) < 2 or not all(isinstance(o, dict) for o in options):
            out.append(f'{a}: options lists two or more readings')
            continue
        names = [o.get('name') for o in options]
        if not all(isinstance(n, str) and n for n in names) or len(set(names)) != len(names):
            out.append(f'{a}: each option has its own name')
        defaults = [o.get('name') for o in options if o.get('default') is True]
        if len(defaults) != 1:
            out.append(f'{a}: exactly one option is the default (got {len(defaults)})')
        for o in options:
            b = f"{a}.options.{o.get('name')}"
            if extra := sorted(set(o) - OPTION_FIELDS):
                out.append(f'{b}: unknown fields {extra}')
            if not isinstance(o.get('says'), str) or not o['says'].strip():
                out.append(f'{b}: says names the reading in words')
            if o.get('cost') not in READING_COSTS:
                out.append(f"{b}: cost is one of {', '.join(READING_COSTS)} (got {o.get('cost')!r})")
            if 'default' in o and not isinstance(o['default'], bool):
                out.append(f'{b}: default is true or false')
            computed = o.get('computed', 'listed')
            if computed not in READING_COMPUTED:
                out.append(f"{b}: computed is one of {', '.join(READING_COMPUTED)} (got {o.get('computed')!r})")
            out += _source_problems(f'{b}: source', o.get('source'), None, papers) if o.get('source') else [
                f'{b}: source is required: {{paper: <key>, where}}, {{tool, version, where}} or {{library: <reason>}}']
            sets = o.get('sets')
            if not isinstance(sets, dict):
                out.append(f'{b}: sets is a map of parameter to value ({{}} for a reading the primary step writes)')
                sets = {}
            for parameter, value in sets.items():
                concept = concepts.get(parameter)
                if parameter not in known or '.' in parameter:
                    out.append(f'{b}: sets.{parameter} is no parameter or switch of this measure')
                    continue
                if not _choice_ok(concept, value):
                    out.append(f'{b}: sets.{parameter} {value!r} is not one of its choices')
                if owner.setdefault(parameter, axis) != axis:
                    out.append(f'{b}: sets.{parameter}, which axis {owner[parameter]} already sets (one axis per parameter)')
                if computed == 'beside' and o.get('cost') != 'expensive' and not _takes_list(concept):
                    out.append(f'{b}: computed beside needs a list parameter (or sets: {{}}); {parameter} takes one value')
            if computed == 'beside' and o.get('cost') == 'expensive':
                out.append(f'{b}: an expensive reading is listed, not computed beside')
    return out


def _already_computed_problems(at, spec, tables):
    if not isinstance(spec, dict) or set(spec) not in ({'table', 'rows', 'differs'}, {'table', 'rows', 'by', 'differs'}):
        return [f'{at}: expected table, rows, differs and optional by']
    table, rows, differs = spec['table'], spec['rows'], spec['differs']
    by = spec.get('by', [])
    out = []
    if not isinstance(rows, str) or not rows.strip():
        out.append(f'{at}: rows names the unit of one row')
    if not isinstance(by, list) or not all(isinstance(c, str) for c in by):
        out.append(f'{at}: by lists grouping columns')
        by = []
    if isinstance(differs, dict) and set(differs) == {'column', 'not'} and isinstance(differs['column'], str) \
            and isinstance(differs['not'], (str, int, float, bool)):
        columns = [differs['column']]
    elif isinstance(differs, dict) and set(differs) == {'columns'} and isinstance(differs['columns'], list) \
            and len(differs['columns']) == 2 and all(isinstance(c, str) for c in differs['columns']):
        columns = differs['columns']
    else:
        out.append(f'{at}: differs takes {{column: C, not: V}} or {{columns: [A, B]}}')
        columns = []
    if not isinstance(table, str) or table not in tables:
        out.append(f'{at}: table {table!r} is not declared in this measure\'s delivers')
    elif missing := sorted(set(by + columns) - tables[table]):
        out.append(f'{at}: columns {missing} are not declared for {table}')
    return out


def _entry_problems(where, entries, papers, concepts, operators, delivers):
    tables = {}
    for item in delivers:
        if item.get('table'):
            tables.setdefault(item['table'], set()).update(item.get('columns') or [])
    out = []
    for key, e in entries.items():
        at = f'{where}: parameters.{key}'
        if not isinstance(e, dict):
            out.append(f'{at}: an entry is a map (level, default or default_from, source)')
            continue
        if e.get('level') not in LEVELS:
            out.append(f"{at}: level is one of {', '.join(LEVELS)} (got {e.get('level')!r})")
        if 'default' in e and 'default_from' in e:
            out.append(f'{at}: give default or default_from, not both')
        out += _source_problems(at, e.get('source'), e.get('level'), papers)
        if '.' in key:
            op, _, param = key.partition('.')
            if operators is not None and (op not in operators or param not in (operators[op].get('params') or {})):
                out.append(f'{at}: {op}.{param} is no registered operator parameter')
        elif key not in concepts and key not in ('same_depth',):
            out.append(f'{at}: {key} is no vocabulary concept')
        if 'multiple_of' in e:
            base = e['multiple_of']
            if not isinstance(base, str) or base not in entries or '.' in base or base == key:
                out.append(f'{at}: multiple_of names another parameter of the same measure, declared in this map '
                           f'(normally bin_size; got {base!r})')
        if 'logbin_range' in e:
            band = e['logbin_range']
            if not isinstance(band, str) or band not in entries or '.' in band or band == key:
                out.append(f'{at}: logbin_range names another parameter of the same measure (got {band!r})')
        extra = set(e) - {'level', 'default', 'default_from', 'source', 'alternatives', 'multiple_of', 'applies_with',
                          'logbin_range'}
        if extra:
            out.append(f'{at}: unknown fields {sorted(extra)}')
        for i, alternative in enumerate(e.get('alternatives') or []):
            if isinstance(alternative, dict) and 'already_computed' in alternative:
                out += _already_computed_problems(f'{at}.alternatives[{i}].already_computed',
                                                  alternative['already_computed'], tables)
    return out


def variant_problems(root, measures, legacy):
    out = []
    concepts = _concepts(root)
    for name, v in variants(root).items():
        where = f'variants/{name}'
        if v.get('kind') != 'variant':
            out.append(f'{where}: kind: variant')
        if name in measures:
            out.append(f'{where}: a variant may not take a measure name')
        blocks = v.get('extends')
        if not isinstance(blocks, list) or not blocks:
            out.append(f'{where}: extends lists blocks {{measures: [...] or group: <family fragment>, overrides: {{...}}}}')
            continue
        for i, block in enumerate(blocks):
            at = f'{where}: extends[{i}]'
            targets = block_measures(root, block, measures)
            if not targets:
                out.append(f'{at}: names no registered measure (measures: [...] or group: <family fragment>)')
            listed = block.get('measures') or []
            if listed and not block.get('group'):
                groups = sorted({g for g in (group_of(root, measures[m]) for m in targets) if g})
                if len(groups) == 1:
                    fix = f'add `group: {groups[0]}`'
                elif groups:
                    fix = 'split the block into one block per group (' + '; '.join(
                        f'{g}: ' + ', '.join(m for m in targets if group_of(root, measures[m]) == g) for g in groups) + ')'
                else:
                    fix = 'add `group: <the fragment group of the listed measures>`'
                out.append(f"{at}: measures: without group: applies nothing, because a variant block's values go to the "
                           f'template parameters of a fragment group; {fix}')
                continue
            outside = [m for m in listed if m not in targets]
            if outside:
                out.append(f"{at}: measures {', '.join(outside)} are not members of group: {block.get('group')} (measures: "
                           'only limits when the block is used; list members of the group, or remove them)')
            for key, spec in (block.get('overrides') or {}).items():
                if not isinstance(spec, dict) or ('default' not in spec and 'default_from' not in spec):
                    out.append(f'{at}: overrides.{key} gives default or default_from, with its source')
                    continue
                out += _source_problems(f'{at}: overrides.{key}', spec.get('source'), SLOT, None)
                hits = 0
                for m in targets:
                    level = level_of(measures[m], key, root, concepts)
                    if level is None:
                        continue
                    hits += 1
                    if level == 'locked':
                        out.append(locked_variant_text(name, m, key, measures[m]))
                hits += sum(1 for m in targets if declared(measures[m]) is None)
                if not hits:
                    out.append(f'{at}: overrides.{key} applies to none of its measures (misspelt?)')
    return out


def group_members(root, group, measures):
    """The measures of one fragment group: those whose fragment the group fragment includes."""
    doc = _yaml(Path(root) / 'fragments' / group / 'fragment.yaml')
    held = {s['include'] for s in doc.get('steps') or [] if 'include' in s}
    return [n for n, m in measures.items() if m.get('fragment') in held and m.get('kind') in (None, 'measure')]


def group_of(root, m):
    """The fragment group (the vocabulary scales' family fragment that includes the measure's fragment), or None."""
    return _scale(root, m).get('family')


def block_measures(root, block, measures):
    """The measures one variant block can reach: every member of its fragment group `group:` (a block's values go to the
    group's shared template parameters, DESIGN section 14.1). `measures:` only limits when the block is used (see
    `block_reach`). A block with `measures:` and no `group:` is refused at load; here it returns the listed measures so
    that the refusal can name their group."""
    group = block.get('group')
    if group:
        return group_members(root, group, measures)
    return [m for m in block.get('measures') or [] if m in measures]


def block_reach(root, block, measures, named):
    """The measures of `named` (the call's measures) a block's value reaches: the members of its group, provided at
    least one listed measure is named when the block lists any (`only_with`, as the composer reads it)."""
    listed = block.get('measures') or []
    if listed and not set(listed) & set(named):
        return []
    return [m for m in block_measures(root, block, measures) if m in named]


def level_of(m, key, root=None, concepts=None):
    """A measure's level for a parameter: its declared entry, else for a legacy measure locked for a fixed_params key
    and None (as today: settable) otherwise; None for a strict measure that does not declare it. With root and
    concepts, `key` may be a template name (a variant names `windows` for the entry `window`, and the group's scale
    name for `bin_size`)."""
    entries = declared(m)
    if entries is not None:
        if key not in entries and root is not None:
            key = next((k for k in entries if '.' not in k and key in template_names(k, concepts)), key)
            if key not in entries and 'bin_size' in entries and key == scale_of(root, m):
                key = 'bin_size'
        return (entries.get(key) or {}).get('level')
    return 'locked' if key in (m.get('fixed_params') or {}) else None


def template_problems(root, measures, concepts):
    """A template's parameter_overrides may touch only runtime slots (or parameters no measure declares)."""
    out = []
    for path in sorted((Path(root) / 'queries').glob('*/query.yaml')):
        q = _yaml(path)
        named = [e['measure'] for e in q.get('measures') or [] if isinstance(e, dict) and e.get('measure') in measures]
        for p in q.get('parameter_overrides') or {}:
            for m in named:
                entries = declared(measures[m]) or {}
                for key, e in entries.items():
                    if p in template_names(key, concepts) and e.get('level') != SLOT:
                        message = (refusal(p, CONVENTION, m, e, root, measures) if e['level'] == CONVENTION else
                                   'A template sets only runtime slots. Name a variant (profile) if this is a lab convention, or '
                                   'register a new measure if it changes what is measured.')
                        out.append(f"queries/{path.parent.name}: parameter_overrides.{p} changes {m}'s {e['level']} "
                                   f"parameter {key}. {message}")
    return out


def operator_params(operator):
    """{'params': ...} an `<operator>.<param>` entry may name: the operator's, with every method's own parameters
    (a measure that locks a method locks that method's parameters too, e.g. insulation.normalization)."""
    params = {}
    for o in (operator.methods or {}).values() or [operator]:
        params.update(o.spec.get('params') or {})
    return {'params': params}


def check(library):
    """Raise MeasureSchemaError listing every load-time problem of a loaded library."""
    ops = {n: operator_params(o) for n, o in library.operators.items()}
    problems = measure_problems(library.root, library.manifest, ops)
    if problems:
        raise MeasureSchemaError('the library breaks the measure parameter schema (D95):\n- ' + '\n- '.join(problems))


def default_mismatches(library, compose):
    """[(measure, parameter, declared, generated)] where a strict measure's declared default differs from the default
    the composer gives it today (the fragment's): while a fragment group is still legacy a strict member takes the
    group's default (DESIGN §13.3). compose: the asset set's composer (composing.composer(library))."""
    out = []
    concepts = _concepts(library.root)
    for name, m in registry(library.root).items():
        entries = declared(m)
        if entries is None:
            continue
        result = compose({'name': f'check-{name}', 'question': name, 'measures': [name]})
        params = (result.get('query') or {}).get('parameters') or {}
        for key, e in entries.items():
            for t in template_names(key, concepts):
                if t not in params:
                    continue
                spec = params[t]
                want = e.get('default', e.get('default_from'))
                have = spec.get('default', spec.get('default_from'))
                if t != key and 'default' in e and isinstance(e['default'], list):
                    want = e['default']
                if want is not None and have is not None and want != have:
                    out.append((name, t, want, have))
    return out


def _scale(root, m):
    """The vocabulary scale ({name, family, ...}) of the fragment group a measure belongs to, else {}. The group is the one
    the composer puts the measure in (render.families_of): the group fragment that includes the measure's fragment, the
    family a measure runs `beside`, or the family whose inputs a reference object `feeds`."""
    from .library.sets import entities
    scales = entities(root, 'vocabulary/scales').values()
    families = {s.get('family'): _yaml(Path(root) / 'fragments' / s['family'] / 'fragment.yaml') for s in scales if s.get('family')}
    found = [f for f, doc in families.items() if m.get('fragment') in {x.get('include') for x in doc.get('steps') or []}]
    # a derived measure runs inside the family it names (derived.runs_in) and reads that family's bin size
    if not found and (m.get('derived') or {}).get('runs_in') in families:
        found = [m['derived']['runs_in']]
    if not found and m.get('beside'):
        found = sorted({b.get('family') for b in m['beside']} & set(families))
    if not found and m.get('feeds'):
        found = [f for f, doc in families.items() if set(m['feeds']) <= set(doc.get('inputs') or {})]
    return next((s for s in scales if s.get('family') == found[0]), {}) if len(found) == 1 else {}


def scale_of(root, m):
    """The bin-size parameter name of a measure's fragment group (vocabulary scales: the group fragment that includes
    the measure's fragment): bin_size is called so in a template of several groups."""
    return _scale(root, m).get('name')


# ---- plan time ----

def parameter_names(root, measure, key, concepts):
    """The names a declared parameter can take in a template, highest priority last."""
    names = template_names(key, concepts)
    if key == 'bin_size' and (scale := scale_of(root, measure)):
        names.append(scale)
    if group := group_of(root, measure):
        names += [f"{group.removesuffix('-family')}_{name}" for name in names]
    return names


def parameter_levels(library, query):
    """The most restrictive measure declaration for each template parameter."""
    measures = registry(library.root)
    concepts = _concepts(library.root)
    declarations = query.get('parameters') or {}
    out = {}
    for name in _named(query):
        m = measures.get(name) or {}
        for key, entry in (declared(m) or {}).items():
            if '.' in key:
                continue
            candidates = parameter_names(library.root, m, key, concepts)
            if declarations:
                # A scoped parameter belongs to its own family, even if another family uses the unscoped name.
                candidates = [next((n for n in reversed(candidates) if n in declarations), None)]
            for param in candidates:
                if param is not None and (param not in out or RANK[entry['level']] < RANK[out[param][0]]):
                    out[param] = (entry['level'], name, entry)
    return out


def reading_axes(library, query, asked=None):
    """One row per asked measure (`asked`: the names the call gave; the measures a plan only computes on the way are not
    asked) and axis of its `readings:` for the `readings` rule (planner/rules.py): {measure, axis, spec,
    params: {declared key: the template parameter it is}, lists: {template parameter: whether it takes a list}}. The names are
    found as `parameter_levels` finds a measure's parameter (a scoped one belongs to its own family); an axis one of whose
    parameters the template does not have is left out."""
    measures, concepts = registry(library.root), _concepts(library.root)
    declarations = (query.get('parameters') or {})
    out = []
    for name in _named(query):
        if asked is not None and name not in asked:
            continue
        m = measures.get(name) or {}
        for axis, spec in (m.get('readings') or {}).items():
            params = {}
            for key in dict.fromkeys(k for o in spec.get('options') or [] for k in o.get('sets') or {}):
                names = parameter_names(library.root, m, key, concepts)
                found = next((n for n in reversed(names) if n in declarations), None) if declarations else names[-1]
                if found is not None:
                    params[key] = found
            if len(params) == len({k for o in spec.get('options') or [] for k in o.get('sets') or {}}):
                out.append({'measure': name, 'axis': axis, 'spec': spec, 'params': params,
                            'lists': {p: _takes_list(concepts.get(k)) for k, p in params.items()}})
    return out


def owned_operator_params(library, query):
    """{(operator, param): (level, measure, entry)} of the named measures' non-slot operator parameters."""
    measures = registry(library.root)
    out = {}
    for name in _named(query):
        m = measures.get(name) or {}
        entries = declared(m)
        items = ({k: v for k, v in entries.items() if '.' in k and v.get('level') != SLOT} if entries is not None else
                 {k: {'level': 'locked', 'default': v} for k, v in (m.get('fixed_params') or {}).items()})
        for key, entry in items.items():
            address = tuple(key.split('.', 1))
            if address not in out or RANK[entry['level']] < RANK[out[address][0]]:
                out[address] = (entry['level'], name, entry)
    return out


def call_value(value):
    """Split a conventional parameter's optional reason from its value."""
    if isinstance(value, dict) and value.keys() == {'value', 'reason'} and isinstance(value['reason'], str):
        return value['value'], value['reason']
    return value, None


def convention_details(entry, value, default, reason=None):
    """Receipt fields for a conventional call change."""
    alternative = next((alt for alt in entry.get('alternatives') or [] if same_value(value, alt['value'])), None)
    # A caller may switch a variant's convention back to the measure's literal default.
    source = (entry['source'] if 'default' in entry and same_value(value, entry['default'])
              else alternative['source'] if alternative else None)
    return {'default': default, 'standard': source is not None,
            **({'source': source} if source is not None else {}),
            **({'reason': reason} if reason is not None else {})}


def _source_text(entry):
    items = entry.get('source') if isinstance(entry.get('source'), list) else [entry.get('source') or {}]
    parts = []
    for s in items:
        if 'paper' in s:
            parts.append(s['paper'] + (f", {s['where']}" if s.get('where') else ''))
        elif 'tool' in s:
            parts.append(f"{s['tool']} {s.get('version', '')}".strip() + (f", {s['where']}" if s.get('where') else ''))
        elif 'library' in s:
            parts.append('library choice: ' + s['library'])
    return '; '.join(parts) or 'not stated (legacy measure)'


def _value(entry):
    return entry.get('default', entry.get('default_from'))


def same_value(given, fixed):
    """Whether a call's value is the value the measure already uses: numbers as numbers (1.0 is 1; a bool is not a
    number), lists as lists (a tuple is a list), mappings by key, text exactly. A call that restates a fixed value is
    accepted and changes nothing."""
    if isinstance(given, bool) or isinstance(fixed, bool):
        return isinstance(given, bool) and isinstance(fixed, bool) and given == fixed
    if isinstance(given, (list, tuple)) and isinstance(fixed, (list, tuple)):
        return len(given) == len(fixed) and all(same_value(a, b) for a, b in zip(given, fixed))
    if isinstance(given, dict) and isinstance(fixed, dict):
        return given.keys() == fixed.keys() and all(same_value(given[k], fixed[k]) for k in given)
    if isinstance(given, (int, float)) and isinstance(fixed, (int, float)):
        return given == fixed
    return type(given) is type(fixed) and given == fixed


def refusal(name, level, measure, entry, root, measures=None):
    """The refusal of a call (or a dotted override) that sets a parameter above its level: the rule now and what to do
    instead (retired parameters: refuse, don't ignore)."""
    measures = measures or registry(root)
    value = json.dumps(_value(entry), ensure_ascii=False)
    if level == 'locked':
        others = [n for n, m in measures.items() if n != measure and m.get('family') and
                  m.get('family') == (measures.get(measure) or {}).get('family')]
        return (f"{name} is part of what {measure} measures (locked: {value}; source: {_source_text(entry)}). A call "
                f"cannot change it. To compute it another way, request a measure that defines it so: "
                f"{', '.join(others) if others else 'none is registered'}; a new value means registering a new measure "
                f"under its own name. Drop {name} from params to run {measure} as defined.")
    return (f"{name} of {measure} is a conventional parameter ({value}; source: {_source_text(entry)}). "
            f"A template sets only runtime slots. Move {name} from parameter_overrides to the call's params, "
            "or choose a registered variant.")

def locked_variant_text(variant, measure, key, m):
    entry = (declared(m) or {}).get(key) or {'default': (m.get('fixed_params') or {}).get(key)}
    return (f"variants/{variant}: {key} is locked in {measure} (source: {_source_text(entry)}): a variant may override "
            f"only profile_overridable and runtime_slot parameters. A different {key} is a different measure; register "
            "it under its own name, with its sources and a golden reference.")


def variant_name(root, name):
    """A variant's registered name from its name or one of its aliases (None if none matches)."""
    found = variants(root)
    return name if name in found else next((n for n, v in found.items() if name in (v.get('aliases') or [])), None)


def variants_of(root, measure, measures=None):
    """The registered variants a call can name as <measure>@<variant>: those with a block that reaches the measure
    when it is named (block_reach)."""
    measures = registry(root) if measures is None else measures
    return [n for n, v in variants(root).items()
            if any(block_reach(root, b, measures, [measure]) for b in v.get('extends') or [])]


def split_variants(root, names, preset=None):
    """(measure entries without @, the variant the call chose or None, errors): `<measure>@<variant>` in a measure list
    is the measure with that registered variant (the same as preset=<variant>). An unknown variant, a variant that does
    not reach that measure, an unknown measure before @, or two different variants in one call are refused here, never
    matched by wording to the base measure; the refusal lists the measure's registered variants, nearest name first."""
    import difflib
    measures, chosen, errors, out = registry(root), [], [], []
    if preset:
        chosen.append(('preset', variant_name(root, preset) or preset))
    for entry in names:
        text = entry if isinstance(entry, str) else entry.get('measure', '')
        if '@' not in str(text):
            out.append(entry)
            continue
        base, _, asked = str(text).partition('@')
        where = f'measures.{text}'
        if base not in measures:
            close = difflib.get_close_matches(base, list(measures), 3, 0.6)
            errors.append({'where': where, 'what': 'unknown measure', 'got': base,
                           'hint': f'{base} is not a registered measure' + (f'; did you mean {", ".join(close)}?' if close else '')
                                   + ' Write <measure>@<variant> with the registered measure name (catalog(kind="measures")).'})
            continue
        options = variants_of(root, base, measures)
        name = variant_name(root, asked)
        if name not in options:
            ranked = difflib.get_close_matches(asked, options, len(options), 0) if options else []
            ranked += [o for o in options if o not in ranked]
            errors.append({'where': where, 'what': 'unknown variant', 'got': asked,
                           'hint': (f'{asked} is not a registered variant of {base}; its registered variants (nearest '
                                    f'first): {", ".join(ranked)}. Name one as {base}@<variant>, or name {base} alone '
                                    'for its default.') if ranked else
                                   (f'{base} has no registered variants; name {base} alone for its default.')})
            continue
        chosen.append((where, name))
        out.append(base if isinstance(entry, str) else {**entry, 'measure': base})
    distinct = list(dict.fromkeys(v for _, v in chosen))
    if len(distinct) > 1:
        errors.append({'where': 'measures', 'what': 'two variants in one call', 'got': distinct,
                       'hint': f'one call takes one variant; it names {", ".join(distinct)} '
                               f'({", ".join(w for w, _ in chosen)}). Compose them in separate calls.'})
    return out, (distinct[0] if len(distinct) == 1 else None), errors


def check_call(library, query, supplied):
    """Refuse retired values and changes to locked measure parameters."""
    levels = parameter_levels(library, query)
    measures = registry(library.root)
    concepts = _concepts(library.root)
    from .depth_rule import SEEDS
    planned_depth = set(query.get('depth_rule') or {})
    if planned_depth:
        planned_depth.add('depth_seeds')
    errors = []
    for name, value in supplied.items():
        if name in planned_depth and value in ([], SEEDS):
            # The switch requests the recipe's fixed seeds, so they remain measure-owned.
            continue
        retired = (concepts.get(name) or {}).get('retired_values') or {}
        if isinstance(value, str) and value in retired:
            # a value the library no longer has: refused with the rule now, never mapped to another value
            errors.append({"where": "params." + name, "what": f"{name}={value} is retired", "got": value,
                           "hint": retired[value]})
            continue
        if name not in levels:
            continue
        level, measure, entry = levels[name]
        if level != 'locked' or ('default' in entry and same_value(value, entry['default'])):
            continue
        errors.append({"where": "params." + name, "what": f"{level.replace('_', ' ')} by the measure {measure}",
                       "got": value, "hint": refusal(name, level, measure, entry, library.root, measures)})
    return errors


def _resolved(root, m, key, concepts, values):
    """(template name, value) of a declared key among the call's resolved values: bin_size under the scale name of its
    fragment group when the template has one, a list concept under its list name (window -> windows)."""
    names = template_names(key, concepts)[::-1]
    if key == 'bin_size':
        scale = scale_of(root, m)
        names = ([scale] if scale else []) + names
    # in a template of several fragment groups a name carries its group's prefix (region-contact-counts_bin_size)
    names += [n for n in parameter_names(root, m, key, concepts)[::-1] if n not in names]
    name = next((n for n in names if n in values), None)
    return name, values.get(name)


def _numbers(value):
    items = value if isinstance(value, list) else [value]
    return items if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in items) else None


def _not_whole(value, size):
    """'<v> is not a whole number of bins at bin_size <b> (<n> bins)' and the nearest valid values (positive, so a value
    below one bin has only the larger)."""
    low = int(value // size) * size
    near = [v for v in (low, low + size) if v > 0]
    head = f'{value:g} is not a whole number of bins at bin_size {size:g} ({round(value / size, 2):g} bins)'
    return head, ' and '.join(f'{v:g}' for v in near), len(near) > 1


DEFAULT_SOURCES = ('measure', 'query')   # a value the call did not give: the measure's or the template's default


def snap_candidates(library, query, values, sources):
    """The lengths declared `multiple_of: <name>` of the named measures, in order, one row for each place a measure declares
    one: {param, base, value, bin_size, given} (the template's names and their resolved values; `given`: whether the call gave
    the length). What the `snap_to_bins` rule decides over."""
    root = library.root
    measures = registry(root)
    concepts = _concepts(root)
    named = [e['measure'] for e in query.get('measures') or [] if isinstance(e, dict)]
    named += [m for m in (query.get('measure_outputs') or {}) if m not in named]
    rows = []
    for measure in named:
        m = measures.get(measure) or {}
        for key, e in (declared(m) or {}).items():
            base = e.get('multiple_of')
            if not base or '.' in key:
                continue
            name, value = _resolved(root, m, key, concepts, values)
            base_name, size = _resolved(root, m, base, concepts, values)
            if name is None or base_name is None:
                continue
            rows.append({'param': name, 'base': base_name, 'value': value, 'bin_size': size,
                         'given': sources.get(name) not in DEFAULT_SOURCES})
    return rows


def snap_default_multiples(library, query, values, sources):
    """A length declared `multiple_of: <name>` whose value is a default (the measure's or the template's, not the
    call's) and not a whole number of the resolved <name>: the nearest whole multiple is used instead (a tie takes the
    lower; a list keeps each value once after rounding), so a bare call compiles on any grid; values and sources are
    changed in place. A value the call gives is not touched (multiple_errors refuses it with the nearest values).
    The decision is the `snap_to_bins` rule's (the asset set's rules/hic.py). Returns [{param, default, value, bin_size,
    base}] for the plan page."""
    from .planner import rules
    lengths = snap_candidates(library, query, values, sources)
    rows = rules.apply('snap_to_bins', {}, library=library, inputs={'lengths': lengths})['rows'] if lengths else []
    for row in rows:
        values[row['param']] = row['value']
        sources[row['param']] += ', nearest whole bins'
    return rows


def fit_to_bins(library, query, values, param, value):
    """One value the engine itself adds to a length declared `multiple_of: <name>` (a reading's companion window) put through the
    same `snap_to_bins` rule as the default it joins, so the bin constraint holds for the final list, companions included.
    Returns {value, bin_size} when the rule moves it, None when `param` has no such constraint or the value is already whole."""
    from .planner import rules
    lengths = [dict(c, value=value, given=False) for c in snap_candidates(library, query, values, {}) if c['param'] == param]
    rows = rules.apply('snap_to_bins', {}, library=library, inputs={'lengths': lengths})['rows'] if lengths else []
    return {'value': rows[0]['value'], 'bin_size': rows[0]['bin_size']} if rows else None


def _nearest_whole(value, size):
    """The nearest positive whole multiple of size; on a tie the lower one (at least one bin). Only for the plan-page line of
    a value the `snap_to_bins` rule changed (the rule holds the decision)."""
    low = int(value // size) * size
    high = low + size
    pick = low if value - low <= high - value else high
    return pick if pick > 0 else size


def snapped_lines(rows):
    """The plan-page lines for how.bin_snapped: a default length rounded to whole bins, each changed value with its
    number of bins and whether it was a tie (rounded down) or the nearest."""
    def show(v):
        return ', '.join(f'{x:g}' for x in v) if isinstance(v, list) else f'{v:g}'
    lines = []
    for r in rows or []:
        size = r['bin_size']
        why = []
        for v in (r['default'] if isinstance(r['default'], list) else [r['default']]):
            if v > 0 and not v % size:
                continue
            bins = v / size
            tie = bins > 1 and abs(bins - int(bins) - 0.5) < 1e-9
            why.append(f"{v:g} is {bins:g} bins, " + (f"a tie, rounds down to {_nearest_whole(v, size):g}" if tie
                       else f"nearest whole is {_nearest_whole(v, size):g}"))
        lines.append(f"Default {r['param']} {show(r['default'])} → {show(r['value'])} (whole bins at {r['base']} "
                     f"{size:g}: {'; '.join(why)}; give {r['param']} to choose another value)")
    return lines


def multiple_errors(library, query, values):
    """Plan errors for a length parameter whose entry says `multiple_of: <name>` when a resolved value is not a positive
    whole number of the resolved <name> (a list: every element). A value the call gave is refused, not rounded: rounding
    would compute another quantity than the one asked for (a default was already rounded, snap_default_multiples). A parameter shared by several delivered measures is checked once."""
    root = library.root
    measures = registry(root)
    concepts = _concepts(root)
    named = [e['measure'] for e in query.get('measures') or [] if isinstance(e, dict)]
    named += [m for m in (query.get('measure_outputs') or {}) if m not in named]
    errors, seen = [], set()
    for measure in named:
        m = measures.get(measure) or {}
        for key, e in (declared(m) or {}).items():
            base = e.get('multiple_of')
            if not base or '.' in key:
                continue
            name, value = _resolved(root, m, key, concepts, values)
            base_name, size = _resolved(root, m, base, concepts, values)
            if name is None or base_name is None or (name, base_name) in seen:
                continue
            seen.add((name, base_name))
            items, sizes = _numbers(value), _numbers(size)
            if items is None or sizes is None or len(sizes) != 1 or sizes[0] <= 0:
                continue
            size = sizes[0]
            bad = [v for v in items if v <= 0 or v % size]
            if not bad:
                continue
            parts = [_not_whole(v, size) for v in bad]
            if len(parts) == 1:
                head, near, two = parts[0]
                hint = (f"{head}. The computation needs whole bins. The nearest valid {'values are' if two else 'value is'} "
                        f"{near}. Give {'one of them' if two else 'it'}, or choose another resolution.")
            else:
                hint = (' '.join(f"{head}; the nearest valid {'values are' if two else 'value is'} {near}."
                                 for head, near, two in parts)
                        + ' The computation needs whole bins. Give valid values, or choose another resolution.')
            errors.append({'where': 'params.' + name, 'what': f'not a whole number of bins of {base_name}',
                           'got': value, 'hint': hint})
    return errors


def _default_owners(library, query):
    """{template parameter: [(measure, declared default)]} of the measures the template computes, for the runtime slots
    whose declared defaults differ between the members of the measure's fragment group (D109: segment_calling)."""
    measures = registry(library.root)
    concepts = _concepts(library.root)
    groups, out = {}, {}
    for e in query.get('measures') or []:
        m = e.get('measure') if isinstance(e, dict) else None
        if m not in measures:
            continue
        group = group_of(library.root, measures[m])
        if group not in groups:
            values = {}
            for n in group_members(library.root, group, measures) if group else []:
                for key, entry in (declared(measures[n]) or {}).items():
                    if '.' not in key and entry.get('level') == SLOT and 'default' in entry:
                        values.setdefault(key, set()).add(json.dumps(entry['default'], sort_keys=True))
            groups[group] = {k for k, v in values.items() if len(v) > 1}
        for key, entry in (declared(measures[m]) or {}).items():
            if key in groups[group] and 'default' in entry:
                for t in template_names(key, concepts):
                    out.setdefault(t, []).append((m, entry['default']))
    return out


def _fragments_below(root, fragment, seen=None):
    """`fragment` and every fragment it includes, however deep."""
    seen = set() if seen is None else seen
    if fragment in seen:
        return seen
    seen.add(fragment)
    path = Path(root) / 'fragments' / fragment / 'fragment.yaml'
    for step in (_yaml(path).get('steps') or []) if path.is_file() else []:
        if 'include' in step:
            _fragments_below(root, step['include'], seen)
    return seen


def override_multiple_errors(library, query, values, applied):
    """Plan errors for dotted overrides (`<alias>.<param>`) of a length that must be whole bins. applied: [(key, param,
    value, owner)] of the overrides the expansion took: owner is the fragment the include or the step belongs to. An
    override counts for a measure of the call when its parameter is that entry's template name and the owner is the
    measure's fragment (or one it includes). The bin size is the call's resolved one."""
    root = library.root
    measures = registry(root)
    concepts = _concepts(root)
    named = [e['measure'] for e in query.get('measures') or [] if isinstance(e, dict)]
    named += [m for m in (query.get('measure_outputs') or {}) if m not in named]
    errors = []
    for key, param, value, owner in applied:
        for measure in named:
            m = measures.get(measure) or {}
            frags = {f for f in (m.get('fragment'), *[o.get('fragment') for o in m.get('secondary_outputs') or []]) if f}
            if not any(owner in _fragments_below(root, f) for f in frags):
                continue
            for entry_key, e in (declared(m) or {}).items():
                base = e.get('multiple_of')
                if not base or '.' in entry_key or param not in template_names(entry_key, concepts):
                    continue
                _, size = _resolved(root, m, base, concepts, values)
                items, sizes = _numbers(value), _numbers(size)
                if items is None or sizes is None or len(sizes) != 1 or sizes[0] <= 0:
                    continue
                size = sizes[0]
                bad = [v for v in items if v <= 0 or v % size]
                if not bad:
                    continue
                parts = [_not_whole(v, size) for v in bad]
                hint = ' '.join(f"{head}; the nearest valid {'values are' if two else 'value is'} {near}."
                                for head, near, two in parts)
                hint += f' {measure} needs whole bins. Give valid values, or choose another resolution.'
                error = {'where': 'params.' + key, 'what': f'not a whole number of bins of {base}',
                         'got': value, 'hint': hint}
                if error not in errors:
                    errors.append(error)
    return errors


def annotate_params(library, query, rows, declarations, rule_value=None, *,
                    profile=None, reasons=None, dotted_changes=None, reading_options=None):
    """Add `level` to the receipt's how.params rows, `rule` where the value came from a derived rule (default_from),
    `rule_value` where a call pinned a derived slot (what the rule gives), and `from: measure` for a default a strict
    measure owns. `alternatives` lists, on every row of a parameter, the options its measure declares ({value, origin,
    why, source}; a changed convention lists the default it replaced first); `equals_default` names where the default came
    from when the call restated it (the origin stays `caller`). rule_value: name -> the rule's value (the compiler's default
    resolution. reading_options: {template parameter: [{value, source, reading}]} from the `readings` rule: a row of a
    parameter an axis sets lists the axis's other readings as alternatives (an alternative the measure also declares
    gets the `reading` tag; the others join with `why: 'declared alternative'`)."""
    levels = parameter_levels(library, query)
    owners = _default_owners(library, query)
    profile_values = (profile or {}).get('values') or {}
    profile_specs = {}
    if profile_values:
        root = library.root
        measures = registry(root)
        doc = variants(root).get(variant_name(root, profile['name']), {})
        named = _named(query)
        profile_specs = {name: _variant_overrides(root, name, doc, measures, named) for name in named}
    for row in rows:
        name = row['name']
        spec = declarations.get(name) or {}
        level, measure, entry = levels.get(name, (SLOT, None, {}))
        row['level'] = level
        if name in (dotted_changes or {}):
            parameter, details = dotted_changes[name]
            row.update(level=CONVENTION, operator_parameter=parameter, **details)
        if level == CONVENTION and row.get('from') == 'caller' and not row.get('unused'):
            if name in profile_values:
                default = profile_values[name]
            elif 'default' in entry:
                default = entry['default']
            else:
                default = row.get('value') if rule_value is None else rule_value(name)
            if same_value(row['value'], default):
                row['equals_default'] = f"preset:{profile['name']}" if name in profile_values else f'measure:{measure}'
            else:
                row.update(convention_details(entry, row['value'], default, (reasons or {}).get(name)))
                # the value the call changed, and the alternatives the measure declares, as plan-record alternatives
                row.setdefault('alternatives', []).append(
                    {'value': default, 'origin': f"preset:{profile['name']}" if name in profile_values else f'measure:{measure}',
                     'why': 'the convention the call changed'})
                row['alternatives'] += [
                    {'value': alt['value'], 'origin': f'measure:{measure}', 'why': 'declared alternative of the convention',
                     **({'source': alt['source']} if 'source' in alt else {})}
                    for alt in entry.get('alternatives') or [] if not same_value(alt['value'], row['value'])]
                if name in profile_values:
                    source = next((override['source'] for key, override in reversed(profile_specs.get(measure, {}).items())
                                   if name in parameter_names(root, measures[measure], key, _concepts(root))), None)
                    if source is not None:
                        row['default_source'] = source
        if level == SLOT and row.get('from') == 'caller' and not row.get('unused') and 'default' in entry \
                and same_value(row.get('value'), entry['default']):
            row['equals_default'] = f'measure:{measure}'
        held = row.get('alternatives')
        if measure and entry.get('alternatives') and not row.get('unused') and (
                held is None or all(a.get('why') == 'declared choice' for a in held)):
            # the options the measure declares for this parameter, on every row of it (a changed convention lists them above;
            # the other values a declared choice was made over, already on the row, come first and are not listed twice)
            row['alternatives'] = [*(held or []), *(
                {'value': alt['value'], 'origin': f'measure:{measure}', 'why': 'declared alternative',
                 **({'source': alt['source']} if 'source' in alt else {})}
                for alt in entry['alternatives'] if not same_value(alt['value'], row['value'])
                and not any(same_value(alt['value'], a['value']) for a in held or []))]
            if not row['alternatives']:
                del row['alternatives']
        if (row.get('from') == 'caller' and level != SLOT and 'default' in entry and 'standard' not in row
                and name not in profile_values and not row.get('unused')
                and same_value(row.get('value'), entry['default'])):
            # a restated fixed value: the plan says whose value it is; nothing in the reuse key or the id changes
            row['from'] = 'measure'
            row['origin'] = f'measure:{measure}'
            if 'source' in entry and 'source' not in row:
                row['source'] = entry['source']
            row['basis'] = (f"{name} is the measure's fixed value ({json.dumps(entry['default'], ensure_ascii=False)}); "
                            "the call gives the same value and does not change it.")
        if row.get('from') == 'query' and 'default' in entry:
            row['from'] = 'measure'
            # which measures declare the value taken (D109: a shared slot the named measures set over the family's)
            said = [m for m, value in owners.get(name, []) if value == row.get('value')]
            if said:
                row['measures'] = said
            named = said or ([measure] if measure else [])
            row['origin'] = 'measure:' + ','.join(named) if named else 'measure'
            if 'source' in entry and 'source' not in row:
                row['source'] = entry['source']
        if spec.get('default_from') and 'default' not in spec and row.get('from') != 'dataset':
            row['rule'] = str(spec['default_from'])
            if row.get('from') == 'caller' and rule_value is not None:
                try:
                    value = rule_value(name)
                except Exception:   # the rule may read parameters the call left wrong; the row keeps the call's value
                    value = None
                if value is not None and value == row.get('value'):
                    row['equals_default'] = 'rule:' + str(spec['default_from']).partition(':')[0]
                if value is not None and value != row.get('value'):
                    row['rule_value'] = value
                    row.setdefault('alternatives', []).append(
                        {'value': value, 'origin': 'rule:' + str(spec['default_from']).partition(':')[0],
                         'why': 'the rule gives this where the call did not pin the parameter'})
        for option in (reading_options or {}).get(name, []) if not row.get('unused') else []:
            held = next((a for a in row.get('alternatives') or [] if same_value(a.get('value'), option['value'])), None)
            if held is not None:
                held['reading'] = option['reading']
            elif not same_value(row.get('value'), option['value']) and not (
                    isinstance(row.get('value'), list) and option['value'] in row['value']):
                row.setdefault('alternatives', []).append(
                    {'value': option['value'], 'origin': 'measure:' + option['reading']['measure'], 'why': 'declared alternative',
                     **({'source': option['source']} if option.get('source') else {}), 'reading': option['reading']})
    return rows


def _variant_overrides(root, name, doc, measures, named):
    """The variant's effective block entries for one measure, in the order the composer applies them."""
    return {key: spec for block in doc.get('extends') or []
            if name in block_reach(root, block, measures, named)
            for key, spec in (block.get('overrides') or {}).items()}


def _matching_variant(root, measure, available, named, measures, changed, concepts, values):
    matches = []
    for name, doc in available.items():
        overrides = _variant_overrides(root, measure['measure'], doc, measures, named)
        if not overrides:
            continue
        conventional = set()
        for key, spec in overrides.items():
            level = level_of(measure, key, root, concepts)
            if level is None:
                continue
            param = next((n for n in reversed(parameter_names(root, measure, key, concepts)) if n in values), None)
            if param is None or 'default' not in spec or not same_value(values[param], spec['default']):
                break
            if level == CONVENTION:
                conventional.add(param)
        else:
            if conventional == set(changed.values()):
                matches.append(name)
    return matches[0] if len(matches) == 1 else None


def recipe_rows(library, query, values, profile=None, *, params=()):
    """how.measure_recipes: one row per canonical id of the delivered measures."""
    root = library.root
    measures = registry(root)
    concepts = _concepts(root)
    available = variants(root)
    profile = variant_name(root, profile) if profile else None
    named = _named(query)
    call_changes = {row['name']: row for row in params if 'standard' in row and row.get('applies', True)}
    rows = []
    for name in named:
        m = measures.get(name)
        if not m:
            continue
        entries = declared(m)
        overrides = _variant_overrides(root, name, available.get(profile, {}), measures, named)
        recipe_profile = profile if any(level_of(m, k, root, concepts) == CONVENTION for k in overrides) else None
        kinds, why = id_part_values(m, values)
        dropped = not_applying(m, kinds)   # applies_with: not in the id, the reason in why
        why += [f'{q} {r}' for q, r in dropped.items()]
        changed = {}
        for key, entry in (entries or {}).items():
            if entry['level'] != CONVENTION or key in dropped:
                continue
            param = next((n for n in reversed(parameter_names(root, m, key, concepts)) if n in values), None)
            if param in call_changes:
                changed[key] = param
            if '.' in key:
                changed.update({n: n for n, row in call_changes.items() if row.get('operator_parameter') == key})
        matched = _matching_variant(root, m, available, named, measures, changed, concepts, values) \
            if changed and not recipe_profile else None
        variant = matched or recipe_profile
        base = f'{name}@{variant}' if variant else name

        quals = [next(iter(q)) if isinstance(q, dict) else q for q in m.get('qualifiers') or []]
        sweeps = []
        group = group_of(library.root, m) if quals else None
        for q in quals:
            if q in dropped:
                continue
            names = template_names(q, concepts)
            if group:
                prefix = group.removesuffix('-family') + '_'
                names += [prefix + n for n in names]
            v = next((values[n] for n in reversed(names) if n in values), None)
            sweeps.append((q, v if isinstance(v, list) else [v]))
        items = [(q, [json.dumps(v) for v in vs if v is not None]) for q, vs in sweeps]
        items += [(part, [kind]) for part, kind in kinds.items()]
        if not matched:
            items += [(key, [json.dumps(values[param], sort_keys=True)]) for key, param in changed.items()]
        ids = [base]
        for q, vs in sorted(items):
            ids = [f'{i}{"," if "[" in i else "["}{q}={v}' for i in ids for v in vs] or ids
        ids = [i + (']' if '[' in i else '') for i in ids]
        locked = ({k: _value(e) for k, e in entries.items() if '.' in k and e.get('level') == 'locked'}
                  if entries is not None else dict(m.get('fixed_params') or {}))
        for rid in ids:
            rows.append({'id': rid, 'measure': name, 'family': m.get('family', name),
                         'profile': profile if overrides else None, 'changed': sorted(changed),
                         'parameters': 'declared' if entries is not None else 'legacy',
                         **({'params': [k for k in entries if '.' not in k]} if entries else {}),
                         **({'locked': locked} if locked else {}),
                         **({'id_parts': kinds} if kinds else {}),
                         **({'why': '; '.join(why)} if why else {})})
    return rows
