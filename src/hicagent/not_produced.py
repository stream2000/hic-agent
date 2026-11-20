"""What a plan will not produce with the inputs it was given, and why: the delivery's `not_produced` reasons and
explain's `will_not_produce` come from the rows made here, so the two say the same.

The reasons, said apart (a table with no rows is never delivered):
- switch off: a parameter turns the output off (compiler `not_produced`);
- skipped: a declared precondition is not met, or every input of the step is an optional set of the caller's
  files (or of steps skipped for that) and none was given: the step is not run (compiler `left_out`);
- computed without: the step runs on its other inputs but got none of the caller's files on its optional list
  inputs (e.g. peaks from `peak_sets`); a table of it with no rows says so, and so does a table of a step that reads
  only such steps.
Anything else with no rows is "the mode does not apply": the data and settings gave no row.
"""
from .compiler import _optional, _refs, _slot, input_refs

MODE = 'not produced this time (mode does not apply)'


def optional_list(item):
    """An input that may be empty and has no upper bound (a list of the caller's sets)."""
    item = _slot(item)
    count = item.get('count')
    return _optional(item) and not (isinstance(count, dict) and 'max' in count)


def caller_inputs(query):
    """{query input: [the list parameters its select names]} for the inputs the caller fills by naming registered or
    declared sets (`select: {external_sets: $param}`)."""
    out = {}
    for name, spec in (query.get('inputs') or {}).items():
        select = (spec or {}).get('select') or {}
        refs = sorted(_refs(select.get('external_sets'))) if isinstance(select, dict) else []
        if refs:
            out[name] = refs
    return out


def _owner(ref, steps):
    return ref if ref in steps else ref.rpartition('.')[0] if ref.rpartition('.')[0] in steps else None


def caller_slots(spec_inputs, binding, given, emptied=()):
    """{slot: refs} of the step's optional list slots bound only to the caller's sets (`given`, caller_inputs) or to
    steps skipped because they got none (`emptied`). The one rule the compiler (which steps run) and the delivery
    (why a table is empty) both use."""
    out = {}
    for slot, item in spec_inputs.items():
        refs = input_refs(binding.get(slot, []))
        if refs and optional_list(item) and all(r in given or _owner(r, emptied) for r in refs):
            out[slot] = refs
    return out


def empty_input_steps(steps, query, inputs):
    """{step id: {slots, params, via}} for the steps that run without any of the caller's files on their optional list
    inputs (`via` empty; slots dropped because they read skipped steps count, step['without']), or whose fed inputs
    all come from such steps (`via` names them)."""
    given = caller_inputs(query)
    ids = {step['id'] for step in steps}
    out = {}
    for step in steps:
        spec = (step.get('spec') or {}).get('inputs') or {}
        binding = step['in'] if isinstance(step.get('in'), dict) else dict(zip(spec, step.get('in') or []))
        caller = caller_slots(spec, binding, given)
        without = step.get('without') or {}
        empty = {slot: refs for slot, refs in caller.items() if not any(inputs.get(r) for r in refs)}
        if (caller or without) and len(empty) == len(caller):
            params = {p for refs in empty.values() for r in refs for p in given[r]} | {p for ps in without.values() for p in ps}
            out[step['id']] = dict(slots=sorted(set(empty) | set(without)), params=sorted(params), via=[])
            continue
        if caller:
            continue
        # fed only by steps that got nothing of the caller's: empty for their reason
        other = [r for slot in spec for r in input_refs(binding.get(slot, []))]
        owners = [_owner(r, ids) for r in other if inputs.get(r) or _owner(r, ids)]
        if owners and all(o in out for o in owners):
            roots = [out[o] for o in dict.fromkeys(owners)]
            out[step['id']] = dict(slots=sorted({s for r in roots for s in r['slots']}),
                                   params=sorted({p for r in roots for p in r['params']}),
                                   via=list(dict.fromkeys(owners)))
    return out


