"""Describe the fixed loop positions selected by the compiled loop-positions fragment."""
from .importing import ADAPTERS, assembly_differs
from .library.load import operator_of


def _alternatives(dataset, assembly, members, parameters):
    offers = []
    if 'anchor_sets' in parameters:
        for name, record in dataset.external_sets.items():
            kind = record.get('type') or ADAPTERS.get(record.get('adapter'), (None,))[0]
            declared = record.get('declare', {}).get('assembly')
            if kind == 'loop_set' and not assembly_differs(name, declared, assembly):
                offers.append(dict(parameter='anchor_sets', value=[name], assembly=declared))
    if ('registered_positions' in parameters and members and
            all((dataset.samples[s].get('files', {}).get('features') or {}).get('loop') for s in members)):
        offers.append(dict(parameter='registered_positions', value=['enabled']))
    return offers


def fixed_loop_positions(library, dataset, compiled, store):
    from .compiler import input_refs, selected_groups

    params = compiled['params']
    steps = {s['id']: s for s in compiled['steps']}
    assembly = dataset.raw.get('assembly')
    groups = selected_groups(dataset, params)
    rows = []
    for alias, note in compiled['includes'].items():
        if note['include'] != 'loop-positions':
            continue
        step = steps.get(f'{alias}.listed') or steps.get(f'{alias}.positions')
        if not step or step.get('operator') != 'fixed_loops':
            continue
        refs = input_refs(step['in']['sets'])
        condition = params.get('reference_condition')
        row = dict(condition=condition)
        pooled = f'{alias}.pooled.loops'
        if pooled in steps and any(ref in (pooled, pooled + '.loops') for ref in refs):
            caller = steps[pooled]
            operator = operator_of(library, caller)
            method = caller.get('method_route') or caller['params'].get('method')
            label = next(iter(operator.spec.get('named_in_text') or ()), caller['operator'])
            alternatives = _alternatives(dataset, assembly, groups.get(condition, []),
                                         compiled['query'].get('parameters', {}))
            row.update(source='pooled_call', step=pooled, operator=caller['operator'], caller=label,
                       alternatives=alternatives)
            if method:
                row['method'] = method
        elif any(ref in (f'{alias}.reference_registered', f'{alias}.reference_registered.loops') for ref in refs):
            row.update(source='registered_replicates', samples=groups.get(condition, []))
        else:
            ids = [obj for ref in refs for obj in compiled['inputs'].get(ref, [])]
            names = [store.get(obj).get('provenance', {}).get('external_set') for obj in ids]
            if names and all(names):
                row.update(source='registered_set', sets=list(dict.fromkeys(names)))
            else:
                row.update(source='supplied_positions', sets=ids or refs)
        if step['id'].endswith('.listed'):
            row['domain_corners'] = True
        if row not in rows:
            rows.append(row)
    return rows


def position_lines(how):
    lines = []
    for row in how.get('fixed_loop_positions', []):
        condition = row['condition'] or 'reference'
        source = row['source']
        if source in ('pooled_call', 'pooled_dots'):
            caller = row['caller'] if source == 'pooled_call' else 'cooltools dots'
            if method := row.get('method'):
                caller += f' ({method})'
            text = f'{caller} on the pooled {condition} map, because no anchor set was given.'
            offers = [f"{a['parameter']}={a['value']!r}" for a in row['alternatives']]
            if offers:
                text += ' Available alternatives in this dataset: ' + ', '.join(offers) + '.'
            text += (' To use an external file, declare it in external_sets and select its name in anchor_sets. '
                     'See describe(names=["external_sets"]).')
        elif source == 'registered_replicates':
            text = f"the union of the {condition} replicates' registered calls ({', '.join(row['samples'])})."
        else:
            label = 'registered loop set' if source == 'registered_set' else 'supplied positions'
            text = f"{label} {', '.join(row['sets'])}."
        if row.get('domain_corners'):
            text += ' The plan selects the loops at domain corners from this set.'
        lines.append('Fixed loop positions: ' + text)
    return lines
