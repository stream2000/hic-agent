"""A measure's parameters have one source, enforced by the engine (D95; design notes are not public).

A measure file may carry `parameters:`, one entry per parameter that decides its number:

    parameters:
      <name> | <operator>.<param>:
        level: locked | profile_overridable | runtime_slot   who may change it (the ladder below)
        default: <value>  |  default_from: <rule>            the value: a literal, or a derived rule (compiler.parameter_default)
        source: {paper: <key>, where} | {tool, version, where} | {library: <reason>}   or a list of them
        alternatives: [{value, source}]                      optional, data only
        multiple_of: <name>                                  optional: a length (bp) that must be a whole number of the
                                                             resolved parameter <name> (normally bin_size), checked at
                                                             compile; refused, never rounded
        logbin_range: <name>                                 optional: this measure's range parameter for
                                                             dataset.shared_resolution_for_log_bins
        applies_with: {<id part>: [<kind>, ...]}             optional: the parameter applies only when the run's kind
                                                             of that id part is listed; otherwise a swept parameter
                                                             does not fan out (the step runs once), it leaves the
                                                             canonical id, and its how.params row says applies: false
                                                             with the reason

    level                the measure   a variant   a template   a call
    locked               sets it       no          no           no
    profile_overridable  sets it       yes (id @v) no           no (it may select a variant)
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

The receipt: every `how.params` row carries `level` (and `rule` when its value came from a `default_from`), and
`how.measure_recipes` names each delivered recipe by its canonical id `measure[@variant][q=v,...]`, the qualifiers and
the id parts sorted together (`[boundary_source=registered,window=200000]`); the row gives `id_parts: {name: kind}`.
"""
import re
import json
from pathlib import Path

LEVELS = ('locked', 'profile_overridable', 'runtime_slot')
RANK = {level: i for i, level in enumerate(LEVELS)}
SLOT = 'runtime_slot'
LEGACY_KEY = 'legacy_measures'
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
        problems += _entry_problems(where, entries, papers, concepts, operators)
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
    problems += mixed_group_problems(root, measures)
    problems += variant_problems(root, measures, legacy)
    problems += template_problems(root, measures, concepts)
    return problems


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
            if not isinstance(case.get('kind'), str) or not ID_PART_KIND.match(case['kind']):
                out.append(f'{c_at}: kind is one word, the value the canonical id carries (got {case.get("kind")!r})')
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


def _entry_problems(where, entries, papers, concepts, operators):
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
                        out.append(f"queries/{path.parent.name}: parameter_overrides.{p} changes {m}'s {e.get('level')} "
                                   f'parameter {key}. A template sets only runtime slots. Name a variant (profile) if '
                                   'this is a lab convention, or register a new measure if it changes what is measured.')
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

def parameter_levels(library, query):
    """{template parameter: (level, measure, entry)} of the measures the template computes, the most restrictive
    level of any of them (a legacy measure's undeclared parameters are not listed: settable as today)."""
    measures = registry(library.root)
    concepts = _concepts(library.root)
    named = [e['measure'] for e in query.get('measures') or [] if isinstance(e, dict)]
    named += [m for m in (query.get('measure_outputs') or {}) if m not in named]
    out = {}
    for m in named:
        entries = declared(measures.get(m) or {})
        for key, e in (entries or {}).items():
            if '.' in key:
                continue
            scale = scale_of(library.root, measures[m]) if key == 'bin_size' else None
            for t in template_names(key, concepts) + ([scale] if scale else []):
                level = e.get('level', SLOT)
                if t not in out or RANK[level] < RANK[out[t][0]]:
                    out[t] = (level, m, e)
    return out


def locked_operator_params(library, query):
    """{(operator, param): (level, measure, entry)} that a dotted call override may not change: a strict measure's
    declared non-slot operator entries and a legacy measure's fixed_params."""
    measures = registry(library.root)
    out = {}
    for e in query.get('measures') or []:
        m = measures.get(e.get('measure') if isinstance(e, dict) else e) or {}
        entries = declared(m)
        items = ({k: v for k, v in entries.items() if '.' in k and v.get('level') != SLOT} if entries is not None else
                 {k: {'level': 'locked', 'default': v} for k, v in (m.get('fixed_params') or {}).items()})
        for key, entry in items.items():
            op, _, param = key.partition('.')
            out[(op, param)] = (entry['level'], m.get('measure'), entry)
    return out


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


def refusal(name, level, measure, entry, root, measures=None):
    """The refusal of a call (or a dotted override) that sets a parameter above its level: the rule now and what to do
    instead (retired parameters: refuse, don't ignore)."""
    measures = measures or registry(root)
    value = json.dumps(_value(entry), ensure_ascii=False)
    setting = [f"{v}" for v, doc in variants(root).items()
               for block in doc.get('extends') or [] if measure in block_measures(root, block, measures)
               and name in (block.get('overrides') or {})]
    if level == 'locked':
        others = [n for n, m in measures.items() if n != measure and m.get('family') and
                  m.get('family') == (measures.get(measure) or {}).get('family')]
        return (f"{name} is part of what {measure} measures (locked: {value}; source: {_source_text(entry)}). A call "
                f"cannot change it. To compute it another way, request a measure that defines it so: "
                f"{', '.join(others) if others else 'none is registered'}; a new value means registering a new measure "
                f"under its own name. Drop {name} from params to run {measure} as defined.")
    alts = ', '.join(json.dumps(a.get('value'), ensure_ascii=False) for a in entry.get('alternatives') or [])
    route = (f"Registered variants that set it: {', '.join(setting)} (compose(measures=['{measure}'], "
             f"preset='<variant>'), or compose(base=<question>, preset='<variant>') for a scientific question)." if setting else
             f"No registered variant sets it now; a different value is a variant registered in an asset set (kind: "
             f"variant), whose results carry the id {measure}@<variant>.")
    return (f"{name} of {measure} is a convention the measure fixes ({value}; source: {_source_text(entry)}"
            + (f"; known alternatives: {alts}" if alts else '') + f"). A call cannot set it. {route} Drop {name} from "
            f"params to run {measure} as defined.")


