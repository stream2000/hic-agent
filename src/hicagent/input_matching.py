"""How the files a caller gives are matched to the Hi-C side of a measure, said by the engine from the flow itself.

A measure reads some inputs from the caller's files: an input whose spec selects `external_sets` through a parameter
(`peak_sets`, `signal_sets`, `gene_change_table_sets`, ...). A measure's own words do not say whether such a file must come
from the same samples (or cultures) as the Hi-C maps, so it is derived here from the measure's compiled flow and never
written by hand.

The flow: the composed query expanded by the planner's own include and `when` expansion (`planner.expand._expand`), once
per scenario. A scenario gives some external parameters a value (the files are named `x`; nothing is read):
  1. each external parameter alone;
  2. all of them together (of each group of `exclusive_parameters` one member at a time): a parameter that is read only
     beside another (an annotation beside the count tables it is joined to) meets the Hi-C side here;
  3. the same, with one more list switch the flow's `when` names turned on, one at a time (the loop-domain sets, read
     only with loop_domain_positions; switches can exclude each other);
  4. the same, once for each value a `{equals: [$parameter, value]}` condition names (the orientation genes, read only
     with orientation_track gene_density);
  5. each of the above with one parameter left out: a parameter that replaces the Hi-C maps (a labelled interval set read
     instead of them) hides the meeting of the others.
A scenario is expanded only while a parameter it gives has no meeting yet; a parameter's meetings are those of the scenarios
that give it a value.

Origins. An input that does not select external sets is the Hi-C side. A step's output has the origins of everything the
step reads: `files` (the external parameters it is made from) and `hic`. `identity` is the part of `files` whose declared
facts the output still carries: a slot's files count when the operator lists `condition` or `sample` in its `reads_facts`
for that slot (a count table gives its declared condition to the gene table made from it; the annotation it is joined to
does not).

Meeting. A step where files (a slot with `files` and no `hic`) meet the Hi-C side (another slot, or the for_each, with
`hic`) binds them. A step that only reshapes files has no Hi-C slot: the files pass through it. At the meeting, for the
parameters in the slot's `identity`, the binding is
  - by sample: the slot is bound `{from: ..., match: sample}`;
  - by condition: `match: condition`, or the operator's `match_condition` is true at the step (the files are paired only
    with the Hi-C objects of their declared condition);
  - to every sample: neither;
  - unknown: any other `match`, or a `match_condition` left to a template parameter.
The other parameters of the slot (`files` minus `identity`) are applied to every sample. A parameter with several
meetings takes the strictest (by sample, by condition, to every sample): the line says what the files must match. A
parameter whose files never meet the Hi-C side is unbound (two tables associated with each other): no line says how it is
matched. The assembly of a parameter is checked when its files are imported with coordinates (a loop, peak, boundary, gene, motif
or signal set: the import refuses a declared assembly other than the maps' and the compile-time `assembly` check flags
coordinates that fit another one) or when an operator that reads the files alone at a meeting declares for that slot a
`reads_facts` fact that carries the assembly (ASSEMBLY_FACTS) or runs `reference_consistent` on it (a table).

tests/core/library/test_inputs_matched.py holds every measure of the core set to a known binding.
"""
import itertools
import re
from pathlib import Path

HIC = 'hic'
BY_SAMPLE, BY_CONDITION, EVERY_SAMPLE, UNBOUND, UNKNOWN = 'by_sample', 'by_condition', 'every_sample', 'unbound', 'unknown'
STRICTNESS = (BY_SAMPLE, BY_CONDITION, EVERY_SAMPLE)       # strictest first
KNOWN = (*STRICTNESS, UNBOUND)
# the types an external set is imported as with coordinates: the import and the compile-time `assembly` check then refuse or
# flag a set on another assembly than the matrices (importing.ADAPTERS, ALSO_IMPORTS); a table (processed_table) has none
# the facts of an input that carry its genome assembly (an operator that reads one refuses another assembly)
ASSEMBLY_FACTS = ('assembly', 'reference')
ASSEMBLY_CHECKS = ('reference_consistent',)
# the facts that make a step's output the file's own (what it was declared with)
IDENTITY_FACTS = ('condition', 'sample')
# an operator parameter that pairs a file only with the Hi-C objects of its declared condition
MATCH_CONDITION = 'match_condition'
# the unit of a concept whose value names a column of the caller's sample sheet: a pairing parameter
PAIRING_UNITS = ('sample sheet column',)

