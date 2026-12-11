"""Build a portable bundle from the user-visible call history and the ledger's recipe jobs."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import sys
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from datetime import timedelta
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import yaml

from hicrun import catalog, config, data, engine, fetch, provenance, run, runlog, session_folder, ui
from hicrun.run import _sha as sha256
from hicrun.ui.history import History, local, read_text, when

JOB_FIELDS = ('inputs', 'params', 'references', 'nuclear_chromosomes', 'map_normalization', 'sources',
              'input_chroms', 'input_groups', 'contig_base')
REDACT = re.compile(r'(?<![\w:/])/(?:home|Users|work\d*|tmp|var/tmp|workspace)/[^\s\x22\x27<>\x60),;\]]+')
CREDENTIAL = re.compile(r'(?i)(?:\b(?:sk-(?:proj-)?[\w-]{20,}|gh[pousr]_[\w]{20,}|'
                        r'github_pat_[\w_]{20,}|AKIA[A-Z0-9]{16})\b|'
                        r'(?<=bearer )[a-z0-9_.+-]{12,}|(?<=://)[^/\s@]+:[^/\s@]+@|'
                        r'(?<=api_key=)[^&\s]+|(?<=token=)[^&\s]+)')


def redact(text):
    return CREDENTIAL.sub('[redacted]', REDACT.sub('[local path]', text))


def dump(path, value, sort_keys=True):
    path.write_text(json.dumps(value, indent=2, sort_keys=sort_keys, ensure_ascii=False, default=str) + '\n',
                    encoding='utf-8')


def loads(path):
    return json.loads(read_text(path) or '{}')


def _replace(value, transform):
    if isinstance(value, dict):
        return {key: _replace(child, transform) for key, child in value.items()}
    if isinstance(value, list):
        return [_replace(child, transform) for child in value]
    return transform(value) if isinstance(value, str) else value


def _atoms(result):
    for group in ('tables', 'files'):
        for name, path in (result.get(group) or {}).items():
            if isinstance(path, str) and path:
                yield (group, name, path)


def _job_selection(history, calls):
    if calls is None:
        return [row for row in history.ledger if row.get('kind') == 'job']
    indexes = {call['index'] for call in calls if call['index'] is not None}
    direct = [n for n, row in enumerate(history.ledger) if row.get('kind') in {'measure', 'compare', 'query'}
              and row.get('caller', 'direct') == 'direct']
    job_ids, query_ids = set(), set()
    for index in indexes:
        row = history.ledger[index]
        pid = row.get('pid')
        previous = max((n for n in direct if n < index and history.ledger[n].get('pid') == pid), default=-1)
        if pid is not None:
            job_ids.update(job['id'] for job in history.ledger[previous + 1:index]
                           if job.get('pid') == pid and job.get('kind') == 'job')
        job_ids.update(row.get('jobs', []))
        job_ids.add(row.get('job'))
        if row.get('kind') == 'query':
            query_ids.add(row['id'])
    for row in reversed(history.ledger):
        caller = row.get('caller')
        if isinstance(caller, dict) and caller.get('id') in query_ids:
            if row.get('kind') == 'query':
                query_ids.add(row['id'])
            elif row.get('kind') == 'job':
                job_ids.add(row['id'])
    return [row for row in history.ledger if row.get('kind') == 'job' and row['id'] in job_ids]


COOLERS = {'.cool', '.mcool'}


def cooler_digest(path):
    path = Path(path).resolve()
    script = Path(__file__).with_name('_cooler_digest.py').read_text()     # an argument, not a bind (fetch.ensure_gc)
    image, record = run.image_of(fetch.GC_IMAGE)
    command = engine.run_argv(image, [*run.interpreter(record), '-c', script, path], read=[path], workdir=path.parent)
    got = subprocess.run(command, capture_output=True, text=True)
    if got.returncode or not re.fullmatch(r'v2:[0-9a-f]{64}', got.stdout.strip()):
        raise ValueError(f'could not read Cooler contents of {path.name}: {got.stderr.strip()[-1000:]}')
    return got.stdout.strip()


def _reference_source(path):
    # Generated reference bytes differ from the downloaded FASTA and centromere files.
    receipt = path.parent / 'reference.yaml'
    if receipt.is_file():
        try:
            record = yaml.safe_load(receipt.read_text())
            source = record.get(path.parent.name, record) if isinstance(record, dict) else {}
            field = 'arms' if path.name == 'arms.tsv' else 'fasta'
            value = source.get(field) if isinstance(source, dict) else None
            if isinstance(value, str) and value.split():
                return fetch.public_url(value.split()[0])
        except (yaml.YAMLError, ValueError):
            pass


class Bundle:
    def __init__(self, history, target):
        self.history = history
        self.work = history.work
        self.target = target
        self.jobs = []
        self.inputs = {}
        self.images = {}
        self.outputs = {}
        self.issues = []
        self.saved = {}
        self.visiting = set()
        self.artifacts = {}
        self.original = {}
        self.registry_hashes = {}
        self.origins = {}
        try:
            self.catalog_images = catalog.images()
        except OSError:
            self.catalog_images = {}
        for row in history.ledger:
            if row.get('kind') == 'job' and row.get('folder'):
                self._index_job(row)

    def _index_job(self, row):
        folder = local(self.work, row['folder'], moved=True)
        original = Path(row['folder'])
        if folder is None and original.is_dir() and row.get('reused'):
            folder = original
        if not folder and not row.get('replay'):
            return
        job = row.get('replay') or loads(folder / 'job.json')
        result = row.get('artifacts') or (loads(folder / 'result.json') if folder else {})
        key = row.get('key') or row['folder']
        self.saved[row['id']] = (folder, job, result, key)
        if not row.get('error'):
            if key not in self.original or row.get('image'):
                self.original[key] = row
            for group, name, path in _atoms(result):
                self.artifacts.setdefault(path, (key, row, group, name))

    def registrations(self, rows, sessions):
        registered = data.datasets()
        candidates = {row.get('dataset') or (row.get('context') or {}).get('dataset') for row in rows}
        for session in sessions:
            candidates.update(item for item in session.get('data', []) if isinstance(item, str) and item in registered)
        records = {}
        for name in sorted(filter(None, candidates)):
            path = registered.get(name)
            if path is None:
                direct = Path(name)
                if direct.is_file():
                    path = direct
            if path is None:
                self.issues.append(f'Dataset registration unavailable for {redact(name)}.')
                continue
            registration = yaml.safe_load(path.read_text())
            records[path.stem] = (path, registration)

            def inspect(value):
                if isinstance(value, dict):
                    if isinstance(value.get('path'), str):
                        original = str((path.parent / value['path'].split('::', 1)[0]).resolve())
                        if value.get('sha256'):
                            self.registry_hashes[original] = value['sha256']
                        url = value.get('url') or value.get('download_url')
                        if isinstance(url, str):
                            try:
                                self.origins[original] = fetch.public_url(url)
                            except ValueError:
                                pass
                    for child in value.values():
                        inspect(child)
                elif isinstance(value, list):
                    for child in value:
                        inspect(child)

            inspect(registration)
        return records

    def write_registrations(self, records):
        root = self.target / 'registry'
        root.mkdir()

        def portable(value, base):
            if isinstance(value, dict):
                values = {field: portable(child, base) for field, child in value.items()}
                for field in ('path', 'uri'):
                    if isinstance(value.get(field), str):
                        path, sep, layer = value[field].partition('::')
                        path = (base / path).resolve()
                        row = self.inputs.get(str(path)) or self.inputs.get(value[field].partition('::')[0])
                        target = row['path'] if row else 'unprovided/' + path.name
                        values[field] = '../' + target + (sep + layer if sep else '')
                return values
            if isinstance(value, list):
                return [portable(child, base) for child in value]
            return redact(value) if isinstance(value, str) else value

        copied = {}
        for name, (path, record) in records.items():
            destination = root / (name + '.yaml')
            destination.write_text(yaml.safe_dump(portable(record, path.parent), sort_keys=False, allow_unicode=True),
                                   encoding='utf-8')
            copied[name] = destination
        return copied

    def _input(self, original, observations, *, reference=False, companion_of=None):
        if original in self.inputs:
            return self.inputs[original]
        path = Path(original)
        found = local(self.work, original, moved=True)
        if found is None and path.is_file():
            found = path
        captured = found and found.is_relative_to(self.work) and not reference
        folder = 'inputs/captured' if captured else 'inputs'
        slot = f'{folder}/{len(self.inputs) + 1:03d}/{path.name}'
        if companion_of:
            slot = str(Path(companion_of['path']).parent / path.name)
        recorded_size, recorded_mtime = observations.get(original, (None, None))
        record = {'id': str(len(self.inputs) + 1), 'path': slot, 'size': recorded_size, 'sha256': None,
                  'kind': 'reference' if reference else 'captured' if captured else 'input',
                  'bundled': bool(captured)}
        self.inputs[original] = record
        if url := self.origins.get(original) or (found and self.origins.get(str(found.resolve()))):
            record['url'] = url
        elif reference and (source := _reference_source(found or path)):
            record['source_url'] = source
        if found is not None and found.is_file():
            stat = found.stat()
            expected = self.registry_hashes.get(original) or self.registry_hashes.get(str(found.resolve()))
            size_changed = recorded_size is not None and stat.st_size != recorded_size
            same_location = found.resolve() == path.resolve()
            time_changed = recorded_mtime is not None and stat.st_mtime_ns != recorded_mtime
            if size_changed or (same_location and time_changed and not expected):
                self.issues.append(f'{slot}: input metadata differs from the original job.')
                return record
            digest = sha256(found)
            if expected and expected != digest:
                self.issues.append(f'{slot}: current input digest differs from the registration.')
                return record
            record.update(size=stat.st_size, sha256=digest)
            if captured:
                destination = self.target / slot
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(found, destination)
        elif self.registry_hashes.get(original):
            record['sha256'] = self.registry_hashes[original]
        else:
            self.issues.append(f'{slot}: original input is unavailable and has no recorded checksum.')

        if found and path.name.endswith(('.fa', '.fasta', '.fa.gz', '.fasta.gz', '.fna')):
            for suffix in ('.fai', '.gzi'):
                if Path(str(found) + suffix).is_file():
                    self._input(original + suffix, observations, reference=reference, companion_of=record)
        return record

    def _recipe(self, source, descriptor, folder):
        recipe = source.get('recipe')
        digest = source.get('image_digest') or source.get('image_sha256') or descriptor.get('image_digest') or descriptor.get('image_sha256')
        image = source.get('image')
        if not image and digest:
            candidates = [name for name, record in self.catalog_images.items()
                          if digest in _image_identities(record)]
            if len(candidates) == 1:
                image = candidates[0]
        if not recipe:
            # Older cache-hit ledger entries omit recipe names. The job log records the recipe argv.
            lines = read_text(folder / 'log.txt' if folder else None).splitlines()
            if lines and (m := re.search(r'/recipes/([^\s]+)\s+[^\s]+/job\.json(?:\s|$)', lines[0])):
                recipe = m[1]
            elif (config.assets() / 'recipes' / f'{source.get("measure")}.py').is_file():
                recipe = f'{source["measure"]}.py'
        return recipe, image, digest

    def add_job(self, row):
        info = self.saved.get(row.get('id'))
        if not info:
            self.issues.append(f'Job {row.get("id")} ({row.get("measure")}) has no job directory or replay record.')
            return None
        folder, descriptor, result, key = info
        if key in self.outputs:
            return self.outputs[key]
        if key in self.visiting:
            self.issues.append(f'Job {row["id"]} has a cyclic output dependency.')
            return None
        self.visiting.add(key)
        source = self.original.get(key, row)
        recipe, image, digest = self._recipe(source, descriptor, folder)
        if not descriptor or not recipe or not image or not digest:
            self.issues.append(f'Job {row["id"]} ({row.get("measure")}) lacks a complete recipe or image identity.')
            self.visiting.remove(key)
            return None
        if row.get('error'):
            self.issues.append(f'Job {row["id"]} ({row.get("measure")}) failed in the source run.')
        refs = set(run._paths_in(descriptor.get('references', {}), include_missing=True))
        observations = {record[0]: record[1:] for record in descriptor.get('files', []) if len(record) == 3}
        arguments = {key: descriptor[key] for key in JOB_FIELDS if key in descriptor}
        arguments.setdefault('inputs', row.get('inputs') or {})
        arguments.setdefault('params', row.get('params') or {})
        arguments.setdefault('references', {})
        paths = {path: None for path in run._paths_in(arguments, include_missing=True)}
        for name in paths:
            producer = self.artifacts.get(name)
            if producer and producer[0] != key:
                _, parent, group, label = producer
                if dependency := self.add_job(parent):
                    paths[name] = {'job': dependency['id'], 'group': group, 'name': label}
                    continue
            reference = name in refs or Path(name).resolve().is_relative_to(config.references().resolve())
            input_record = self._input(name, observations, reference=reference)
            paths[name] = {'input': input_record['id']}
        missing = [path for path, record in paths.items() if 'input' in record
                   and self.inputs[path]['sha256'] is None]
        if missing:
            self.issues.append(f'Job {row["id"]} has {len(missing)} input(s) without a verified checksum.')
        index = len(self.jobs) + 1
        previous_image = self.images.setdefault(image, {'name': image, 'digest': digest})
        # the same registered image run by two engines is one content (fetch.recorded_key); a local build is another
        if fetch.recorded_key(previous_image['digest']) != fetch.recorded_key(digest):
            self.issues.append(f'Image {image} appears with multiple recorded digests.')
        image_record = self.catalog_images.get(image, {})
        image_ref = (image_record.get('source') or {}).get('docker')
        if isinstance(image_ref, str) and '@sha256:' in image_ref and redact(image_ref) == image_ref:
            self.images[image]['source'] = image_ref
        checks = []
        for group, field in (('tables', 'outputs'), ('files', 'output_files')):
            declared = result.get(group) or {}
            ledger_hashes = source.get(field) or {}
            for name in dict.fromkeys([*declared, *ledger_hashes]):
                expected = ledger_hashes.get(name)
                path = declared.get(name)
                observed = local(self.work, path, moved=True) if path else None
                if observed is None and folder and path:
                    observed = folder / 'out' / Path(path).name
                digest_source = 'ledger' if expected else 'captured'
                if not expected and observed and observed.is_file():
                    expected = sha256(observed)
                if not expected:
                    self.issues.append(f'Job {row["id"]}: declared {group} output {name} has no recorded digest or original file.')
                    continue
                check = {'group': group, 'name': name, 'sha256': expected, 'source': digest_source}
                if (observed and observed.suffix.lower() in COOLERS and observed.is_file()
                        and (digest_source == 'captured' or sha256(observed) == expected)):
                    check['cooler_sha256'] = cooler_digest(observed)
                checks.append(check)
        descriptor_digest = source.get('recipe_sha256')
        asset_recipe = config.assets() / 'recipes' / recipe
        if not descriptor_digest and asset_recipe.is_file():
            descriptor_digest = sha256(asset_recipe)
        job = {'id': index, 'ledger_id': row['id'], 'measure': source['measure'], 'label': source['label'],
               'recipe': recipe, 'recipe_sha256': descriptor_digest, 'image': image, 'image_digest': digest,
               'backend': descriptor.get('backend') or source.get('backend') or 'cpu',
               'cores': descriptor.get('nproc', 1), 'outputs': checks}

        def encode(value):
            name, _, layer = value.partition('::')
            if name in paths:
                return {'__hic_path__': {**paths[name], **({'layer': layer} if layer else {})}}
            return value

        job['arguments'] = _replace(arguments, encode)
        ended = when(source.get('time'))
        if ended:
            job['ended'] = ended.isoformat()
            if isinstance(source.get('seconds'), (float, int)):
                job['started'] = (ended - timedelta(seconds=source['seconds'])).isoformat()
        job['failed'] = bool(source.get('error'))
        self.jobs.append(job)
        self.outputs[key] = job
        self.visiting.remove(key)
        return job


def _environment(bundle, rows):
    snapshots = [row['provenance'] for row in rows if row.get('provenance')]
    environment = {'core_commit': None, 'assets_commit': None, 'assets_digest': None, 'hicrun_version': None}
    for field in environment:
        values = {entry[field] for entry in snapshots if entry.get(field)}
        if len(values) > 1:
            bundle.issues.append(f'Multiple {field} values were recorded ({", ".join(sorted(values))}).')
        elif values:
            environment[field] = values.pop()
    if not environment['assets_digest']:
        environment['assets_digest'] = provenance.asset_content(runlog.head_assets(bundle.work))
    if not environment['assets_commit'] and environment['assets_digest']:
        current = provenance.snapshot()
        if current.get('assets_digest') == environment['assets_digest']:
            environment['assets_commit'] = current['assets_commit']
            environment['assets_commit_source'] = 'local checkout with matching recorded content digest'
    if not environment['core_commit']:
        bundle.issues.append('The original hicrun Git commit is unavailable in this ledger.')
    if not environment['assets_commit']:
        bundle.issues.append('The original assets Git commit is unavailable in this ledger.')
    observed = {job.get('engine') for job in rows if isinstance(job.get('engine'), str)}
    if not observed:
        for folder, _, _, _ in bundle.saved.values():
            first = read_text(folder / 'log.txt' if folder else None).partition('\n')[0].split()
            if first and (name := re.search(r'(apptainer|singularity|docker|podman)$', first[0])):
                observed.add(name[1])
    detected = engine.detect()
    environment['engine'] = {'recorded': sorted(observed),
                             'export_host': {'name': detected['engine'], 'version': detected['version']}}
    environment['images'] = list(bundle.images.values())
    return environment


TEXT_FILES = {'.md', '.txt', '.json', '.jsonl', '.log', '.stderr', '.tsv', '.csv', '.bed', '.bedpe', '.html', '.yaml',
              '.yml', '.svg'} | session_folder.SCRIPTS
OWN = {'README.md', 'results', 'inputs', 'environment.json', 'calls.json', 'inputs.json', 'replay.json',
       'reproduce.sh', 'verify.sh', 'registry', 'sessions', 'agent-scripts'}     # the bundle's own names


def _work_scripts(bundle):
    """Scripts of the work folder outside any session (a whole-folder export): agent-scripts/."""
    paths = sorted(ui.script_files(bundle.work))
    if paths:
        root = bundle.target / 'agent-scripts'
        root.mkdir()
        (root / 'README.md').write_text('# Agent scripts\n\nThese scripts are supporting records outside the library replay.\n')
        for index, path in enumerate(paths, 1):
            (root / f'{index:03d}-{path.name}.txt').write_text(redact(read_text(path)), encoding='utf-8')


def _session_folder(bundle, session, target):
    """The session's folder as its layout lists it (hicrun.session_folder), text files masked, into `target`; its
    README is written anew for the bundle (each call named by its page in results/)."""
    for name, path in session_folder.files(session['directory']).items():
        if name == 'README.md' or (target == bundle.target and name.split('/')[0] in OWN):
            continue
        destination = target / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix.lower() in TEXT_FILES or path.name in ('agent.stderr',):
            destination.write_text(redact(read_text(path)), encoding='utf-8')
        else:
            shutil.copyfile(path, destination)
    pages = 'results/' if target == bundle.target else '../../results/'
    return redact(session_folder.readme(bundle.work, session, session['items'],
                                        lambda call: f'{pages}call-{call["number"]}.html'))


TABLE_PATH = re.compile(r'(?<![\w])(?:/|\.{0,2}/?)[\w@+.-]*(?:/[\w@+.-]+)*\.(?:tsv|csv|bed|bedpe)\b')


def cited_tables(work, session):
    """[(name in results/files/, path)] of the tables the session's answer names and those named on the result pages of
    the calls it cites (all its calls when it cites none): a query step's job table (by_chrom.tsv) that a call's
    Tables tab does not reach is one of them. Only tables a text names, so the zip stays small."""
    from hicrun.ui import Pages
    from hicrun.ui.reading import cited
    answer = read_text(session['directory'] / (session.get('answer') or 'answer.md'))
    numbers = set(cited(answer)) & {c['number'] for c in session['items']}
    calls = [c for c in session['items'] if not numbers or c['number'] in numbers]
    project = work.parent if work.name == 'hic' else None
    out = {}

    def found(text, roots):
        for match in TABLE_PATH.finditer(text):
            raw = Path(match[0])
            for root in roots:
                path = local(root, raw if raw.is_absolute() else root / raw, moved=raw.is_absolute())
                if path and path.is_file():
                    yield path
                    break

    for call in calls:
        if call.get('path'):
            for path in found(read_text(call['path']), [work]):
                out.setdefault(path, Pages.table_name(None, call, path))
    for path in found(answer, [r for r in (session['directory'], work, project) if r]):
        owner = next((c for c in session['items'] if c.get('path') and path.is_relative_to(c['path'].parent)), None)
        out.setdefault(path, Pages.table_name(None, owner, path) if owner else f'answer-{path.name}')
    return [(name, path) for path, name in out.items()]


def _scripts(bundle):
    prefix = """#!/bin/sh