def locked_variant_text(variant, measure, key, m):
    entry = (declared(m) or {}).get(key) or {'default': (m.get('fixed_params') or {}).get(key)}
    return (f"variants/{variant}: {key} is locked in {measure} (source: {_source_text(entry)}): a variant may override "
            f"only profile_overridable and runtime_slot parameters. A different {key} is a different measure; register "
            "it under its own name, with its sources and a golden reference.")


def variant_name(root, name):
    """A variant's registered name from its name or one of its aliases (None if none matches)."""
    found = variants(root)
    return name if name in found else next((n for n, v in found.items() if name in (v.get('aliases') or [])), None)


def check_call(library, query, supplied, profile=None):
    """Errors for call params set above their level (most restrictive delivered measure; a value equal to a locked
    one is accepted, DESIGN §13.2). profile: {name, values} of the variant the call chose; the values it put in params
    are the variant's (a variant may set profile_overridable parameters; load time refused it on locked ones)."""
    levels = parameter_levels(library, query)
    measures = registry(library.root)
    concepts = _concepts(library.root)
    from_variant = (profile or {}).get('values') or {}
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
        if level == SLOT or (name in from_variant and from_variant[name] == value and level != 'locked'):
            continue
        if level == 'locked' and 'default' in entry and value == entry['default']:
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


def multiple_errors(library, query, values):
    """Plan errors for a length parameter whose entry says `multiple_of: <name>` when a resolved value is not a positive
    whole number of the resolved <name> (a list: every element). Refused, not rounded: rounding would compute another
    quantity than the one asked for. A parameter shared by several delivered measures is checked once."""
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


def annotate_params(library, query, rows, declarations, rule_value=None):
    """Add `level` to the receipt's how.params rows, `rule` where the value came from a derived rule (default_from),
    `rule_value` where a call pinned a derived slot (what the rule gives), and `from: measure` for a default a strict
    measure owns. rule_value: name -> the rule's value (the compiler's default resolution)."""
    levels = parameter_levels(library, query)
    owners = _default_owners(library, query)
    for row in rows:
        name = row['name']
        spec = declarations.get(name) or {}
        level, _, entry = levels.get(name, (SLOT, None, {}))
        row['level'] = level
        if row.get('from') == 'query' and 'default' in entry:
            row['from'] = 'measure'
            # which measures declare the value taken (D109: a shared slot the named measures set over the family's)
            said = [m for m, value in owners.get(name, []) if value == row.get('value')]
            if said:
                row['measures'] = said
        if spec.get('default_from') and 'default' not in spec and row.get('from') != 'dataset':
            row['rule'] = str(spec['default_from'])
            if row.get('from') == 'caller' and rule_value is not None:
                try:
                    value = rule_value(name)
                except Exception:   # the rule may read parameters the call left wrong; the row keeps the call's value
                    value = None
                if value is not None and value != row.get('value'):
                    row['rule_value'] = value
    return rows


def recipe_rows(library, query, values, profile=None):
    """how.measure_recipes: one row per canonical id of the delivered measures."""
    measures = registry(library.root)
    concepts = _concepts(library.root)
    touched = set()
    profile = variant_name(library.root, profile) if profile else None
    var = variants(library.root).get(profile) if profile else None
    recipe_change = set()
    named = [e['measure'] for e in query.get('measures') or [] if isinstance(e, dict)]
    named += [m for m in (query.get('measure_outputs') or {}) if m not in named]
    for block in (var or {}).get('extends') or []:
        # the value goes to the group's shared parameter: every member of the group named in this call receives it
        targets = block_reach(library.root, block, measures, named)
        touched |= set(targets)
        for m in targets:
            if any(level_of(measures[m], k, library.root, concepts) == 'profile_overridable'
                   for k in block.get('overrides') or {}):
                recipe_change.add(m)
    rows = []
    for name in dict.fromkeys(named):
        m = measures.get(name)
        if not m:
            continue
        entries = declared(m)
        base = name + (f'@{profile}' if name in recipe_change else '')
        kinds, why = id_part_values(m, values)
        dropped = not_applying(m, kinds)   # applies_with: not in the id, the reason in why
        why += [f'{q} {r}' for q, r in dropped.items()]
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
        ids = [base]
        for q, vs in sorted(items):
            ids = [f'{i}{"," if "[" in i else "["}{q}={v}' for i in ids for v in vs] or ids
        ids = [i + (']' if '[' in i else '') for i in ids]
        locked = ({k: _value(e) for k, e in entries.items() if '.' in k and e.get('level') == 'locked'}
                  if entries is not None else dict(m.get('fixed_params') or {}))
        for rid in ids:
            rows.append({'id': rid, 'measure': name, 'family': m.get('family', name),
                         'profile': profile if name in touched else None,
                         'parameters': 'declared' if entries is not None else 'legacy',
                         **({'params': [k for k in entries if '.' not in k]} if entries else {}),
                         **({'locked': locked} if locked else {}),
                         **({'id_parts': kinds} if kinds else {}),
                         **({'why': '; '.join(why)} if why else {})})
    return rows