# The agent-facing lines (wording by the interaction lead, 2026-11-24).
LINES = {
    BY_CONDITION: ('{param}: matched to the Hi-C maps by its declared condition{assembly}; '
                   'it need not come from the same samples or cultures as the maps.'),
    BY_SAMPLE: '{param}: matched to each Hi-C sample by its declared sample; it must come from the same samples.',
    EVERY_SAMPLE: '{param}: applied to every Hi-C sample{assembly}; any source on the same assembly.',
}
ASSEMBLY_TEXT = {BY_CONDITION: ' and assembly', EVERY_SAMPLE: '; its assembly is checked', BY_SAMPLE: ''}


def external_parameter(spec):
    """The parameter an input spec selects external sets through (`select: {external_sets: $name}`), or None."""
    named = ((spec or {}).get('select') or {}).get('external_sets')
    return named[1:] if isinstance(named, str) and named.startswith('$') else None


def _items(binding):
    return binding if isinstance(binding, list) else [binding]


def _refs(binding):
    """The names a binding reads: a name, a list of names, `{from: ..., match|all|optional}` or a list of those."""
    out = []
    for item in _items(binding):
        if isinstance(item, dict):
            out += _refs(item.get('from'))
        elif isinstance(item, str):
            out.append(item)
    return out


def expanded(library, query, given):
    """The query's steps with its includes and sweeps expanded and `when` evaluated, the parameters `given` ({name: value})
    over the query's defaults. An include parameter without a value reads as unset; a sweep over an unset list runs once."""
    from .compiler import _expand
    from .value_expansion import parameter_refs, replace_parameters
    values = {name: spec.get('default') for name, spec in (query.get('parameters') or {}).items()}
    values.update(given)

    def bind_parameter(value, kind, where):
        if parameter_refs(value) - values.keys():
            return value
        found = replace_parameters(value, values)
        return ['$sweep'] if found is None and kind == 'list' else found

    def default_parameter(name, spec, context, included=False):
        return (spec['default'], 'query') if 'default' in spec else (None, 'data')

    return _expand(library, query, Path('.'), [], bind_parameter, default_parameter, stack=(query.get('name'),),
                   exported={}, unbound={}, notes={}, labels={}, switched_off={}, scopes={}, read=set())


def _flow_parts(library, query, seen=()):
    """The queries of the flow: the query and the fragments it includes, however deep."""
    yield query
    for item in _walk(query.get('steps') or ()):
        name = item.get('include')
        if isinstance(name, str) and name not in seen and name in library.queries:
            yield from _flow_parts(library, library.queries[name], (*seen, name))


def _walk(items):
    for item in items:
        yield item
        yield from _walk(item.get('steps') or ())


def _conditions(library, query):
    """(switches, values) the flow's `when` conditions name: the parameters read as a bare switch, and {parameter: [values]}
    read in `{equals: [$parameter, value]}`, in first-seen order."""
    switches, values = [], {}

    def read(when):
        if isinstance(when, str) and when.startswith('$'):
            switches.append(when[1:])
        elif isinstance(when, list):
            for item in when:
                read(item)
        elif isinstance(when, dict):
            if 'equals' in when and isinstance(when['equals'][0], str) and when['equals'][0].startswith('$'):
                values.setdefault(when['equals'][0][1:], []).append(when['equals'][1])
            for key in ('not', 'contains'):
                if key in when and key != 'contains':
                    read(when[key])

    for part in _flow_parts(library, query):
        for item in (*_walk(part.get('steps') or ()), *(part.get('outputs') or {}).values()):
            if not isinstance(item, dict):
                continue
            read(item.get('when'))
            incoming = item.get('in') if isinstance(item.get('in'), dict) else {}
            for binding in [*incoming.values(), *(item.get('bind') or {}).values()]:
                for entry in _items(binding):
                    if isinstance(entry, dict):
                        read(entry.get('when'))
    return list(dict.fromkeys(switches)), {k: list(dict.fromkeys(v)) for k, v in values.items()}


