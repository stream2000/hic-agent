"""Trace a delivered measurement through the objects its jobs actually consumed."""
from collections import defaultdict
from functools import cache


def plan_definitions(compiled, library, *, lowering, named):
    """Name the definition at the output it produces. The executor follows its actual inputs."""
    definitions = defaultdict(list)

    def register(ref, name):
        item = dict(name=name, origin='registered definition', revision=library.version)
        if item not in definitions[ref]:
            definitions[ref].append(item)

    for port in compiled.get('measure_ports', {}).values():
        for ref in port['refs']:
            register(ref, port['measure'])
    if named:
        # Named questions declare which outputs establish each measure. A subset may omit some.
        left_out = {row['measure'] for row in compiled.get('left_out_measures', ())}
        for measure, names in lowering.query.get('measure_outputs', {}).items():
            if measure in left_out:
                continue
            for name in names:
                if output := compiled.get('outputs', {}).get(name):
                    register(output['from'], measure)
    for step in compiled.get('steps', ()):
        if 'defines' not in step:
            continue
        sid = step['id']
        scope = compiled['labels'][sid]['scope']
        authored = '.'.join([*scope, sid.rsplit('.', 1)[-1]])
        candidate = lowering.candidates.get(authored)
        item = dict(name=step['defines'], origin='workspace candidate' if candidate else 'new script',
                    revision=candidate['revision'] if candidate else step['version'],
                    method=step.get('method', {}), inputs=step.get('in', {}))
        if candidate:
            item['defined_by'] = candidate['origin']
        for name in step['spec']['outputs']:
            definitions[sid + '.' + name].append(item)
    # A workspace operator (register_operator) is unreviewed code like a new script: its outputs name it, so the run
    # page says what rests on it and the card does not credit them to a registered measure upstream (gap-fill 11-21).
    registered = getattr(library, 'registered_operators', None) or {}
    images = getattr(library, 'image_records', {})
    for step in compiled.get('steps', ()):
        if 'spec' not in step:
            continue
        items = []
        if (name := step.get('operator')) in registered:
            items.append(dict(name=name, origin='workspace operator', revision=registered[name]))
        spec = step['spec']
        for name in dict.fromkeys((spec.get('environment'), (spec.get('container') or {}).get('image'))):
            if (record := images.get(name, {})).get('workspace'):
                revision = 'sha256:' + record['sha256'].removeprefix('sha256:')
                items.append(dict(name=name, origin='workspace image', revision=revision))
        for output in spec['outputs']:
            for item in items:
                if item not in definitions[step['id'] + '.' + output]:
                    definitions[step['id'] + '.' + output].append(item)
    return dict(definitions)


def trace_outputs(receipt, compiled, bindings, store):
    """Use this invocation's input edges on a cache hit. For provided objects use their producing receipt."""
    definitions = receipt.get('definitions', {})
    if not definitions and not receipt.get('call', {}).get('provide'):
        return
    own = defaultdict(list)
    for ref, items in definitions.items():
        for oid in bindings.get(ref, ()):
            own[oid].extend(items)
    inputs = {oid: [p for group in row['inputs'].values() for p in group]
              for row in receipt['steps'] if row['status'] == 'completed' for oid in row['outputs']}

    @cache
    def earlier(run):
        return store.read_receipt(run).get('object_basis', {})

    @cache
    def basis(oid):
        items = list(own.get(oid, ()))
        if oid in inputs:
            for parent in inputs[oid]:
                items.extend(basis(parent))
        else:
            origin = store.get(oid).get('provenance', {})
            run = origin.get('run')
            if run and run != receipt['run_id'] and (store.root / 'runs' / run / 'receipt.json').is_file():
                items.extend(earlier(run).get(oid, ()))
        return list({(i['name'], i['origin'], i['revision']): i for i in items}.values())

    receipt['object_basis'] = {oid: items for oid in sorted(inputs.keys() | own.keys()) if (items := basis(oid))}
    for row in receipt['outputs']:
        if 'object_id' in row:
            row['supporting_definitions'] = basis(row['object_id'])
        else:
            ref = compiled['outputs'][row['name']]['from']
            items = (i for oid in bindings[ref] for i in basis(oid))
            row['supporting_definitions'] = list({(i['name'], i['origin'], i['revision']): i for i in items}.values())
