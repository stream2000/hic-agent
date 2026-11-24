"""Workspace candidate measures: a named flow script kept as a reusable definition.

A flow step `{id, script, defines: <name>, in, inputs, outputs, method, params}` whose jobs completed is published
(publish) as an immutable revision under <workspace>/local/measure-revisions/<digest>/:
  measure.json  the definition; digest = sha256_json(measure.json), so the same definition is the same revision
  script.py     the confirmed executable the run dispatched, its local helpers embedded (confirmed_sources)
  origin.json   the defining run and step, written once with the revision and not part of the digest
and named by <workspace>/local/measures/<name>.yaml ({revision: <digest>}).

measure.json: {format, name, method, script, script_version, environment?, environment_identity?, inputs, outputs, script_parameters (the step's own
`parameters:` declarations), parameters ({key: {type, default}}: the step's `$`-bound values, adjustable, default
the value of the defining run), params (the step's literal values), upstream ({alias: {measure, revision? | identity?,
params?, bind?}}: the named measures the script read, their aliases canonical, `$` values resolved; a registered one
pinned by definition_identity (definition, fragments, operators, checks, the defining run's references), a candidate by its revision), check_versions (the checks the script step runs),
asset_imports (the asset modules its executable carries), in ({slot:
"<alias>.<port>" or {free: <type>}}: a free slot read a caller-supplied object and asks for a binding)}.

A later request names a candidate like a registered measure, {include: {measure: <name>, revision?}, as: x,
bind?, params?, when?} in a flow or compose(measures=[...]). expand_candidates() writes each such include as the includes of
its upstream measures (aliases x__<alias>) and its script step (id x, defines: <name>), so measure lowering and the
compiler see an ordinary flow; it returns the candidates the plan uses by step path.

Scope: `defines:` goes on a top-level script step of a flow that runs once (no for_each, not inside a block), with
typed inputs and outputs and method.does and method.reference.source; the name is one word (NAME). It is published
when its one job completed with every declared output. A changed definition under a taken name is published only
with `replaces: <current revision>` on the step. A name the pinned set registers is refused, in `defines:` and,
once the set registers a candidate's name later, in its includes."""
import re
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path

import yaml

from .confirmed_sources import asset_imports, changed_asset_import
from .library.load import bind_environment
from .library.registration import _locked, install_bundle
from .schema import sha256_bytes, sha256_json
from .workspace.store import write_text
from .value_expansion import available_name, included_name, replace_parameters, slot_kinds, walk_steps


NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_-]*')
REVISION = re.compile(r'(sha256:)?[0-9a-f]{64}')


def _local(library):
    return Path(library.local) if library.local else None


def names(library):
    """{candidate name: revision digest} of the workspace layer ({} without one)."""
    local = _local(library)
    if local is None or not (local / 'measures').is_dir():
        return {}
    return {p.stem: yaml.safe_load(p.read_text())['revision'] for p in sorted((local / 'measures').glob('*.yaml'))}


def registered(library):
    """The measure names the pinned set registers (a candidate never takes one)."""
    from .compiler import measure_registry
    from .catalog import set_names
    return (set(library.queries) | set(library.operators) | set(library.types) | set(library.checks)
            | set(measure_registry(library)) | set(set_names(library)))


def load(library, name, revision=None):
    """(definition, bundle directory, 'sha256:<digest>') of a candidate at its current or the given revision; a
    bundle whose definition or executable is not the one that revision names is refused."""
    if revision and not REVISION.fullmatch(revision):
        raise ValueError(f'{name}: revision {revision!r} is not a sha256 revision (describe(names=[{name!r}]) gives it)')
    digest = revision.removeprefix('sha256:') if revision else names(library)[name]
    root = _local(library) / 'measure-revisions' / digest
    doc = json.loads((root / 'measure.json').read_text())
    if (sha256_json(doc) != 'sha256:' + digest or doc['name'] != name
            or sha256_bytes((root / doc['script']).read_bytes()) != doc['script_version']):
        raise ValueError(f'workspace candidate {name} revision sha256:{digest} changed on disk ({root}); '
                         'define it again from its flow')
    return doc, root, 'sha256:' + digest