def scenarios(library, query, external):
    """[(parameters it gives, {name: value})], in the order of the module text; later ones are expanded only for the
    parameters the earlier ones left unbound (`derive`)."""
    given = lambda names: {name: ['x'] for name in names}
    groups = [[p for p in group if p in external] for part in _flow_parts(library, query)
              for group in part.get('exclusive_parameters') or []]
    groups = [g for g in groups if len(g) > 1]
    loose = [p for p in external if not any(p in g for g in groups)]
    together = [list(dict.fromkeys([*loose, *choice])) for choice in itertools.product(*groups)] or [external]
    declared = query.get('parameters') or {}
    switches, values = _conditions(library, query)
    switches = [n for n in switches if n in declared and n not in external and declared[n].get('default') == []
                and 'list' in str(declared[n].get('type'))]
    options = [{}] + [{name: option} for name, found in values.items() if name in declared and name not in external
                      for option in found if option != declared[name].get('default')]
    out = [([p], given([p])) for p in external] + [(names, given(names)) for names in together]
    # one more switch at a time: switches can exclude each other (dihmm_positions and loop_domain_positions)
    out += [(names, {**given(names), switch: ['enabled']}) for switch in switches for names in together]
    # a value condition (orientation_track equals gene_density): each value the default does not give
    out += [(names, {**given(names), **option}) for option in options[1:] for names in together]
    # all but one: a parameter that replaces the Hi-C maps (a labelled interval set read instead of them) hides the others
    for left in external:
        out += [([n for n in names if n != left], {**given([n for n in names if n != left]), **option})
                for option in options for names in together if left in names and len(names) > 1]
    return out


def _spec(library, step):
    """The registration of the operator (the method the step runs), {} for an unknown operator or a script step."""
    operator = (getattr(library, 'operators', None) or {}).get(step.get('operator'))
    if operator is None:
        return {}
    literal = {k: v for k, v in (step.get('params') or {}).items() if not (isinstance(v, str) and v.startswith('$'))}
    return (operator.for_params(literal) if hasattr(operator, 'for_params') else operator).spec


def _slots(step, spec):
    """{slot: binding} of a step's inputs (the list form is positional, by the operator's slot order)."""
    incoming = step.get('in') or {}
    return incoming if isinstance(incoming, dict) else dict(zip(spec.get('inputs') or (), incoming))


def binding_of(library, step, binding):
    """(kind, how) a slot of the step is bound to the Hi-C side (the meeting rules of the module text)."""
    for item in _items(binding):
        if isinstance(item, dict) and 'match' in item:
            fact = item['match']
            if fact in ('sample', 'condition'):
                return (BY_SAMPLE if fact == 'sample' else BY_CONDITION), f'match: {fact}'
            return UNKNOWN, f'match: {fact!r}'
    given = step.get('params') or {}
    value = given[MATCH_CONDITION] if MATCH_CONDITION in given else ((_spec(library, step).get('params') or {}).get(MATCH_CONDITION) or {}).get('default')
    if isinstance(value, str) and value.startswith('$'):
        return UNKNOWN, f'{MATCH_CONDITION} is left to the template parameter {value}'
    return (BY_CONDITION, MATCH_CONDITION) if value is True else (EVERY_SAMPLE, 'no match')


