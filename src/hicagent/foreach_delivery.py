"""Deliver declared data outputs (per sample, or a single object) through the normal delivery ledger."""
import json
from pathlib import Path

from .schema import sha256_file


def plan_outputs(store, receipt, folder):
    """Files of declared outputs that do not choose their own result/ layout, per-object (for_each or counted) or
    a single object of a single-job step (a pooled reference track, no per-sample wrapping needed):
    <folder>/<output>/<sample or object id>/<file>, merged per output by delivery.reshape.
    Returns the planned files and, per output, its objects for the manifest."""
    each_steps = {step['id'] for step in receipt['expanded'] if step.get('for_each')}
    # This run's jobs per object, not the object's provenance: a reused object names the step that first made it,
    # which may be a single-job step of another template, and delivery must not depend on the store's history.
    order = {step['id']: index for index, step in enumerate(receipt['expanded'])}
    jobs_of = {}
    for job in sorted(receipt['steps'], key=lambda job: (order[job['id']], job['job'])):
        for oid in job.get('outputs', []):
            jobs_of.setdefault(oid, []).append(job)
    planned, groups = {}, {}
    for output in receipt['outputs']:
        rows = ([output] if 'object_id' in output else
                json.loads(Path(output['manifest']).read_text()))
        entries, per_object = [], bool(output.get('count'))
        identities = [store.get(row['object_id']) for row in rows]
        samples = [identity['facts'].get('sample', {}).get('value') for identity in identities]
        unique = None not in samples and len(set(samples)) == len(samples)
        for row, identity, sample in zip(rows, identities, samples):
            oid = row['object_id']
            origin = identity['provenance']
            jobs = jobs_of.get(oid, [])
            per_object = per_object or any(job['id'] in each_steps for job in jobs)
            made_by = jobs[0] if jobs else {'id': origin['step'], 'inputs': origin['inputs']}
            data = store.root / 'objects' / oid / 'data'
            # Bundles already choose their own caller-facing result/ layout.
            if data.joinpath('result').is_dir():
                continue
            base = (Path(folder) / output['name']).as_posix()
            names = {}
            for item in identity['content']['files']:
                relative = Path(item['path']).relative_to('data')
                name = (Path(base) / (sample if unique else oid) / relative).as_posix()
                planned[name] = dict(source=data / relative, digest=item['hash'], base=base,
                                     sample=sample, condition=identity['facts'].get('condition', {}).get('value'), info=dict(object_id=oid, sha256=item['hash'], step=made_by['id'],
                                                              operator=origin['operator'], inputs=made_by['inputs'],
                                                              source=identity['label']['origin']))
                names[relative.as_posix()] = name
            entries.append(dict(object_id=oid, sample=sample, label=identity['label'], names=names,
                                sha256={relative: planned[name]['digest'] for relative, name in names.items()}))
        if entries:
            groups[output['name']] = dict(base=base, entries=entries, per_object=per_object)
    return planned, groups


def write_manifests(groups, located, destination, delivery, copied):
    """One manifest.json per output: each object's files as delivered (file and the rows of it)."""
    out = {}
    for output, group in groups.items():
        entries, files = [], []
        for entry in group['entries']:
            paths = {}
            for relative, name in entry['names'].items():
                if name in located:
                    file, rows = located[name]
                    paths[relative] = dict(file=file, **({'rows': rows} if rows else {}))
                    files.append(file)
            entries.append(dict(object_id=entry['object_id'], sample=entry['sample'], label=entry['label'],
                                paths=paths, sha256=entry['sha256']))
        if not files:
            # Every table of this output was empty (recorded in not_produced): no file is delivered in its
            # folder, so the folder gets no manifest either; a folder of records alone has nothing to describe.
            continue
        name = (Path(group['base']) / 'manifest.json').as_posix()
        if delivery.write_json(destination / name, entries):
            copied[name] = dict(object_id=entries[0]['object_id'], sha256=sha256_file(destination / name),
                                step='delivery', operator='engine_delivery',
                                inputs={'products': [row['object_id'] for row in entries]}, source='engine_record')
            out[output] = dict(count=len(entries), manifest=name, files=sorted(set(files)), per_object=group['per_object'])
    if out:
        delivery.info['output_groups'] = out