def origin(library, revision):
    root = _local(library) / 'measure-revisions' / revision.removeprefix('sha256:')
    return json.loads((root / 'origin.json').read_text())


def _check_versions(library, spec):
    """{'check <name>': version} of the checks a step with this spec runs: its own `checks:` and the combine
    checks of its input types (narrowed by its `combine_checks:`); None for a check the set no longer has."""
    names = {c['check'] for c in spec.get('checks') or () if isinstance(c, dict)}
    kinds = {k for item in (spec.get('inputs') or {}).values()
             for k in slot_kinds(item['type'] if isinstance(item, dict) else item)}
    combine = {n for k in kinds for n in library.types.get(k, {}).get('combine_checks', [])}
    if 'combine_checks' in spec:
        combine &= set(spec['combine_checks'])
    return {f'check {n}': getattr(library.checks.get(n), 'version', None) for n in sorted(names | combine)}


def definition_identity(library, measure, bind=(), assemblies=()):
    """{part: digest} of what a registered measure computes, so a candidate built on it pins only that: the definition
    the set's composer writes for it (with these slots bound by the caller), every fragment it includes, the
    operators its steps run (an operator's version covers its code, its helpers and its registered image), the
    checks those steps run and the registered references of these assemblies (the defining run's; every job's reuse
    key holds their content). The combine checks are those of each operator's declared input types: compile runs
    those of the producers' output types, which are always among the declared ones. An edit anywhere else in the set,
    including another assembly's reference, leaves it unchanged."""
    from .planner.compose import compose
    request = {'name': '_definition', 'question': measure, 'measures': [measure], **({'bind': sorted(bind)} if bind else {})}
    result = compose(library, request)
    if result['problems']:
        return {f'measure {measure}': None}
    fragment = result['query']
    identity = {f'measure {measure}': sha256_json({k: v for k, v in fragment.items() if k not in ('name', 'question')})}

    def walk(steps):
        for step in walk_steps(steps):
            if 'operator' in step:
                operator = library.operators.get(step['operator'])
                identity[f"operator {step['operator']}"] = getattr(operator, 'version', None)
                identity.update(_check_versions(library, {**(operator.spec if operator else {}), **step}))
            elif isinstance(step.get('include'), str) and f"fragment {step['include']}" not in identity:
                included = library.queries.get(step['include'])
                identity[f"fragment {step['include']}"] = sha256_json(included) if included else None
                walk(included['steps'] if included else ())
            elif nested := included_name(step, 'measure'):
                identity.update(definition_identity(library, nested, (step.get('bind') or {}).keys(), assemblies))
    walk(fragment['steps'])
    for assembly in assemblies:
        record = library.references.get(assembly)
        identity[f'reference {assembly}'] = sha256_json(record['content']) if record else None
    return identity


def _assemblies(identity):
    return sorted(part.removeprefix('reference ') for part in identity if part.startswith('reference '))


def _changed(pinned, current):
    return next((part for part in sorted(pinned.keys() | current.keys()) if pinned.get(part) != current.get(part)), None)


def _changed_dependencies(library, doc):
    if doc.get('format') != 3:
        return f"{doc['name']}: this revision predates dependency pinning by definition. Run its defining flow again."
    if changed := changed_asset_import(library.root, doc.get('asset_imports', {})):
        return f"{doc['name']}: imported asset helper {changed} changed since the defining run"
    if changed := _changed(doc['check_versions'], _check_versions(library, doc)):
        return f"{doc['name']}: {changed} changed since the defining run"
    for entry in doc['upstream'].values():
        if 'revision' not in entry and (changed := _changed(entry['identity'], definition_identity(
                library, entry['measure'], (entry.get('bind') or {}).keys(), _assemblies(entry['identity'])))):
            return f"{doc['name']}: registered upstream {entry['measure']}: {changed} changed since the defining run"