def _assembly_checked(spec, slot):
    if set((spec.get('reads_facts') or {}).get(slot) or ()) & set(ASSEMBLY_FACTS):
        return True
    for entry in spec.get('checks') or ():
        name, on = (entry.get('check'), entry.get('on') or ()) if isinstance(entry, dict) else (entry, ())
        if name in ASSEMBLY_CHECKS and (not on or slot in on):
            return True
    return bool(set(spec.get('combine_checks') or ()) & set(ASSEMBLY_CHECKS))


def coordinate_types():
    """The types an adapter imports with coordinate columns."""
    from .importing import ADAPTERS, ALSO_IMPORTS
    return {t for adapter, (t, columns) in ADAPTERS.items() if columns} | {t for adapter, more in ALSO_IMPORTS.items()
                                                                            if ADAPTERS[adapter][1] for t in more}


def meetings_of(library, query, steps):
    """[{param, step, operator, slot, kind, how, assembly}] for the steps of one expansion where files meet the Hi-C side."""
    coordinates = coordinate_types()
    kinds = {}
    for spec in (query.get('inputs') or {}).values():
        if p := external_parameter(spec):
            kinds.setdefault(p, set()).update(spec['type'] if isinstance(spec['type'], list) else [spec['type']])
    inputs = {slot: ((frozenset({p}), frozenset({p}), False) if (p := external_parameter(spec))
                     else (frozenset(), frozenset(), 'external_sets' not in (spec.get('select') or {})))
              for slot, spec in (query.get('inputs') or {}).items()}
    by_id = {step['id']: step for step in steps}
    info = {}                                   # step id -> (files, identity, hic)

    def node(ref, seen=()):
        name = ref
        while name:
            if name in inputs:
                return inputs[name]
            if name in by_id:
                return output(name, seen)
            name = name.rpartition('.')[0]
        return frozenset(), frozenset(), False

    def of(binding, seen):
        found = [node(r, seen) for r in _refs(binding)]
        return (frozenset().union(*(f[0] for f in found)), frozenset().union(*(f[1] for f in found)), any(f[2] for f in found))

    def output(sid, seen):
        if sid not in info:
            if sid in seen:
                return frozenset(), frozenset(), False
            step = by_id[sid]
            spec = _spec(library, step)
            files, identity, hic = frozenset(), frozenset(), False
            for slot, binding in _slots(step, spec).items():
                f, i, h = of(binding, (*seen, sid))
                files, hic = files | f, hic or h
                facts = (spec.get('reads_facts') or {}).get(slot)
                identity |= i if not spec or facts is None or set(facts) & set(IDENTITY_FACTS) else frozenset()
            h = of(step.get('for_each'), (*seen, sid)) if step.get('for_each') else (frozenset(), frozenset(), False)
            info[sid] = (files | h[0], identity | h[1], hic or h[2])
        return info[sid]

    found = []
    for step in steps:
        spec = _spec(library, step)
        slots = _slots(step, spec)
        per = {slot: of(binding, (step['id'],)) for slot, binding in slots.items()}
        walked = of(step.get('for_each'), (step['id'],)) if step.get('for_each') else (frozenset(), frozenset(), False)
        for slot, (files, identity, hic) in per.items():
            if hic or not files or not (walked[2] or any(h for s, (_, _, h) in per.items() if s != slot)):
                continue
            kind, how = binding_of(library, step, slots[slot])
            read = _assembly_checked(spec, slot)
            for param in sorted(files):
                found.append({'param': param, 'step': step['id'], 'operator': step.get('operator'), 'slot': slot,
                              'kind': kind if param in identity else EVERY_SAMPLE,
                              'how': how if param in identity else 'carried by a table made from other files',
                              'assembly': bool(kinds.get(param, set()) & coordinates) or (read and files == {param})})
        # the files walked by the step (for_each) and a Hi-C slot matched to each of them
        if walked[0] and not walked[2]:
            for slot, binding in slots.items():
                if per[slot][2] and any(isinstance(b, dict) and 'match' in b for b in _items(binding)):
                    kind, how = binding_of(library, step, binding)
                    for param in sorted(walked[1]):
                        found.append({'param': param, 'step': step['id'], 'operator': step.get('operator'), 'slot': slot,
                                      'kind': kind, 'how': how + ' (to the step\'s for_each)',
                                      'assembly': bool(kinds.get(param, set()) & coordinates)})
    return found