def reason(row):
    """The not_produced reason of a table with no rows from a step that got none of the caller's files (row of
    empty_input_steps): the step ran, on its other inputs."""
    given = ', '.join(row['params'])
    if row['via']:
        return f"no rows: computed from tables made without {', '.join(row['slots'])} ({given} empty)"
    return f"no rows: computed without {', '.join(row['slots'])} ({given} empty)"


def _readers(steps, query, params):
    """The running steps that read any of `params` (in their parameters, their switches or the caller sets they
    bind), with every step downstream of them."""
    given = caller_inputs(query)
    hit = set()
    for step in steps:
        spec = (step.get('spec') or {}).get('inputs') or {}
        binding = step['in'] if isinstance(step.get('in'), dict) else dict(zip(spec, step.get('in') or []))
        refs = [r for b in binding.values() for r in input_refs(b)]
        read = (_refs(step.get('params') or {}) | _refs(step.get('when'))
                | {p for r in refs for p in given.get(r, [])} | {p for ps in (step.get('without') or {}).values() for p in ps})
        if read & set(params) or any(_owner(r, hit) for r in refs):
            hit.add(step['id'])
    return hit


def will_not_produce(query, steps, outputs, outputs_off, skipped_outputs, skip_hits, refs, empty, left_out_measures=(),
                     measure_names=None):
    """[{measure, title, outputs, whole, kind, why, give, fix, unchanged}] for explain's first screen and the README's
    Not answered: the template's results this call will not produce, or produces without some of the caller's files,
    and what would produce them. Only the measures the call asks for (left_out_measures are dropped).
    give: parameter or switch names; fix: the skip's own sentence; unchanged: giving them changes no other result.
    outputs: the kept outputs; outputs_off: {output: switches off}; skipped_outputs and skip_hits ({output: its
    left-out row}): the compiler's; refs: {output: the step refs it comes from}; empty: empty_input_steps."""
    by_output = {}
    for name, switches in outputs_off.items():
        by_output[name] = ('switch off', f"switch off ({', '.join(switches)})",
                           [f'{s[4:]} off' if s.startswith('not ') else s for s in switches], None,
                           [s.removeprefix('not ') for s in switches])
    for name, why in skipped_outputs.items():
        hit = skip_hits.get(name.partition('.')[0]) or {}
        params = hit.get('params') or []
        by_output[name] = ('skipped', why, params, None if params else hit.get('fix'), params)
    for name, sources in refs.items():
        if name in by_output or name not in outputs:
            continue
        rows = [empty.get(r) or empty.get(r.rpartition('.')[0]) for r in sources]
        if sources and all(rows):
            params = sorted({p for row in rows for p in row['params']})
            by_output[name] = ('computed without', reason(rows[0]), params, None, params)
    dropped = {r['measure'] for r in left_out_measures or []}
    measures = query.get('measure_outputs') or {name: [name] for name in by_output}
    sources = {name: spec['from'] for name, spec in outputs.items()}
    out = []
    for measure, names in measures.items():
        hit = [n for n in names if n in by_output]
        if not hit or measure in dropped:
            continue
        kinds = list(dict.fromkeys(by_output[n][0] for n in hit))
        params = sorted({p for n in hit for p in by_output[n][4]})
        # the other results stay as they are when no running step outside this measure reads what is to be given
        reading = _readers(steps, query, params) if params else None
        others = [n for n, ref in sources.items() if n.partition('.')[0] not in names]
        unchanged = reading is not None and not any(
            (ref if ref in reading else ref.rpartition('.')[0]) in reading for n, ref in sources.items() if n in others)
        out.append(dict(measure=measure, title=(measure_names or {}).get(measure, measure),
                        outputs=hit, whole=len(hit) == len(names) and 'computed without' not in kinds,
                        kind=kinds[0] if len(kinds) == 1 else 'mixed',
                        why=list(dict.fromkeys(by_output[n][1] for n in hit)),
                        give=list(dict.fromkeys(g for n in hit for g in by_output[n][2])),
                        fix=next((by_output[n][3] for n in hit if by_output[n][3]), None), unchanged=unchanged))
    return out