def expand_candidates(library, query):
    """(query, candidates): the query with each candidate include written out, and {step path: {name, revision,
    bundle, origin}} for the candidate script steps it wrote. A `defines:` naming a registered measure is refused.
    A query without measure includes or `defines:` is returned as it is, nothing read."""
    from .compiler import input_refs, map_binding

    steps = list(walk_steps(query.get('steps', ())))
    if any('defines' in s for s in steps):
        _check_defines(library, query['steps'], steps)
    local = names(library) if any(included_name(s, 'measure') for s in steps) else {}
    used = {included_name(s, 'measure') for s in steps} & local.keys()
    if not used:
        return query, {}
    reserved = registered(library)
    query = deepcopy(query)
    parameters = query.setdefault('parameters', {})
    inputs = query.setdefault('inputs', {})
    candidates = {}

    def emit(step, path):
        include, alias = step['include'], step['as']
        name = include['measure']
        doc, root, revision = load(library, name, include.get('revision'))
        if name in reserved:
            raise ValueError(f"{name}: a registered name of {library.name} conflicts with this workspace candidate")
        if changed := _changed_dependencies(library, doc):
            raise ValueError(changed)
        if 'environment' in doc and bind_environment(library, name, dict(doc)) != doc['environment_identity']:
            raise ValueError(f"{name}: the registered image for {doc['environment']} changed since this revision")
        given, bind = step.get('params') or {}, step.get('bind') or {}
        unknown = sorted(given.keys() - doc['parameters'].keys()) + sorted(bind.keys() - doc['in'].keys())
        if unknown:
            raise ValueError(f"steps.{alias}: {name} has no parameter or slot {', '.join(unknown)} "
                             f"(parameters: {', '.join(doc['parameters']) or 'none'}; slots: {', '.join(doc['in'])})")
        prefix = lambda ref: f'{alias}__{ref}'
        incoming, needed = {}, []
        for slot, binding in doc['in'].items():
            if slot in bind:
                incoming[slot] = bind[slot]
            elif isinstance(binding, dict) and 'free' in binding:
                # a caller-supplied object of the defining run: this request binds it (bind or provide)
                slot_input = available_name(f'{alias}_{slot}', inputs)
                inputs[slot_input] = {'type': binding['free']}
                incoming[slot] = slot_input
            else:
                incoming[slot] = map_binding(binding, prefix)
                needed += [r.split('.')[0] for r in input_refs(binding)]
        used = set()
        while needed:   # the upstream measures the bound slots read, and what those read
            upstream = needed.pop()
            if upstream not in used:
                used.add(upstream)
                needed += [r.split('.')[0] for v in (doc['upstream'][upstream].get('bind') or {}).values()
                           for r in input_refs(v)]
        out = []
        for upstream, entry in doc['upstream'].items():
            if upstream not in used:
                continue
            emitted = {'include': {'measure': entry['measure'], **({'revision': entry['revision']} if 'revision' in entry else {})},
                       'as': prefix(upstream)}
            if entry.get('params'):
                emitted['params'] = entry['params']
            if entry.get('bind'):
                emitted['bind'] = {k: map_binding(v, prefix) for k, v in entry['bind'].items()}
            if 'when' in step:
                emitted['when'] = step['when']
            out.append(emitted)
        params = dict(doc['params'])
        for key, spec in doc['parameters'].items():
            if key in given:
                params[key] = given[key]
            else:
                outer = key if key not in parameters else available_name(f'{alias}_{key}', parameters)
                parameters[outer] = {**spec, 'dataset_default': False}
                params[key] = '$' + outer
        script = {'id': alias, 'script': str(root / doc['script']), 'defines': name, 'in': incoming,
                  'inputs': doc['inputs'], 'outputs': doc['outputs'], 'params': params, 'method': doc['method'],
                  **{k: doc[k] for k in ('environment', 'checks', 'combine_checks') if k in doc},
                  **({'parameters': doc['script_parameters']} if doc.get('script_parameters') else {}),
                  **({'reads_facts': doc['reads_facts']} if doc.get('reads_facts') else {}),
                  **({'when': step['when']} if 'when' in step else {})}
        out.append(script)
        candidates['.'.join((*path, alias))] = {'name': name, 'revision': revision, 'bundle': str(root),
                                                'origin': {k: v for k, v in origin(library, revision).items()
                                                           if k in ('run_id', 'step')}}
        return out

    def rewrite(steps, path=()):
        result = []
        for step in steps:
            if included_name(step, 'measure') in local:
                result += emit(step, path)
                continue
            if 'steps' in step:
                step = {**step, 'steps': rewrite(step['steps'], (*path, step['id']))}
            result.append(step)
        return result

    # an emitted upstream can itself be a candidate: write out until none is left
    while any(included_name(s, 'measure') in local for s in walk_steps(query['steps'])):
        query['steps'] = rewrite(query['steps'])
    return query, candidates