def external_parameters(query):
    """The parameters the query's inputs select external sets through, in input order."""
    return list(dict.fromkeys(p for spec in (query.get('inputs') or {}).values() if (p := external_parameter(spec))))


def derive(library, query, only=None):
    """{parameter: {'kind', 'assembly', 'meetings'}} for every parameter the query's inputs select external sets through
    (module text), or for those in `only`. `meetings`: where the files meet the Hi-C side, one row per step and slot. A
    scenario is expanded only while a parameter it gives (and `only` allows) has no meeting yet."""
    external = external_parameters(query)
    rows = {p: [] for p in external}
    for names, given in scenarios(library, query, external):
        if all(rows[p] for p in names) or (only is not None and not set(names) & set(only)):
            continue
        for row in meetings_of(library, query, expanded(library, query, given)):
            if row['param'] in names and row not in rows[row['param']]:
                rows[row['param']].append(row)
    out = {}
    for param, meetings in rows.items():
        if only is not None and param not in only:
            continue
        kinds = {m['kind'] for m in meetings}
        kind = UNBOUND if not meetings else UNKNOWN if UNKNOWN in kinds else next(k for k in STRICTNESS if k in kinds)
        out[param] = {'kind': kind, 'assembly': any(m['assembly'] for m in meetings), 'meetings': meetings}
    return out


def line(param, derived):
    """The page line of one parameter, or None for a binding that has none (unbound, unknown)."""
    template = LINES.get(derived['kind'])
    return template.format(param=param, assembly=ASSEMBLY_TEXT[derived['kind']] if derived['assembly'] else '') if template else None


def lines(library, query, only=None):
    """[{param, slots, kind, line}] for each external-set parameter of the query that has a line (all of them, or those in
    `only`), in input order."""
    derived = derive(library, query, only)
    rows = {}
    for slot, spec in (query.get('inputs') or {}).items():
        param = external_parameter(spec)
        if param in derived and (text := line(param, derived[param])):
            rows.setdefault(param, {'param': param, 'slots': [], 'kind': derived[param]['kind'], 'line': text})['slots'].append(slot)
    return list(rows.values())


def for_errors(library, query, errors, needs):
    """{parameter: {slots, line}} (the receipt's inputs_matched) for the external-set parameters an entry of a not-runnable
    reply is about, {} when none is: derived only then, from the flow the call compiled."""
    external = external_parameters(query)
    if not external or not (errors or needs):
        return {}
    probe = {p: {'slots': [s for s, spec in (query.get('inputs') or {}).items() if external_parameter(spec) == p], 'line': ''}
             for p in external}
    named = [p for p in external if any(attached({p: probe[p]}, e.get('where'), str(e.get('hint') or ''), None) for e in errors)
             or any(attached({p: probe[p]}, None, '', n.get('param')) for n in needs)]
    return {row['param']: {'slots': row['slots'], 'line': row['line']} for row in lines(library, query, named)} if named else {}


def attached(matched, where=None, hint='', param=None):
    """The lines of `matched` ({parameter: {slots, line}}, the receipt's inputs_matched) that an entry of the not-runnable
    page is about: it is at params.<parameter> or inputs.<a slot of the parameter>, asks for the parameter, or its hint names it."""
    found = []
    for name, row in (matched or {}).items():
        at, slots = str(where or ''), row.get('slots') or []
        if (name == param or at == f'params.{name}' or any(at == f'inputs.{s}' or at.startswith(f'inputs.{s}.') for s in slots)
                or (hint and re.search(rf'(?<![\w.]){re.escape(name)}(?!\w)', hint))):
            found.append(row['line'])
    return found
