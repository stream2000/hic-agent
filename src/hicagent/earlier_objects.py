"""An earlier run's objects as inputs of a later request in the same workspace (D77), and what an earlier run made
differently from the same sources.

A caller names an earlier object in one form, wherever an input is given:

    {"object": "<object id>"}                 the id the receipt and detail show (bnd-659c9af9a898)
    {"hash": "sha256:<content hash>"}         its content hash (a unique prefix is enough)
    {"run": "<run id>", "output": "<name>"}   the output of that run: a run output name, a step id, a step's
                                              output name (step.output) or the operator name, when one object matches

Keys may be combined (they must then agree) and `type` may be added (the object must be of that type).

- `external_sets={name: reference}`: the name then stands for the object wherever a set name goes (anchor_sets,
  boundary_sets, a flow input's select.external_sets), in compose as in a flow. Only for this call: the name is not
  added to the dataset's sets, so it never becomes a default of a later run (as a declared file would).
- `provide={input: reference}` (or a list of them): a flow or composed input can be given a reference, a plain object id
  or an external set name.

The object must be in this workspace (a fresh workspace has none, so evaluations are unaffected), made by a run, and
its files must still hash to its content hash. It is used as it is: no copy, no import. The receipt records each
one (earlier_objects: the content hash, the producing run and step, that run's plan identity, the inputs that took
it), as a registered file is recorded by its hash; a downstream step's reuse key reads the content hash, not the
run (compiler.reuse_key).

`differences` compares the objects a finished run made or reused with those earlier runs made from the same sources
(the same registered matrices or files at the root of their lineage) by the same operator: the parameters that took
effect along the two lineages and how many positions the two have in common, so a reused or recomputed object never
hides that an earlier run in the workspace did it with other settings (core-set B: 261 vs 259 boundaries)."""
import json
from pathlib import Path

REFERENCE_KEYS = ('object', 'hash', 'run', 'output', 'type')
COORDINATES = (('chrom1', 'start1', 'end1', 'chrom2', 'start2', 'end2'), ('chrom', 'start', 'end'))


def is_reference(value):
    """A caller's reference to an earlier object: a mapping with object, hash or run and nothing a file declaration
    has (path, adapter)."""
    return (isinstance(value, dict) and bool({'object', 'hash', 'run'} & value.keys())
            and value.keys() <= set(REFERENCE_KEYS))


def _objects(store):
    """{object id: identity} of every object the workspace holds."""
    return dict(store.objects())


def _object_root(store, object_id, identity):
    files = identity['content'].get('files') or []
    if identity['content'].get('external') or not files:
        return None
    path = store.resolve(object_id).path
    for _ in Path(files[0]['path']).parts:
        path = path.parent
    return path


def content_problem(store, object_id, identity):
    """None when the object's files still hash to its content hash; else what is wrong."""
    from .plan_freshness import content
    from .schema import sha256_json
    root = _object_root(store, object_id, identity)
    if root is None:
        return 'it has no files of its own in this workspace'
    seen = []
    for record in identity['content']['files']:
        found = content(root / record['path'])
        if found.get('missing'):
            return f"its file {record['path']} is missing"
        digest = 'sha256:' + found['sha256']
        if digest != record['hash']:
            return f"its file {record['path']} no longer matches its recorded hash"
        # an object the engine identified by a content digest (a cooler) records it beside the byte hash
        seen.append((record['path'].removeprefix('data/'), record.get('content', digest)))
    if sha256_json(sorted(seen)) != identity['content']['hash']:
        return 'its files do not give its content hash'
    return None


def _candidates_of_run(store, run, output, identities):
    """Object ids of `run` (made or reused by its steps) that `output` names: a run output name, a step id,
    step.output, an output name of a step or the step's operator; every one of them when output is None."""
    receipt = store.read_receipt(run)
    named = [o['object_id'] for o in receipt.get('outputs') or [] if o.get('object_id')
             and (output is None or o.get('name') == output)]
    if named and output is not None:
        return list(dict.fromkeys(named))
    found = list(named)
    for job in receipt.get('steps') or []:
        for oid in job.get('outputs') or []:
            prov = (identities.get(oid) or {}).get('provenance') or {}
            if output is None or output in (job.get('id'), f"{job.get('id')}.{prov.get('output')}", prov.get('output'),
                                            job.get('operator')):
                found.append(oid)
    return list(dict.fromkeys(found))


