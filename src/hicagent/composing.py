"""Write an ordinary flow from a measure list and describe the set's registered choices.

The engine's composer (planner/compose) completes registered measure selections; the set's catalog and its readings of
switches and presets are in catalog.py. The same measure includes are lowered when a flow is authored directly.
"""
import hashlib
import json

from .planner.compose import measure_selection
from .value_expansion import slot_kinds


# the question of a composition asked without one
COMPOSED_QUESTION = 'Composed by measure name: '


def request_of(measures, qualifiers=None, overrides=None, name=None, question=None, derived_from=None, carried=None, parts=None):
    names = [m if isinstance(m, str) else m['measure'] for m in measures]
    digest = hashlib.sha256(json.dumps([measures, qualifiers, overrides] + ([derived_from, carried] if derived_from or carried else []),
                                       sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:8]
    return {'measures': list(measures), 'name': name or f'composed-{digest}',
            'question': question or COMPOSED_QUESTION + ', '.join(names),
            **({'qualifiers': qualifiers} if qualifiers else {}),
            **({'parameter_overrides': overrides} if overrides else {}),
            # compose(parts=): what each asked part names and points at; the composer adds the measures they need (part_measures)
            **({'parts': parts} if parts else {}),
            # compose(base=, add=, drop=): the question it was built on and what it carries over (from_base)
            **({'derived_from': derived_from} if derived_from else {}), **(carried or {})}



# what a question gives beyond its measures, carried over from its head when it is the base of a composition
BASE_KEYS = ('comparison', 'qualifiers', 'parameter_overrides', 'template_limits', 'implementation', 'run_help')


def from_base(lib, base, add=None, drop=None, qualifiers=None, overrides=None):
    """(measures, qualifiers, overrides, carried): a composition built on a scientific question's measure list:
    its entries (primary and switches as it writes them) without drop, then add by name; its head keys (BASE_KEYS:
    endpoints, its own defaults and limits) carried into the composition, the caller's qualifiers and overrides on
    top. Only which measures are computed changes; no measure's definition or verdict. ValueError for a base that is
    not a question with a measure list, a drop it does not have, or nothing left."""
    if base not in lib.queries or base not in lib.requests():
        raise ValueError(f'base={base!r} is not a scientific question of this asset set (catalog(kind="questions") lists them)')
    q = lib.queries[base]
    # its own entries; the checks the generator adds (auto: label and batch checks) come again with the composition
    entries = [dict(e) for e in q.get('measures') or [] if not e.get('auto')]
    if not entries:
        raise ValueError(f'{base} runs steps of its own, not a list of measures: it cannot be a base; run it, and compose the other measures apart')
    names = [e['measure'] for e in entries]
    drop, add = list(drop or []), [m for m in (add or []) if m not in names]
    unknown = [m for m in drop if m not in names]
    if unknown:
        raise ValueError(f"drop={unknown}: not among {base}'s measures ({', '.join(names)})")
    kept = [e for e in entries if e['measure'] not in drop]
    if not kept and not add:
        raise ValueError('nothing left to compute: every measure of the base is dropped and none added')
    carried = {k: q[k] for k in BASE_KEYS if q.get(k)}
    own = dict(carried.pop('parameter_overrides', None) or {})
    if 'measures' in own and isinstance(own['measures'], dict) and isinstance(own['measures'].get('default'), list):
        listed = [m for m in own['measures']['default'] if m not in drop]
        own['measures'] = {**own['measures'], 'default': listed + [m for m in add if m not in listed]}
    elif drop:   # a dropped measure is not computed as one of its family's either (render ASKED)
        own['measures'] = {'default': [e['measure'] for e in kept] + add}
    carried.pop('qualifiers', None)
    return (kept + add, {**(q.get('qualifiers') or {}), **(qualifiers or {})} or None,
            {**own, **(overrides or {})} or None, carried)


def generate(lib, request):
    """Write named measure includes, preserving a base question's design and delivery."""
    if request['name'] in lib.queries:
        raise ValueError(f"{request['name']!r} has the same name as a template in the asset set; choose another name")
    from .candidate_measures import load, names

    local = names(lib)
    entries = {e if isinstance(e, str) else e['measure']: e for e in request['measures']}
    registered = [e for name, e in entries.items() if name not in local]
    candidates = [name for name in entries if name in local]
    out = dict(entries=[], added=[], families={}, resolved={}, ports={}, switched_on=[], choices_refused=[], problems=[])
    if registered:
        selection = measure_selection(lib, {**request, 'measures': registered})
        out.update({key: selection[key] for key in out if key in selection})
        # the measures the request's parts added (select.part_measures) are named in the flow like the caller's own, so the
        # plan lowers them; the name of an unnamed composition follows what it holds
        if selection.get('part_measures'):
            out['part_measures'] = selection['part_measures']
        for row in selection.get('part_measures') or []:
            for name in row['added']:
                entries.setdefault(name, name)
                registered.append(name)
        if selection.get('part_measures') and request['name'].startswith('composed-'):
            request = {**request, 'name': 'composed-' + hashlib.sha256(json.dumps(
                [request['name'], selection['part_measures']], sort_keys=True).encode()).hexdigest()[:8]}
    elif request.get('comparison'):
        raise ValueError('This comparison requires registered measures with per-sample pair values.')
    if out['problems']:
        return out

    flow = {'format': 1, 'kind': 'query', 'name': request['name'], 'question': request['question'],
            **{key: request[key] for key in BASE_KEYS if key in request},
            'steps': [], 'outputs': {}}
    for entry in registered:
        name = entry if isinstance(entry, str) else entry['measure']
        measure = out['resolved'].get(name, name)
        include = {'measure': measure, 'deliver': True}
        if isinstance(entry, dict):
            include['entry'] = {**entry, 'measure': measure}
        flow['steps'].append({'include': include, 'as': measure})

    ports = {name: load(lib, name, local[name])[0]['outputs'] for name in candidates}
    counts = {}
    for outputs in ports.values():
        for port in outputs:
            counts[port] = counts.get(port, 0) + 1
    for name, outputs in ports.items():
        flow['steps'].append({'include': {'measure': name}, 'as': name})
        out['ports'][name] = {}
        for port, spec in outputs.items():
            export = port if counts[port] == 1 else f'{name}_{port}'
            out['ports'][name][port] = export
            flow['outputs'][export] = {'type': spec['type'] if isinstance(spec, dict) else spec, 'from': f'{name}.{port}'}
    if candidates:
        out['entries'].extend({'measure': name} for name in candidates)
        out['families']['workspace candidates'] = candidates
    return {**out, 'flow': flow}


# How a composed call takes data files the dataset does not register; the plan page and the MCP compose tool say it.
EXTERNAL = ('External files: choose a registered set directly by name (the parameter takes a list of set names; in a template: select: {external_sets: [name]}, '
            'e.g. anchor_sets=["untreated_loops"]); declare your own files in the same call, then choose them by name: '
            'external_sets={"my_loops": {"path": "file", "type": "loop_set", "adapter": "loop_bedpe", '
            '"declare": {coordinate_system, condition, cell, source, role, assembly if the source states it}}}, with the parameter anchor_sets=["my_loops"]; '
            'how to declare: describe(names=["external_sets"]).')


def errors(out):
    """The composer's problems as compile errors, by measure name."""
    rows = []
    for p in out['problems']:
        hint = ('closest registered measure names: ' + ', '.join(p['closest']) + '; all measure names: catalog(kind="measures")' if p.get('closest')
                else 'missing: ' + '; '.join(p['missing']) if p.get('missing')
                else f"{p['measure']} is computed by the template " + ' or '.join(p['templates'])
                + '; run it directly: ' + ' or '.join(f'run(query="{t}")' for t in p['templates'])
                + (f' (describe(names=["{p["templates"][0]}"]) gives its parameters)') if p.get('templates') else '')
        rows.append({'where': 'measures' + (f": {p['measure']}" if p.get('measure') else ''), 'what': p['what'],
                     **({'measure': p['measure']} if p.get('measure') else {}), **({'hint': hint} if hint else {})})
    return rows


def _target(ref, ids):
    """The step a reference reads (the longest step id it starts with), or None for a template input."""
    best = None
    for sid in ids:
        if ref == sid or ref.startswith(sid + '.'):
            best = sid if best is None or len(sid) > len(best) else best
    return best


def shared_steps(compiled):
    """Groups of compiled steps that compute the same thing: same verb or script, same values, and inputs that are
    the same template objects or steps of the same group. Run, the second and later ones reuse the first's results."""
    rows = {r['id']: r for r in compiled['steps']}
    inputs = compiled.get('inputs', {})
    memo = {}

    def refs(value):
        if isinstance(value, str):
            return [value]
        if isinstance(value, list):
            return [x for v in value for x in refs(v)]
        if isinstance(value, dict):
            return [x for v in value.values() for x in refs(v)]
        return []

    def sig(sid):
        if sid not in memo:
            memo[sid] = None   # a cycle cannot happen in a compiled plan; guards the recursion
            row = rows[sid]

            def of(ref):
                target = _target(ref, rows)
                if target is None:
                    return ['input', sorted(inputs.get(ref.split('.')[0], [ref]))]
                return ['step', sig(target), ref[len(target):]]
            incoming = row.get('in') or {}
            pairs = incoming.items() if isinstance(incoming, dict) else enumerate(incoming)
            memo[sid] = hashlib.sha256(json.dumps(
                [row.get('operator') or row.get('script'), row.get('params', {}),
                 {str(k): [of(r) for r in refs(v)] for k, v in pairs},
                 [of(r) for r in refs(row.get('for_each'))]], sort_keys=True, default=str).encode()).hexdigest()
        return memo[sid]
    groups = {}
    for sid in rows:
        groups.setdefault(sig(sid), []).append(sid)
    return [ids for ids in groups.values() if len(ids) > 1]


def summary(lib, q, composed, compiled, bindings):
    """What a composition's plan page adds to a query's: the measures (named and added) with their family, switch and
    delivered tables, the steps several measures share (run once), the question it was built on and the questions it
    overlaps. Read from the compiled plan the lifecycle explains; nothing is compiled here."""
    from .delivers import _tokens, sources

    tables = {}
    delivery_gates = set()
    for item in q.get('delivers', []):
        for measure, when in sources(item).items():
            tables.setdefault(measure, []).append(item['table'] + (f" (when {when})" if when else ''))
            delivery_gates.update(_tokens({'when': when}))
    families, request = composed['families'], composed['request']
    measures = [{'measure': e['measure'], 'family': next(f for f, ms in families.items() if e['measure'] in ms),
                 'added': e['measure'] in composed['added'], 'when': e.get('when'),
                 'tables': list(dict.fromkeys(tables.get(e['measure'], [])))} for e in composed['entries']]
    shared = shared_steps(compiled)
    lines = []
    if request.get('derived_from'):
        d = request['derived_from']
        kept = [k for k in BASE_KEYS if k in request and k != 'qualifiers']
        lines.append(f"Built on the question {d['base']}" + (f"; added {', '.join(d['add'])}" if d.get('add') else '')
                     + (f"; dropped {', '.join(d['drop'])}" if d.get('drop') else '')
                     + (f"; kept from it: {', '.join(kept)}" if kept else '') + '.')
    from .finding import listing_module
    module = listing_module(lib)
    if module is not None and hasattr(module, 'overlap_lines'):
        # the measures the composition computes for itself: those named and those the composer added for them
        asked = ({m if isinstance(m, str) else m['measure'] for m in request['measures']}
                 | set((composed.get('resolved') or {}).values()) | set(composed['added']))
        lines += module.overlap_lines(lib, [m['measure'] for m in measures if m['measure'] in asked],
                                      base=(request.get('derived_from') or {}).get('base'), own=q['name'])
    if composed.get('notes'):
        lines.append('How parameters were read: ' + '; '.join(composed['notes']))
    if composed.get('resolved'):
        lines.append('Measures matched by wording: ' + '; '.join(f'{t} → {m}' for t, m in composed['resolved'].items()))
    lines.append('Measures to compute (measure | family | required parameter | delivered tables):')
    lines += [f"- {m['measure']} | {m['family']} | {m['when'] or '—'} | {', '.join(m['tables']) or 'only used downstream'}"
              + (' | added automatically (a named measure needs it)' if m['added'] else '') for m in measures]
    if bindings:
        from .compiler import closure, input_refs

        steps = {step['id']: step for step in compiled['steps']}
        ports = compiled.get('measure_ports', {})
        for binding in bindings.values():
            consumer, source = binding['consumer'], binding['from']
            roots = [ref for spec in ports.values() if spec['measure'] == consumer for ref in spec['refs']]
            reads = {ref for sid in closure(steps, roots) for value in steps[sid]['in'].values()
                     for ref in input_refs(value)}
            if reads.intersection(ports.get(source, {}).get('refs', [])):
                lines.append(f"- {consumer} uses {binding['label']} from {source}.")
    condition_lists = [name for name, spec in q.get('parameters', {}).items()
                       if name in delivery_gates and spec.get('type') == 'list[condition]']
    if condition_lists:
        examples = ', '.join(f'{name}=["<first condition name>", "<second condition name>"]' for name in condition_lists)
        lines.append(f'For these tables, pass lists of condition names from find in params. Use {examples}.')
    lines.append(f'Shared steps (the same computation, run once and reused by the rest): {len(shared)} groups' + ('' if shared else ', none'))
    lines += ['- ' + ' = '.join(ids) for ids in shared]
    if any(kind.endswith('_set') for i in (q.get('inputs') or {}).values() for kind in slot_kinds(i.get('type') or '')):
        lines.append(EXTERNAL)
    return {'measures': measures, 'shared': shared, 'lines': lines}