def _check_defines(library, top, steps):
    """Every `defines:` step is in the scope the module docstring states; one error lists them all."""
    problems, seen = [], set()
    for step in steps:
        if 'defines' not in step:
            continue
        name, where = step['defines'], f"steps.{step.get('id')}.defines"
        if not isinstance(name, str) or not NAME.fullmatch(name):
            problems.append(f'{where} {name!r}: use one name (letters, digits, _ and -)')
            continue
        method = step.get('method') if isinstance(step.get('method'), dict) else {}
        reference = method.get('reference') if isinstance(method.get('reference'), dict) else {}
        typed = lambda slots: isinstance(slots, dict) and all(
            isinstance(v, str) or isinstance(v, dict) and 'type' in v for v in slots.values())
        rules = [(name not in seen, 'is defined once in the flow'),
                 (any(s is step for s in top), 'is on a top-level step, not inside a block'),
                 ('script' in step and 'for_each' not in step,
                  'is a script step that runs once (no for_each: the script loops over its inputs itself)'),
                 (typed(step.get('inputs')) and typed(step.get('outputs')) and step.get('outputs'),
                  'declares typed inputs and outputs'),
                 (method.get('does') and reference.get('source'), 'gives method.does and method.reference.source')]
        problems += [f'{where} {name!r}: needs a step that {rule}'.replace('a step that is a script step', 'a script step')
                     for ok, rule in rules if not ok]
        seen.add(name)
    taken = seen & registered(library)
    problems += [f'defines {n!r}: a registered name of {library.name}; a workspace script defines a measure '
                 'under a name of its own' for n in sorted(taken)]
    if problems:
        raise ValueError('; '.join(problems))