def _row(oid, identity):
    prov = identity.get('provenance') or {}
    sample = ((identity.get('facts') or {}).get('sample') or {}).get('value')
    return {'object': oid, 'type': identity.get('type'), 'run': prov.get('run'), 'step': prov.get('step'),
            'output': prov.get('output'), **({'sample': sample} if sample else {})}


def resolve(store, reference, where, identities=None):
    """(record, error): the earlier object a reference names, with what the receipt records of it."""
    identities = identities if identities is not None else _objects(store)
    if not is_reference(reference):
        return None, {'where': where, 'what': 'not a reference to an earlier object', 'got': reference,
                      'hint': 'give {"object": "<object id>"}, {"hash": "sha256:..."} or {"run": "<run id>", "output": "<name>"} '
                              '(keys may be combined; "type" may be added).'}
    if any(not isinstance(reference.get(k), (str, type(None))) for k in REFERENCE_KEYS):
        return None, {'where': where, 'what': 'not a reference to an earlier object', 'got': reference,
                      'hint': 'each of object, hash, run, output and type is one string.'}
    refuse = lambda what, **more: (None, {'where': where, 'what': what, 'got': reference, **more})
    oid = reference.get('object')
    if oid is not None and oid not in identities:
        return refuse('no such object in this workspace',
                      hint='an earlier run\'s object can be used only in the workspace that holds it (a fresh workspace '
                           'has none); its id and content hash are in the earlier run\'s receipt and '
                           'detail(run_id=..., section="steps").')
    found = [oid] if oid is not None else list(identities)
    if reference.get('run'):
        if not ({'object', 'hash', 'output'} & reference.keys()):
            return refuse('a run needs the output it made',
                          hint='give {"run": ..., "output": "<run output name, step id or step.output>"}, or the object id.')
        try:
            of_run = set(_candidates_of_run(store, reference['run'], reference.get('output'), identities))
        except FileNotFoundError:
            return refuse('no such run in this workspace',
                          hint='an earlier run\'s object can be used only in the workspace that ran it.')
        kept = [i for i in found if i in of_run]
        if not kept:
            if oid is not None:
                prov = identities[oid].get('provenance') or {}
                return refuse('the object is not that output of that run', object=oid, its_run=prov.get('run'),
                              its_step=prov.get('step'), its_output=prov.get('output'))
            outputs = [o['name'] for o in store.read_receipt(reference['run']).get('outputs') or [] if o.get('object_id')]
            return refuse('the run made no object of that output name', run_outputs=outputs[:40],
                          hint='a run output name, a step id or step.output (detail(run_id=..., section="steps") lists them).')
        found = kept
    if reference.get('hash'):
        digest = reference['hash'].removeprefix('sha256:')
        if len(digest) < 12:
            return refuse('a content hash needs at least 12 hex characters', hint='the content hash is in the receipt.')
        kept = [i for i in found if identities[i]['content']['hash'].startswith('sha256:' + digest)]
        if not kept:
            if len(found) == 1 and (oid is not None or reference.get('run')):
                return refuse('the content hash does not match', object=found[0],
                              its_hash=identities[found[0]]['content']['hash'])
            return refuse('no object with that content hash in this workspace',
                          hint='an earlier run\'s object can be used only in the workspace that holds it.')
        found = kept
    if reference.get('type'):
        typed = [i for i in found if identities[i].get('type') == reference['type']]
        if found and not typed:
            return None, {'where': where, 'what': 'wrong object type', 'got': identities[found[0]].get('type'),
                          'expected': reference['type'], 'object': found[0]}
        found = typed
    if not found:
        return refuse('no such object in this workspace')
    if len(found) > 1:
        return None, {'where': where, 'what': 'the reference names several objects', 'got': reference,
                      # a page of them to choose from (a bare hash prefix can match every object); n_candidates says how many
                      'candidates': [_row(i, identities[i]) for i in found[:20]], 'n_candidates': len(found),
                      'hint': 'give the object id of the one meant ({"object": "<id>"}).'}
    oid = found[0]
    identity = identities[oid]
    prov = identity.get('provenance') or {}
    if not prov.get('run'):
        return None, {'where': where, 'what': 'not an object an earlier run made', 'got': oid,
                      'hint': 'registered data is selected as usual (samples, conditions or a registered set name).'}
    problem = content_problem(store, oid, identity)
    if problem:
        return None, {'where': where, 'what': 'the earlier object\'s content changed', 'got': oid, 'detail': problem}
    try:
        plan = store.read_receipt(prov['run']).get('plan_identity')
    except FileNotFoundError:
        plan = None
    record = {**_row(oid, identity), 'hash': identity['content']['hash'], 'plan_identity': plan,
              'query': prov.get('query'), 'operator': prov.get('operator'), 'rows': _rows(store, oid)}
    return record, None


