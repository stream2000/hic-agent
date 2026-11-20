"""Write an ordinary flow from a measure list and describe the set's registered choices.

The asset set's composer completes registered measure selections, maps presets
to declared parameters, and exposes its measure catalog. The same measure
includes are lowered when a flow is authored directly.
"""
import hashlib
import json

from .library import module_at


def composer(lib):
    path = lib.manifest.get('composer')
    if not path:
        raise ValueError(f'asset set {lib.name} registers no composer for composing by measure name (composer in assetset.yaml); use run(query=template name).')
    return module_at(lib.root / path)


def _optional(lib, attr):
    """The composer's function `attr`, or None when the set has no composer or the composer lacks it."""
    return getattr(composer(lib), attr, None) if lib.manifest.get('composer') else None


def set_names(lib):
    """{name: kind} the asset set registers beyond templates, fragments, operators and types ({} without them)."""
    names = _optional(lib, 'names')
    return names() if names else {}


def name_page(lib, name):
    return _optional(lib, 'name_page')(name)


def parameter_sets(lib):
    sets = _optional(lib, 'parameter_sets')
    return sets() if sets else []


def measure_units(lib, names):
    """{measure: {unit, sample_unit, pair_value}} from the composer's measure_units(), {} without one."""
    units = _optional(lib, 'measure_units')
    return units(names) if units else {}


def catalog(lib, family=None):
    """The set's measure catalog (measure_catalog()), or one family's part of it. Whole while it fits
    planning.PAGE_BUDGET; over it, and when the composer has measure_index(), the family index with a note
    saying how long the whole is and how to get each family."""
    from .planning import PAGE_BUDGET
    gen = composer(lib)
    if family is not None:
        return gen.measure_catalog(family)
    text = gen.measure_catalog()
    budget = PAGE_BUDGET
    if len(text) <= budget or not hasattr(gen, 'measure_index'):
        return text
    index = gen.measure_index()
    if len(index) > budget:
        index = gen.measure_index(names=False)
    return (f'The whole measure catalog is {len(text):,} characters, over the {budget:,} a page holds, so here is '
            'its index: each family with its measures. catalog(kind="measures", family="<family>") gives one family\'s lines (what '
            'each measure is, how users ask for it); describe(names=[<measure>]) gives one measure in full.\n' + index)


# the question of a composition asked without one
COMPOSED_QUESTION = 'Composed by measure name: '


def request_of(measures, qualifiers=None, overrides=None, name=None, question=None, derived_from=None, carried=None):
    names = [m if isinstance(m, str) else m['measure'] for m in measures]
    digest = hashlib.sha256(json.dumps([measures, qualifiers, overrides] + ([derived_from, carried] if derived_from or carried else []),
                                       sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:8]
    return {'measures': list(measures), 'name': name or f'composed-{digest}',
            'question': question or COMPOSED_QUESTION + ', '.join(names),
            **({'qualifiers': qualifiers} if qualifiers else {}),
            **({'parameter_overrides': overrides} if overrides else {}),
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
        selection = composer(lib).measure_selection({**request, 'measures': registered})
        out.update({key: selection[key] for key in out if key in selection})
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


def switch_values(lib, params):
    """(params, notes, problems): the composer's reading of switch values written as true/false (switch_values() in
    the composer, when it has one; else the params unchanged)."""
    read = _optional(lib, 'switch_values')
    return read(params) if read else (params, [], [])


def preset_values(lib, name, q, out):
    """(values, notes, problems) of a named parameter set for the composed template (the composer's preset_values()):
    the caller's own params are merged over these."""
    read = _optional(lib, 'preset_values')
    if read is None:
        return {}, [], [{'where': 'preset', 'what': f'asset set {lib.name} has no parameter sets', 'hint': 'leave out preset'}]
    return read(name, q.get('parameters') or {}, out.get('families') or {})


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


def summary(lib, q, composed, compiled):
    """What a composition's plan page adds to a query's: the measures (named and added) with their family, switch and
    delivered tables, the steps several measures share (run once), the question it was built on and the questions it
    overlaps. Read from the compiled plan the lifecycle explains; nothing is compiled here."""
    tables = {}
    for item in q.get('delivers', []):
        tables.setdefault(item.get('measure'), []).append(item['table'] + (f" (when {item['when']})" if item.get('when') else ''))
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
    lines.append('Measures to compute (measure | family | switch | delivered tables):')
    lines += [f"- {m['measure']} | {m['family']} | {m['when'] or '—'} | {', '.join(m['tables']) or 'only used downstream'}"
              + (' | added automatically (a named measure needs it)' if m['added'] else '') for m in measures]
    lines.append(f'Shared steps (the same computation, run once and reused by the rest): {len(shared)} groups' + ('' if shared else ', none'))
    lines += ['- ' + ' = '.join(ids) for ids in shared]
    if any((i.get('type') or '').endswith('_set') for i in (q.get('inputs') or {}).values()):
        lines.append(EXTERNAL)
    return {'measures': measures, 'shared': shared, 'lines': lines}