def _definition(library, written, plan, step, compiled, revisions, candidates, executable, assemblies):
    """The measure.json of a completed `defines:` step, its upstream traced through the flow as written."""
    from .compiler import input_refs, map_binding
    values = plan.get('params', {})
    steps = {(s['as'] if 'include' in s else s.get('id')): s for s in written['steps']}
    upstream, aliases = {}, {}

    def trace(alias):
        if alias not in aliases:
            source = steps[alias]
            measure = included_name(source, 'measure') or source['defines']
            aliases[alias] = canonical = available_name(measure, upstream)
            entry = upstream[canonical] = {'measure': measure}
            if alias in revisions:          # a script of this flow published just now
                entry['revision'] = revisions[alias]
            elif alias in candidates:       # a candidate this run used
                entry['revision'] = candidates[alias]['revision']
            else:
                entry['identity'] = definition_identity(library, measure, (source.get('bind') or {}).keys(), assemblies)
            if source.get('params'):
                entry['params'] = replace_parameters(source['params'], values)
            if source.get('bind'):
                entry['bind'] = {k: map_binding(v, lambda ref: rebind(ref, f'{alias}.bind.{k}'))
                                 for k, v in source['bind'].items()}
        return aliases[alias]

    def rebind(ref, where):
        head, _, port = ref.partition('.')
        source = steps.get(head)
        if source is None or not (included_name(source, 'measure') or head in revisions):
            what = ('a script whose definition was not published' if source is not None and source.get('defines')
                    else 'an unnamed step' if source is not None else 'a caller input')
            raise ValueError(f'{where} reads {ref}, {what}; a candidate reads named measures, or caller inputs '
                             'directly in its own slots' + (
                                 ' (an included measure a candidate builds on reads the caller\'s inputs through '
                                 'its own slots: leave out bind on that include and give the flow the input its '
                                 'describe page names under slots)' if source is None else ''))
        return f'{trace(head)}.{port}'

    incoming = {}
    for slot, binding in (step['in'].items() if isinstance(step['in'], dict) else zip(step['inputs'], step['in'])):
        refs = input_refs(binding)
        if refs and all(r in (written.get('inputs') or {}) for r in refs):
            kind = step['inputs'][slot]
            incoming[slot] = {'free': kind['type'] if isinstance(kind, dict) else kind}
        else:
            incoming[slot] = map_binding(binding, lambda ref: rebind(ref, f"steps.{step['id']}.in.{slot}"))
    free, fixed = {}, {}
    for key, value in (step.get('params') or {}).items():
        if isinstance(value, str) and value.startswith('$'):
            kind = (written.get('parameters') or {}).get(value[1:], {}).get('type')
            free[key] = {**({'type': kind} if kind else {}), 'default': compiled['params'][key]}
        else:
            fixed[key] = value
    spec = dict(compiled['spec'])
    image = bind_environment(library, step['id'], spec)
    own = {k: step[k] for k in ('checks', 'combine_checks') if k in step}
    return {'format': 3, 'asset_imports': asset_imports(executable),
            'check_versions': _check_versions(library, {**own, 'inputs': step['inputs']}),
            'name': step['defines'], 'method': step.get('method') or {},
            'script': 'script.py', 'script_version': compiled['script_closure_version'],
            **({'environment': spec['environment'], 'environment_identity': image} if image is not None else {}),
            'inputs': step['inputs'], 'outputs': step['outputs'],
            **{k: step[k] for k in ('checks', 'combine_checks') if k in step},
            **({'script_parameters': step['parameters']} if step.get('parameters') else {}),
            **({'reads_facts': step['reads_facts']} if step.get('reads_facts') else {}),
            'parameters': free, 'params': fixed, 'upstream': upstream, 'in': incoming}


def _write(local, definition, executable, origin_record, replaces):
    """Publish one revision and point its name at it; same revision: unchanged; another under the name: refused
    unless the step says `replaces: <current revision>`."""
    digest = sha256_json(definition).split(':')[1]
    name, revision = definition['name'], 'sha256:' + digest
    with _locked(local):
        pointers = local / 'measures'
        pointer = pointers / f'{name}.yaml'
        if pointer.exists():
            current = 'sha256:' + yaml.safe_load(pointer.read_text())['revision']
            if current == revision:
                return {'name': name, 'revision': revision, 'published': 'unchanged'}
            if replaces != current:
                return {'name': name, 'revision': revision, 'published': False,
                        'why': f'{name} names another definition ({current}) in this workspace; define a new name, '
                               f'or write replaces: {current} on the step to replace it'}
        target = local / 'measure-revisions' / digest
        if not target.exists():
            install_bundle(target, {'measure.json': json.dumps(definition, sort_keys=True, ensure_ascii=False).encode(),
                                    'script.py': executable, 'origin.json': json.dumps(origin_record, sort_keys=True).encode()})
        write_text(pointer, yaml.safe_dump({'revision': digest}))
    return {'name': name, 'revision': revision, 'published': 'replaced' if replaces else 'new'}