def resolve_call(store, provide, external_sets, registered=()):
    """Collect provide entries as (name, is_resolved_object_id) and split earlier aliases from file declarations."""
    identities = None
    records, errors, ids, named, files = [], [], {}, {}, {}

    def one(value, where):
        nonlocal identities
        if identities is None:
            identities = _objects(store)
        record, error = resolve(store, value, where, identities)
        if error:
            errors.append(error)
            return None
        records.append(record)
        return record['object']

    set_names = set(registered) | (external_sets or {}).keys()
    for slot, value in (provide or {}).items():
        values = value if isinstance(value, list) else [value]
        out = []
        for i, item in enumerate(values):
            where = f'provide.{slot}' + (f'[{i}]' if isinstance(value, list) else '')
            if is_reference(item):
                oid = one(item, where)
                if oid:
                    out.append((oid, True))
            elif isinstance(item, str):
                out.append((item, False))
                if item in set_names:
                    continue
                try:
                    identity = store.get(item)
                except FileNotFoundError:
                    continue
                if (identity.get('provenance') or {}).get('run'):
                    one({'object': item}, where)
            else:
                errors.append(_provide_error(slot, where, 'unsupported input binding', item))
        ids[slot] = out
    for name, declaration in (external_sets or {}).items():
        if is_reference(declaration) and name in registered:
            errors.append({'where': f'external_sets.{name}', 'what': 'a set of that name is registered', 'got': name,
                           'hint': 'give the earlier object another name (the registered set keeps its name).'})
        elif is_reference(declaration):
            oid = one(declaration, f'external_sets.{name}')
            if oid:
                named[name] = oid
                records[-1]['name'] = name
        else:
            files[name] = declaration
    return ids, named, files, records, errors


def _provide_error(slot, where, what, got):
    return {'where': where, 'what': what, 'got': got,
            'hint': 'Give a registered or same-call declared external set name, an object ID, an earlier-object '
                    'reference (object, hash, or run and output), or a list of those. '
                    f'For example, provide={{{slot!r}: "my_set"}}.'}


def bind_provided_sets(dataset, store, provided, earlier, imported, declarations):
    """Resolve set names to object IDs after the preview has imported the call's file declarations."""
    sets = {**earlier, **{item['name']: item['object_id'] for item in imported}}
    bound, errors = {}, []
    for slot, items in provided.items():
        bound[slot] = []
        where = f'provide.{slot}'
        for item, resolved in items:
            if resolved:
                oid = item
            elif item in sets:
                oid = sets[item]
            elif item in declarations:
                continue  # a failed declaration already has a compile error
            elif item in dataset.external_sets:
                try:
                    oid = sets[item] = dataset.external(item, store)
                except (KeyError, OSError, ValueError) as exc:
                    errors.append({'where': where, 'what': f'could not read external set {item!r}: {exc}'})
                    continue
            else:
                try:
                    store.get(item)
                except FileNotFoundError:
                    errors.append(_provide_error(slot, where, 'unknown external set or object ID', item))
                    continue
                oid = item
            bound[slot].append(oid)
    return bound, errors


def provided_ids(store, provide, set_names):
    """Resolve existing object bindings for the pre-compile freshness check."""
    out = {}
    for slot, value in (provide or {}).items():
        values = value if isinstance(value, list) else [value]
        ids = []
        for item in values:
            if is_reference(item):
                record, _ = resolve(store, item, f'provide.{slot}')
                if record:
                    ids.append(record['object'])
            elif isinstance(item, str) and item not in set_names:
                try:
                    store.get(item)
                except FileNotFoundError:
                    continue  # compilation reports unknown strings or resolves declarations
                ids.append(item)
        out[slot] = ids
    return out


def inputs_taking(records, compiled):
    """Each record with the plan inputs that took its object."""
    by_object = {}
    for slot, ids in (compiled.get('inputs') or {}).items():
        for oid in ids:
            by_object.setdefault(oid, []).append(slot)
    out, seen = [], set()
    for record in records:
        if record['object'] in seen and 'name' not in record:
            continue
        seen.add(record['object'])
        out.append({**record, 'inputs': by_object.get(record['object'], [])})
    return out