set -eu
bundle=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
hic=${HIC:-hic}
"""
    reproduce = prefix + """if [ "${1:-}" = "--verify" ]; then
    shift
    exec "$bundle/verify.sh" "$@"
fi
work=${1:-"$bundle/replay-work"}
inputs=${2:-"$bundle/inputs"}
"$hic" export --replay prepare "$bundle" "$work" --inputs "$inputs"
"""
    reproduce += 'result=0\n"$hic" export --replay run "$bundle" "$work" || result=1\n'
    reproduce += '"$bundle/verify.sh" "$work" || result=1\nexit "$result"\n'
    verify = prefix + 'exec "$hic" export --replay verify "$bundle" "${1:-"$bundle/replay-work"}"\n'
    for name, contents in (('reproduce.sh', reproduce), ('verify.sh', verify)):
        path = bundle.target / name
        path.write_text(contents)
        path.chmod(0o755)


def _readme(bundle, environment, session=''):
    """README.md of the bundle: a session's own README (session_folder.readme) when one session is exported, then how
    to replay it."""
    from hicrun.setup import INSTALL_LINE
    assets, core = environment['assets_commit'], environment['core_commit']
    text = (session + '\n## The bundle\n\n' if session else '# HiCAgent run bundle\n\n') + f"""\
Open [results/index.html](results/index.html) for questions, answers, calls, flagged problems, tables and figures.
The calls' tables are in `results/files/`, each named `call-<number>-<analysis>-<sample>-<table>` (a table of the
call's own folder: `call-<number>-<its name>`), as on the call's Tables tab (`results/call-<number>-tables.html`);
for a session, also each table its answer names (`answer-<name>` when no call made it) or the result pages of the
calls it cites name (a query step's table among them).
Replay reruns only registered recipe jobs. The result pages, agent answers and scripts document the original run. Local paths and recognizable
credentials are masked in exported text.

## Replay

1. Install HiCAgent (`{INSTALL_LINE}`), which puts `hic` on PATH, or set `HIC` to an existing `hic` executable.
   The recorded core commit is `{core or 'unavailable'}` and the assets commit is `{assets or 'unavailable'}`.
   Set `HICRUN_ASSETS` to the matching assets checkout. See `environment.json` for all pins.
2. Put each external data file at the relative path in `inputs.json`. To use a different data directory, copy the
   directory structure under `inputs/` into it and pass that directory as the second script argument. Original
   file names and checksums are in the manifest. Replay downloads missing inputs with a public URL and checks their
   recorded digest. Reference files are external inputs. For derived tables or FASTA files, `source_url` identifies
   the upstream source. Supply the derived file that matches the recorded checksum. Captured intermediate inputs
   are included.
3. Run `./reproduce.sh [new-work-directory] [external-input-directory]`. Run `./verify.sh [work-directory]` any
   time to check the replayed outputs again. Independent jobs share the configured core budget. Verification names
   each missing or changed output and checks Cooler data, indexes and interpretation metadata by content.

For offline use, provision the exact images listed in `environment.json` before disconnecting and use the recorded
assets checkout. The replay runs CPU jobs without a GPU. A job recorded with CUDA requires an available CUDA device
and `HICRUN_GPU` set to select it.
"""
    if bundle.issues:
        text += '\n## Recorded gaps\n\n' + ''.join(f'- {issue}\n' for issue in dict.fromkeys(bundle.issues))
    (bundle.target / 'README.md').write_text(text, encoding='utf-8')


def _archive(source, destination):
    with ZipFile(destination, 'x', compression=ZIP_DEFLATED) as zip_file:
        for path in sorted(p for p in source.rglob('*') if p.is_file()):
            info = ZipInfo(path.relative_to(source).as_posix())
            info.compress_type = ZIP_DEFLATED
            info.external_attr = path.stat().st_mode << 16
            with path.open('rb') as body, zip_file.open(info, 'w', force_zip64=True) as member:
                shutil.copyfileobj(body, member)


def create(source, destination, *, zipped=False, quiet=False):
    candidate = Path(source).expanduser()
    session_id = None
    if candidate.is_dir():
        work = candidate.resolve()
    else:
        session_id = source
        work = config.work().resolve()
    history = History(work)
    sessions = history.sessions if session_id is None else [s for s in history.sessions if s['id'] == session_id]
    if session_id is not None and not sessions:
        raise ValueError(f'no session {session_id!r} in {work}')
    selected_calls = None if session_id is None else sessions[0]['items']
    jobs = _job_selection(history, selected_calls)
    if not jobs and not (work / 'RUNLOG.md').is_file() and not sessions:
        raise ValueError(f'no recorded HiCAgent run in {work}')
    if session_id is None:
        rows = history.ledger
    else:
        rows = [call['record'] for call in selected_calls if call['record']] + jobs
    destination = Path(destination).expanduser().resolve()
    if destination == work or destination.exists() and (not destination.is_dir() or any(destination.iterdir())):
        raise ValueError(f'export destination must be new or empty: {destination}')
    archive = destination.with_name(destination.name + '.zip')
    if zipped and archive.exists():
        raise ValueError(f'archive already exists: {archive}')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.hic-export-', dir=destination.parent) as scratch:
        staging = Path(scratch) / 'bundle'
        staging.mkdir()
        bundle = Bundle(history, staging)
        for session in sessions:
            if ambiguous := session.get('ambiguous_calls'):
                calls_text = ', '.join(map(str, ambiguous))
                bundle.issues.append(f'Calls {calls_text} have ambiguous attribution in overlapping session records.')
        registry = bundle.registrations(rows, sessions)
        for job in jobs:
            bundle.add_job(job)
        call_list = selected_calls if selected_calls is not None else history.calls
        for call in call_list:
            if call['index'] is None:
                bundle.issues.append(f'Call {call["number"]} ({redact(call["name"])}) has no replayable ledger entry.')
        (staging / 'inputs').mkdir(exist_ok=True)
        registry = bundle.write_registrations(registry)
        if session_id is None:
            for index, session in enumerate(sessions, 1):
                folder = staging / 'sessions' / str(index)
                folder.mkdir(parents=True)
                (folder / 'README.md').write_text(_session_folder(bundle, session, folder), encoding='utf-8')
            _work_scripts(bundle)
            on_top = ''
        else:
            on_top = _session_folder(bundle, sessions[0], staging)
        results = staging / 'results'
        results.mkdir()
        ui.build(history, results, sessions, selected_calls, registry, transform=redact, export_instructions=False)
        if session_id is not None:          # the tables the answer and its calls name, beside the Tables tabs' copies
            (results / 'files').mkdir(exist_ok=True)
            for name, path in cited_tables(work, sessions[0]):
                if not (results / 'files' / name).exists():
                    (results / 'files' / name).write_text(redact(read_text(path)), encoding='utf-8')
        environment = _environment(bundle, rows)
        dump(staging / 'environment.json', environment)
        dump(staging / 'calls.json', [{
            'number': call['number'], 'kind': call['kind'], 'name': redact(call['name']), 'time': call['time'],
            'status': call['status'], 'dataset': redact(str(call['record'].get('dataset') or '')),
            'changed': _replace(call['record'].get('changed', {}), redact),
            'ledger_id': call['record'].get('id'), 'result_page': f'results/call-{call["number"]}.html',
        } for call in call_list])
        dump(staging / 'inputs.json', list(bundle.inputs.values()))
        dump(staging / 'replay.json', {'version': 1, 'jobs': bundle.jobs, 'gaps': list(dict.fromkeys(bundle.issues)),
                                      'selected_jobs': len(jobs), 'incomplete': bool(bundle.issues)},
             sort_keys=False)     # a job's inputs keep their recorded order: a recipe writes its rows in that order
        _readme(bundle, environment, on_top)
        _scripts(bundle)
        if zipped:
            _archive(staging, Path(scratch) / 'bundle.zip')
        os.replace(staging, destination)
        if zipped:
            os.link(Path(scratch) / 'bundle.zip', archive)
    if not quiet:
        for issue in dict.fromkeys(bundle.issues):
            print(f'Export gap: {issue}')
        print(f'{len(bundle.jobs)} distinct recipe job(s), {sum(len(job["outputs"]) for job in bundle.jobs)} output digest(s)')
    return archive if zipped else destination


def _image_identities(record):
    """Every identity a job of this image can have recorded: its registered digests and its local build's."""
    build = [f'build:{fetch.build_digest(record)}'] if (record.get('source') or {}).get('build') else []
    return fetch.registered_digests(record) + build


def prepare(bundle, work, inputs):
    manifest = loads(bundle / 'replay.json')
    if manifest.get('version') != 1 or not manifest['jobs']:
        raise ValueError('the bundle has no supported recipe jobs to replay')
    if work.exists() and (not work.is_dir() or any(work.iterdir())):
        raise ValueError(f'replay requires a new or empty work directory: {work}')
    if work == bundle or work == inputs:
        raise ValueError('choose a separate directory for replay outputs')
    environment = loads(bundle / 'environment.json')
    current = provenance.snapshot()
    if environment.get('assets_digest') and current.get('assets_digest') != environment['assets_digest']:
        raise ValueError('asset content differs from the recorded digest. Set HICRUN_ASSETS to the pinned checkout.')
    if environment.get('assets_commit') and current.get('assets_commit') != environment['assets_commit']:
        raise ValueError('assets Git commit differs. Set HICRUN_ASSETS to the pinned checkout.')
    if environment.get('core_commit') and current.get('core_commit') != environment['core_commit']:
        print(f'Replay uses the installed runtime. The original runtime was {environment["core_commit"]}.')
    if config.plan_only():
        raise ValueError('turn off hicrun plan-only mode to replay recorded jobs')
    if any(job['backend'] == 'cuda' for job in manifest['jobs']) and not config.gpu():
        raise ValueError('set HICRUN_GPU to an available CUDA device for the recorded CUDA job(s)')
    paths = {}
    errors = []
    downloads = []
    for job in manifest['jobs']:
        image = next(record for record in environment['images'] if record['name'] == job['image'])
        if fetch.recorded_key(job['image_digest']) != fetch.recorded_key(image['digest']):
            errors.append(f'job {job["id"]}: multiple digests are recorded for image {job["image"]}')
    for record in loads(bundle / 'inputs.json'):
        relative = Path(record['path']).relative_to('inputs')
        if '..' in relative.parts:
            raise ValueError(f'invalid bundle path {record["path"]!r}')
        root = (bundle / 'inputs' if record['bundled'] else inputs).resolve()
        path = (root / relative).resolve()
        if not record.get('sha256'):
            errors.append(f'{record["path"]}: original checksum unavailable')
        elif not path.is_file():
            if record.get('url') and not record['bundled'] and path.is_relative_to(root) and not path.exists():
                downloads.append((record, path))
            else:
                errors.append(f'{record["path"]}: missing')
        elif (record['size'] is not None and path.stat().st_size != record['size']) or sha256(path) != record['sha256']:
            errors.append(f'{record["path"]}: checksum or size differs')
        else:
            paths[record['id']] = str(path)
    if errors:
        raise ValueError('input checks failed\n' + '\n'.join(errors))
    substitutes = _substitutes(manifest['jobs'])
    for image in environment['images']:
        name, digest = image['name'], image['digest']
        registered = catalog.images().get(name, {})
        digests = _image_identities(registered)
        if digest not in digests and digest.removeprefix('sha256:') not in digests:
            raise ValueError(f'image {name} differs from recorded digest {digest}')
        if all(str(job['id']) in substitutes for job in manifest['jobs'] if job['image'] == name):
            continue
        # any engine that runs the registered image will do (one content); a local build is other bytes
        selected = fetch.identity(name)
        if fetch.recorded_key(selected) != fetch.recorded_key(digest):
            raise ValueError(f'image {name} uses {selected} on the selected engine, but replay needs {digest}')
        legacy_sif = config.images() / registered.get('local', '')
        # The legacy runtime validates the size only. Verify the pinned SIF bytes before the first job.
        if digest == registered.get('sha256') and legacy_sif.is_file() and sha256(legacy_sif) != digest:
            raise ValueError(f'image {name} contents differ from recorded digest {digest}')
    for record, path in downloads:
        url = fetch.public_url(record['url'])
        path.parent.mkdir(parents=True, exist_ok=True)
        with fetch._fetch_lock(path.with_name(f'.{path.name}.lock'), record['path'], True) as lock:
            if not path.is_file():
                if lock is None:
                    raise ValueError(f'{record["path"]}: the earlier input download did not finish. Retry reproduce.sh.')
                print(f'Downloading {record["path"]} from {url}', flush=True)
                fetch.download(url, path, record['sha256'], size=record.get('size'))
        if record['size'] is not None and path.stat().st_size != record['size'] or sha256(path) != record['sha256']:
            raise ValueError(f'{record["path"]}: checksum or size differs')
        paths[record['id']] = str(path)
    work.mkdir(parents=True, exist_ok=True)
    state = work / '.hic-replay'
    state.mkdir(exist_ok=False)
    dump(state / 'run.json', {'manifest': sha256(bundle / 'replay.json'), 'inputs': paths, 'substitutes': substitutes})
    print(f'Checked {len(paths)} input/reference file(s) and {len(environment["images"])} image pin(s).')


def _replacement_images():
    """Read image equivalence (same_results_as) from the installed assets, alongside the original pinned recipe
    checkout."""
    images = {}
    for root in dict.fromkeys((config.configured_assets(), provenance.CORE / 'assets', config.assets())):
        path = root / 'images.yaml'
        if path.is_file():
            for name, record in yaml.safe_load(path.read_text()).items():
                if record.get('same_results_as'):
                    images.setdefault(name, record)
    return images


def _substitutes(jobs):
    """{job id: image}: with prefer_light_images on, the CPU jobs recorded in an image another image declares the same
    results as for their measure (same_results_as, the list the switch reads for new jobs too); they replay in that
    image. Off, every job replays in the image it recorded."""
    if not config.prefer_light_images():
        return {}
    return {str(job['id']): name for name, record in _replacement_images().items()
            for job in jobs if job['image'] == record['same_results_as']['image']
            and job['measure'] in record['same_results_as']['measures'] and job['backend'] == 'cpu'}


def _state(bundle, work):
    state = work / '.hic-replay'
    prepared = loads(state / 'run.json')
    if prepared.get('manifest') != sha256(bundle / 'replay.json'):
        raise ValueError('run reproduce.sh to prepare this bundle and work directory')
    return state, prepared


def _argument(value, state, paths):
    if isinstance(value, dict):
        if '__hic_path__' not in value:
            return {key: _argument(child, state, paths) for key, child in value.items()}
        ref = value['__hic_path__']
        if 'input' in ref:
            path = paths[ref['input']]
        else:
            outputs = loads(state / f'{int(ref["job"])}.json')
            path = (outputs.get(ref['group']) or {}).get(ref['name'])
            if not path or not Path(path).exists():
                raise ValueError(f'job {ref["job"]} did not produce {ref["name"]}')
        return path + ('::' + ref['layer'] if ref.get('layer') else '')
    if isinstance(value, list):
        return [_argument(child, state, paths) for child in value]
    if isinstance(value, str) and Path(value.partition('::')[0]).is_absolute():
        raise ValueError('an absolute job path must be a __hic_path__ reference')
    return value


def _job_arguments(job):
    return {key: value for key, value in job['arguments'].items() if key in JOB_FIELDS}


def replay_job(bundle, work, number, cores=None):
    state, prepared = _state(bundle, work)
    jobs = loads(bundle / 'replay.json')['jobs']
    if number is None or not 1 <= number <= len(jobs):
        raise ValueError('the bundle does not contain this job number')
    job = jobs[number - 1]
    # Only names of registered assets are passed to the runner.
    for key in ('recipe', 'measure', 'label'):
        if not job[key] or Path(job[key]).name != job[key] or job[key] in {'.', '..'}:
            raise ValueError(f'invalid {key} for recipe job {number}')
    recipe = config.assets() / 'recipes' / job['recipe']
    if job['recipe_sha256'] and sha256(recipe) != job['recipe_sha256']:
        raise ValueError(f'job {number}: recipe contents differ from {job["recipe"]}')
    saved_env = {key: os.environ.get(key) for key in ('HICRUN_WORK', 'HICRUN_REGISTRY', 'HICRUN_HEAVY_STORE', 'HICRUN_GPU')}
    saved_config = dict(config.config())
    image = prepared.get('substitutes', {}).get(str(number), job['image'])
    image_records = catalog.images() if image != job['image'] else None
    original_image = image_records.get(image) if image_records is not None else None
    if image_records is not None:
        if not (replacement := _replacement_images().get(image)):
            raise ValueError(f'replay replacement image {image} is no longer registered')
        image_records[image] = replacement
        print(f'Job {number}: using {image} for {job["image"]} (matched outputs for {job["measure"]}).', flush=True)
    try:
        os.environ['HICRUN_WORK'] = str(work)
        os.environ['HICRUN_REGISTRY'] = str(bundle / 'registry')
        os.environ.pop('HICRUN_HEAVY_STORE', None)
        # A replay computes jobs in its own work directory, including jobs reused in the original run.
        config.config().update(work=str(work), cache=None, heavy_store=None, registry=str(bundle / 'registry'))
        if job['backend'] == 'cpu':
            os.environ.pop('HICRUN_GPU', None)
            config.config()['gpu'] = None
        args = _argument(_job_arguments(job), state, prepared['inputs'])
        print(f'Replaying job {number}/{len(jobs)}: {job["measure"]} ({job["label"]})', flush=True)
        result = run.run_job(job['measure'], job['label'], job['recipe'], cores=min(config.cores(), max(1, cores if cores is not None else job['cores'])), image_name=image,
                             **args)
        if result.error:
            print(f'Job {number} failed: {result.error.splitlines()[0]}')
    finally:
        # A replay inside a longer process (tests, a notebook) leaves the caller's settings as they were.
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        if image_records is not None:
            if original_image is None:
                image_records.pop(image)
            else:
                image_records[image] = original_image
        config.config().clear()
        config.config().update(saved_config)
    dump(state / f'{number}.json', {'tables': result.tables, 'files': result.files, 'failed': bool(result.error)})
    return int(bool(result.error))


def _dependencies(arguments):
    if isinstance(arguments, dict):
        if '__hic_path__' in arguments and 'job' in arguments['__hic_path__']:
            yield arguments['__hic_path__']['job']
        for value in arguments.values():
            yield from _dependencies(value)
    elif isinstance(arguments, list):
        for value in arguments:
            yield from _dependencies(value)


def _job_process(bundle, work, number, cores):
    return subprocess.run([sys.executable, '-m', 'hicrun', 'export', '--replay', 'job', str(bundle), str(work),
                           '--job', str(number), '--job-cores', str(cores)]).returncode


def replay_all(bundle, work):
    _state(bundle, work)
    jobs = loads(bundle / 'replay.json')['jobs']
    remaining = {job['id']: (set(_dependencies(_job_arguments(job))), job) for job in jobs}
    total = available = config.cores()
    print(f'Replay budget: {config.cores_text(total)}.', flush=True)
    running, finished = {}, {}
    cuda = False
    with ThreadPoolExecutor(max_workers=min(total, len(jobs))) as pool:
        while remaining or running:
            for number, (parents, job) in list(remaining.items()):
                if not parents <= finished.keys():
                    continue
                if any(finished[parent] != 0 for parent in parents):
                    print(f'Skipping job {number}: an input job failed.', flush=True)
                    finished[number] = 1
                    del remaining[number]
                    continue
                cores = min(total, max(1, job['cores']))
                uses_cuda = job['backend'] == 'cuda'
                if cores > available or uses_cuda and cuda:
                    continue
                future = pool.submit(_job_process, bundle, work, number, cores)
                running[future] = (number, cores, uses_cuda)
                del remaining[number]
                available -= cores
                cuda |= uses_cuda
            if not running:
                if remaining:
                    raise ValueError('replay jobs have missing or cyclic dependencies')
                break
            for future in wait(running, return_when=FIRST_COMPLETED).done:
                number, cores, uses_cuda = running.pop(future)
                finished[number] = future.result()
                available += cores
                if uses_cuda:
                    cuda = False
    return int(any(finished.values()))


def verify(bundle, work):
    state, _ = _state(bundle, work)
    manifest = loads(bundle / 'replay.json')
    matches = differences = unchecked = 0
    originals = None
    for job in manifest['jobs']:
        record = loads(state / f'{job["id"]}.json')
        if not record or record.get('failed'):
            print(f'Job {job["id"]} ({job["measure"]}): {"failed" if record else "no replay record"}')
            differences += 1
        if not job['outputs'] and record and not record.get('failed'):
            print(f'Job {job["id"]} ({job["measure"]}): no original output digests to check')
            unchecked += 1
        for output in job['outputs']:
            path = (record.get(output['group']) or {}).get(output['name'])
            label = f'Job {job["id"]} {job["measure"]}/{job["label"]} {output["name"]}'
            if not output.get('sha256'):
                print(f'UNCHECKED {label}: the original digest is missing')
                unchecked += 1
            elif not path or not Path(path).is_file():
                print(f'MISSING {label}')
                differences += 1
            else:
                actual = sha256(path)
                if actual == output['sha256']:
                    print(f'MATCH {label}')
                    matches += 1
                    continue
                if Path(path).suffix.lower() in COOLERS:
                    expected = output.get('cooler_sha256')
                    if not expected or not expected.startswith('v2:'):
                        expected = None
                        if originals is None:
                            originals = {sha256(p): p for p in (bundle / 'results').rglob('*')
                                         if p.suffix.lower() in COOLERS and p.is_file()}
                        if original := originals.get(output['sha256']):
                            expected = cooler_digest(original)
                    if expected:
                        actual = cooler_digest(path)
                        if actual == expected:
                            print(f'MATCH {label} (Cooler contents)')
                            matches += 1
                            continue
                        print(f'DIFFERS {label}: Cooler content expected {expected}, got {actual}')
                        differences += 1
                        continue
                print(f'DIFFERS {label}: expected {output["sha256"]}, got {actual}')
                differences += 1
    print(f'{matches} matching output digest(s), {differences} different or missing.')
    gaps = manifest.get('gaps') or []
    for issue in gaps:
        print(f'Source gap: {issue}')
    return 1 if differences or unchecked or not matches or gaps or manifest.get('incomplete') else 0


def command(args):
    if not args.replay:
        print(create(args.source, args.output, zipped=args.zip))
        return 0
    bundle, work = Path(args.source).resolve(), Path(args.output).resolve()
    if args.replay == 'prepare':
        prepare(bundle, work, Path(args.inputs).resolve() if args.inputs else bundle / 'inputs')
    elif args.replay == 'run':
        return replay_all(bundle, work)
    elif args.replay == 'job':
        return replay_job(bundle, work, args.job, args.job_cores)
    else:
        return verify(bundle, work)
    return 0