def publish(library, written, plan, receipt, candidates=None, assemblies=()):
    """Publish the flow's `defines:` scripts whose jobs completed (a later step's failure does not undo them);
    returns one row per named script: {name, revision, published: new|unchanged|replaced|False, why?}.
    written: the flow as its author wrote it; plan: the dispatched plan (frozen script paths); candidates: the
    expand_candidates() mapping of this run; assemblies: the run's dataset assemblies, whose references are pinned."""
    local = _local(library)
    compiled = {s['id']: s for s in plan['steps']}
    jobs = {}
    for row in receipt['steps']:
        jobs.setdefault(row['id'], []).append(row)
    rows, revisions = [], {}
    for step in written['steps']:
        if not step.get('defines'):
            continue
        name, done, dispatched = step['defines'], jobs.get(step['id'], []), compiled.get(step['id'])
        # its one job (no for_each: _check_defines) completed and registered every declared output
        if (dispatched is None or len(done) != 1 or done[0]['status'] != 'completed'
                or len(done[0]['outputs']) != len(step['outputs'])):
            rows.append({'name': name, 'published': False, 'why': f"step {step['id']} did not complete"})
            continue
        executable = Path(dispatched['script']).read_bytes()
        try:
            if sha256_bytes(executable) != dispatched['script_closure_version']:
                raise ValueError(f"{name}: frozen executable changed after dispatch")
            definition = _definition(library, written, plan, step, dispatched, revisions, candidates or {}, executable,
                                     assemblies)
        except ValueError as exc:
            rows.append({'name': name, 'published': False, 'why': str(exc)})
            continue
        record = {'run_id': receipt['run_id'], 'step': step['id'],
                  'receipt': f"runs/{receipt['run_id']}/receipt.json",
                  'flow': {'path': (receipt.get('call') or {}).get('flow'), 'sha256': sha256_json(written)},
                  'library': {'name': library.name, 'release': library.release, 'version': library.version,
                              'commit': library.commit, 'manifest_sha256': library.manifest_sha256},
                  'execution': dispatched.get('execution'),
                  'executable_sha256': sha256_bytes(executable),
                  'upstream_revisions': {k: v['revision'] for k, v in definition['upstream'].items() if 'revision' in v},
                  'published': datetime.now(timezone.utc).isoformat()}
        row = _write(local, definition, executable, record, step.get('replaces'))
        if row['published']:
            revisions[step['id']] = row['revision']
        rows.append(row)
    return rows


def _ports(doc):
    return {port: spec['type'] if isinstance(spec, dict) else spec for port, spec in doc['outputs'].items()}


def page(library, name):
    """describe(names=[candidate]): its definition, basis, slots, ports and defining run."""
    doc, root, revision = load(library, name)
    made = origin(library, revision)
    shadowed = name in registered(library)
    return {**({'conflict': changed} if (changed := _changed_dependencies(library, doc)) else {}),
            **({'conflict': f'{library.name} now registers {name}; this candidate cannot be included '
                            'until it is defined again under a name of its own'} if shadowed else {}),
            'name': name, 'kind': 'measure', 'basis': 'workspace candidate', 'revision': revision,
            'review': 'not reviewed: a workspace script; repeating it leaves its review status unchanged',
            'method': doc['method'],
            **({'environment': doc['environment'], 'environment_identity': doc['environment_identity']}
               if 'environment' in doc else {}),
            'slots': {slot: ({'type': b['free'], 'binding': 'free: bind it or provide an object'}
                             if isinstance(b, dict) and 'free' in b else {'default': b}) for slot, b in doc['in'].items()},
            'ports': _ports(doc), 'parameters': doc['parameters'], 'fixed': doc['params'],
            'upstream': doc['upstream'],
            'defined_by': {k: made[k] for k in ('run_id', 'step', 'flow', 'library', 'published')},
            'bundle': str(root),
            'include': {'include': {'measure': name}, 'as': name,
                        **({'bind': {s: '<earlier output>' for s in doc['in']}} if doc['in'] else {})}}


def catalog_lines(library):
    """The catalog's section for the workspace candidates ('' without any)."""
    lines = []
    for name in names(library):
        doc = load(library, name)[0]
        does = (doc['method'] or {}).get('does', '')
        ports = ', '.join(f'{p} ({t})' for p, t in _ports(doc).items())
        lines.append(f'- {name} | workspace candidate | {does} | ports: {ports}')
    if not lines:
        return ''
    return ('Workspace candidates (a script this workspace ran and named; not reviewed; describe(names=[name]) '
            'gives its definition):\n' + '\n'.join(lines))