# ------------------------------------------------------------------ the same sources, other settings

def _table(store, oid):
    """The object's primary table when it is a readable parquet file, else None (an earlier object's file may be gone
    or unreadable: then there is nothing to count or compare, which is no failure of this run)."""
    import pyarrow.parquet as pq
    try:
        path = store.resolve(oid).path
        return pq.ParquetFile(path) if path.suffix == '.parquet' and path.is_file() else None
    except (OSError, ValueError, KeyError, IndexError):   # pyarrow's errors are OSError or ValueError subclasses
        return None


def _rows(store, oid):
    """Rows of the object's primary table (a parquet file), None for other files."""
    table = _table(store, oid)
    return table.metadata.num_rows if table is not None else None


POSITION_ROWS = 500_000   # positions are compared up to this many rows a side (boundaries, loops, peaks, bins of a track)


def _positions(store, oid):
    """(coordinate columns, set of coordinate tuples), or None: no coordinate table, unreadable, or too long."""
    table = _table(store, oid)
    if table is None or table.metadata.num_rows > POSITION_ROWS:
        return None
    names = set(table.schema_arrow.names)
    columns = next((list(c) for c in COORDINATES if set(c) <= names), None)
    if not columns:
        return None
    try:
        frame = table.read(columns=columns).to_pandas()
    except (OSError, ValueError):
        return None
    return columns, set(map(tuple, frame.astype(str).itertuples(index=False, name=None)))


def _positional(store, oid, identity):
    """Compared are sets of positions and tracks (boundaries, loops, peaks, a position set, an insulation track): an
    object whose primary table has coordinates. A measure's table is not: tables of unrelated measures share a type
    and an operator (pair_contrast), so another table there is not "the same thing made with other settings"."""
    if identity is None or identity.get('type') == 'metric_table':
        return False
    table = _table(store, oid)
    return table is not None and any(set(c) <= set(table.schema_arrow.names) for c in COORDINATES)


# parameters that only say which sample or condition the step was for (its lineage roots already say that)
_OUTPUT_FACTS = ('sample', 'condition', 'replicate')


def _settings(identity):
    """The parameters that took effect in the step that made the object: its params with the values the operator
    used instead (effective_params, e.g. balancing inherited from like), without those that had no effect
    (unused_params) and those that only name the sample or condition it was for."""
    prov = identity.get('provenance') or {}
    stats = prov.get('stats') or {}
    unused = stats.get('unused_params') or {}
    out = {k: v for k, v in (prov.get('params') or {}).items() if k not in unused}
    out.update({k: v for k, v in (stats.get('effective_params') or {}).items() if k not in unused})
    return {k: v for k, v in out.items() if k not in _OUTPUT_FACTS}


def _norm(value):
    """A value as compared: 5.0 is 5, and a one-value list is that value (insulation's window [200000] is the
    200000 call_boundaries is given)."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, list):
        return _norm(value[0]) if len(value) == 1 else [_norm(v) for v in value]
    if isinstance(value, dict):
        return {k: _norm(v) for k, v in value.items()}
    return value


class _Lineage:
    def __init__(self, identities):
        self.identities, self.memo = identities, {}

    def __call__(self, oid):
        """(steps {object id: (operator, settings)}, roots): what made the object, back to objects no run made."""
        if oid in self.memo:
            return self.memo[oid]
        identity = self.identities.get(oid)
        prov = (identity or {}).get('provenance') or {}
        if identity is None or not prov.get('run'):
            self.memo[oid] = ({}, frozenset([oid]))
            return self.memo[oid]
        self.memo[oid] = ({}, frozenset())       # a cycle cannot occur; guards a damaged store
        steps, roots = {oid: (prov.get('operator'), _settings(identity))}, set()
        for ids in (prov.get('inputs') or {}).values():
            for parent in ids:
                more, top = self(parent)
                steps.update(more)
                roots |= top
        self.memo[oid] = (steps, frozenset(roots))
        return self.memo[oid]


def _compare(now, earlier):
    """Parameters that differ between two lineages ({param, earlier, now}: value (operators) each), and operators
    only one of them ran."""
    def by_name(steps, keep=None):
        out = {}
        for operator, settings in steps.values():
            if keep is not None and operator not in keep:
                continue
            for name, value in settings.items():
                out.setdefault(name, {}).setdefault(json.dumps(_norm(value), sort_keys=True, default=str), set()).add(operator)
        return out
    ops_a = {op for op, _ in earlier.values()}
    ops_b = {op for op, _ in now.values()}
    a, b = by_name(earlier), by_name(now)
    sa, sb = by_name(earlier, ops_a & ops_b), by_name(now, ops_a & ops_b)
    # the values a side holds on the steps both ran; only where it holds none there, those of its own extra steps
    # (a step one side alone ran is named as such; its values are not a difference of the steps both ran)
    held = lambda n, shared, every: set(shared[n]) if n in shared else set(every[n])
    show = lambda values: [{'value': json.loads(v), 'operators': sorted(map(str, ops))} for v, ops in sorted(values.items())]
    params = [{'param': n, 'earlier': show(a[n]), 'now': show(b[n])}
              for n in sorted(a.keys() & b.keys()) if held(n, sa, a) != held(n, sb, b)]
    if not params and ops_a == ops_b:
        # nothing else differs: a parameter one side set on a step both ran (the other left it to the default, or
        # it had no effect there) is then what differs; with another difference it only follows from it
        params = [{'param': n, 'earlier': show(sa.get(n, {})), 'now': show(sb.get(n, {}))}
                  for n in sorted(sa.keys() ^ sb.keys())]
    return params, sorted(map(str, ops_a - ops_b)), sorted(map(str, ops_b - ops_a))


def differences(receipt, store):
    """For each set of positions or track (_positional) this run made or reused whose kind (type, operator, output) an
    earlier run in the workspace also made from the same sources, with other content: the parameters that differ
    along the two lineages, the steps only one ran, the rows of each and their positions in common. Only the most
    downstream such objects of the run are named (the boundaries, not also the insulation track they were called on)."""
    ours = set()
    for job in receipt.get('steps') or []:
        if job.get('status') not in (None, 'completed'):
            continue
        ours.update(job.get('outputs') or [])
        for ids in (job.get('inputs') or {}).values():
            ours.update(ids)
    made = [oid for job in receipt.get('steps') or [] if job.get('status') in (None, 'completed')
            for oid in job.get('outputs') or []]
    if not made:
        return []
    identities = _objects(store)
    made = [oid for oid in dict.fromkeys(made) if _positional(store, oid, identities.get(oid))]
    lineage = _Lineage(identities)
    kind = lambda identity: (identity.get('type'), (identity.get('provenance') or {}).get('operator'),
                             (identity.get('provenance') or {}).get('output'))
    pool = {}
    for oid, identity in identities.items():
        if oid not in ours and (identity.get('provenance') or {}).get('run') not in (None, receipt.get('run_id')):
            pool.setdefault(kind(identity), []).append(oid)
    found = {}
    for oid in made:
        identity = identities[oid]
        steps, roots = lineage(oid)
        others = [o for o in pool.get(kind(identity), []) if lineage(o)[1] == roots]
        if others:
            found[oid] = others
    upstream = set()
    for oid in found:
        upstream |= set(lineage(oid)[0]) - {oid}
    out = []
    for oid, others in found.items():
        if oid in upstream:
            continue
        steps = lineage(oid)[0]
        by_run = {}
        for other in others:
            by_run.setdefault(identities[other]['provenance']['run'], []).append(other)
        # the latest earlier run whose closest object of this kind was made with other settings (a run that made one
        # with the same settings - another window of the same operator aside - made this one, not something else)
        for run in sorted(by_run, reverse=True):
            compared = [(other, _compare(steps, lineage(other)[0])) for other in by_run[run]]
            same = identities[oid]['content']['hash']
            if any(not any(c) or identities[other]['content']['hash'] == same for other, c in compared):
                continue   # that run made this one: with the same settings, or the same content
            other, (params, only_earlier, only_now) = min(compared, key=lambda oc: sum(map(len, oc[1])))
            prov = identities[other]['provenance']
            row = {'object': oid, 'type': identities[oid].get('type'), 'operator': identities[oid]['provenance'].get('operator'),
                   'output': identities[oid]['provenance'].get('output'), 'rows': _rows(store, oid),
                   'earlier': {'object': other, 'run': run, 'query': prov.get('query'), 'step': prov.get('step'),
                               'rows': _rows(store, other)},
                   'params': params, 'only_earlier': only_earlier, 'only_now': only_now}
            mine, theirs = _positions(store, oid), _positions(store, other)
            if mine and theirs and mine[0] == theirs[0]:
                row['identical_positions'] = len(mine[1] & theirs[1])
            out.append(row)
            break
    return out
