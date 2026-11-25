"""The same three operations serve Python and MCP."""
from datetime import datetime, timezone
from contextlib import contextmanager, nullcontext
from copy import copy, deepcopy
import json
import os
from pathlib import Path
import shutil
import socket
import threading
import time
import yaml

from hicagent_config import Config

from .gap_script import run_gap_hint, script_step_hint
from .delivery import Delivery, DeliveryCollision, delivered_elsewhere, directory as delivery_directory, file_digest, file_stats, folder as delivery_folder, known_files, reshape
from .dataset import Dataset
from . import __version__, engine_commit
from .library import bind_scripts, load, module_at
from .runners import check_runner_paths
from .schema import sha256_file, sha256_json
from .workspace.store import Store, dumps, write_json, write_text

ROOT = Path(__file__).resolve().parents[2]
# The engine's readable delivery record in each delivered directory.
ENGINE_NOTES = 'engine-notes.md'
# The run statuses that deliver files: a partial run (failure.py) delivers what it computed.
DELIVERING = ('completed', 'partial')
_WORKSPACE_LOCKS = {}
_WORKSPACE_LOCKS_GUARD = threading.Lock()


def lifecycle_owner():
    owner = {'host': socket.gethostname(), 'pid': os.getpid()}
    try:
        owner['start'] = Path('/proc/self/stat').read_text().rsplit(')', 1)[1].split()[19]
    except OSError:
        pass
    return owner


def _owner_alive(owner):
    if not owner:
        return False
    if owner.get('host') != socket.gethostname():
        return True  # another engine host cannot be pronounced dead locally
    try:
        os.kill(owner['pid'], 0)
        if owner.get('start'):
            try:
                start = Path(f"/proc/{owner['pid']}/stat").read_text().rsplit(')', 1)[1].split()[19]
            except FileNotFoundError:
                return False
            if start != owner['start']:
                return False
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
# Caller-written prose under result/ is delivered as an attachment, never computed.
ATTACHMENT_SUFFIXES = ('.md', '.txt')
ENGINE_RECORDS = ('index.json in the delivery directories (per-file list, object IDs, sha256), provenance.json (parameters used, checks, input objects and per-file basis) '
                  'and receipt.json (a copy of this run\'s receipt), one of each at the top of this run\'s directory result/<template name>/, as well as README.md (the run-level notes in result/<template name>/README.md; the README.md of each step directory covers only that step\'s tables, columns, main result and parameters used), parameters.tsv (the step\'s parameters used, computed settings and balancing choice, columns step/param/value/source) and '
                  + ENGINE_NOTES + ' (the full record) are records the engine writes, not script products; '
                  'they need not go into a script\'s own answer basis. When a script delivers a file of the same name, the engine does not overwrite it and the record points to the workspace receipt instead.')
NO_RUN = ('detail needs run_id or plan_id: every run, compose and explain reply carries the run_id or plan_id; '
          'run(...) or compose(...) makes a run.')
PUBLIC = ('status', 'run_id', 'request_id', 'plan_id', 'query', 'asset_set', 'outputs', 'how', 'checks', 'values',
          'errors', 'needs', 'hint', 'saved_as', 'progress', 'delivery', 'receipt_path', 'delivery_info', 'basis', 'deliverables', 'methodology', 'judgment', 'saved_asset', 'query_used', 'engine_version', 'engine_commit', 'papers', 'question', 'will_not_produce', 'asset_coverage', 'reuse_warnings', 'unavailable_components', 'unavailable', 'failed_steps', 'without', 'preconditions', 'replicate_notes', 'pairing_notes', 'unmet_needs', 'switched_single', 'single_sample', 'dataset_notes', 'skipped', 'text_warnings', 'vector_choices', 'delivery_folder', 'delivery_directory', 'delivery_note', 'delivers', 'cards', 'cards_error',
          'earlier_objects', 'earlier_differences')


PLAN_STEP_NOTE_SEPARATOR = ' · '


def plan_line(row, note=''):
    """One compiled step as the agent checks it: `id = verb(slot<-source) each x ×jobs`."""
    incoming = row.get('in') or {}
    pairs = incoming.items() if isinstance(incoming, dict) else ((None, v) for v in incoming)
    from .compiler import binding_text
    args = ', '.join(f'{k}<-{binding_text(v)}' if k and k != v else binding_text(v) for k, v in pairs)
    jobs = (row.get('reuse') or {}).get('total')
    method = row.get('method_route') or (row.get('params') or {}).get('method')
    action = row.get('operator') or 'script ' + str(row.get('script'))
    return (f"{row['id']} = {action}" + (f"[{method}]" if method else "") + f"({args})"
            + (f" each {row['for_each']}" if row.get('for_each') else '') + (f' ×{jobs}' if jobs else '')
            + (PLAN_STEP_NOTE_SEPARATOR + note if note else ''))


def memory_plan(steps):
    """The run's memory limit, admission mode, and jobs whose memory estimate exceeds the limit."""
    from hicagent_config import Config
    from .executor import execution_memory_limit, memory_admission
    limit, source = execution_memory_limit(Config())
    admit_by_memory, _ = memory_admission()
    jobs = [{'step': row['id'], 'job': row['memory'].get('job', 0), 'gb': row['memory']['gb'],
             'source': row['memory']['source']} for row in steps if row.get('memory')]
    return {'limit_gb': limit, 'limit_source': source, 'admission': 'on' if admit_by_memory else 'off',
            'largest': max(jobs, key=lambda row: row['gb'], default=None),
            'over_limit': [row for row in jobs if limit is not None and row['gb'] > limit]}


def used_papers(lib, receipt):
    """The literature keys (measures/*.yaml source.paper, deduplicated, in first-use order) of the measures whose
    tables this run delivered; references/papers/<key>.yaml in the library has each key's full citation."""
    from .compiler import measure_registry
    from .delivers import delivered_measures
    registry = measure_registry(lib)
    keys = []
    for measure in delivered_measures(receipt.get('delivers') or []):
        paper = ((registry.get(measure) or {}).get('source') or {}).get('paper') or []
        keys.extend([paper] if isinstance(paper, str) else paper)
    return list(dict.fromkeys(k for k in keys if isinstance(k, str)))


def verdict_cards(receipt, lib, q, dataset, delivery_dir):
    """The asset set's verdict cards (assetset.yaml `cards: <file>`, its cards(receipt, query, conditions, root)):
    the run's first layer for a set that registers its measures. The generator returns the page, or
    {'page': first screen, 'measures': {measure: full card}, 'legend': …}: the page answers the run, the full cards
    stay in the receipt (card_details) for detail(section="cards", measure=…). A card generator that fails leaves
    the run without cards: its reply says why (cards_error) and which detail sections hold the tables."""
    from .failure import failure_banner
    banner = failure_banner(receipt)
    failed = receipt.get('failed_steps') or []
    if banner:
        receipt['cards'] = banner
    # The shipped card generator's failure-specific cards describe internal faults. Input/execution errors
    # appear in the engine banner and missing-delivery records instead.
    card_failures = [row for row in failed if row.get('fault', 'internal') == 'internal' and row.get('measures')]
    card_receipt = dict(receipt, failed_steps=card_failures)
    try:
        conditions = {name: s.get('condition') for name, s in dataset.samples.items()}
        out = module_at(lib.root / lib.manifest['cards']).cards(card_receipt, q, conditions, delivery_dir, dataset)
        if isinstance(out, dict):
            receipt['card_details'] = {k: v for k, v in out.items() if k != 'page'}
            out = out['page']
        if out:
            from .plan_cost import cost_lines
            costs = '\n'.join(cost_lines(receipt))
            receipt['cards'] = '\n\n'.join(filter(None, (banner, costs, out)))
    except Exception as exc:  # noqa: BLE001  the run's results stand; only the card page is missing
        receipt['cards_error'] = f'{type(exc).__name__}: {exc}'


def step_skeletons(lib, store, compiled, asked, rows):
    """The script step beside a measure, ready to fill (step_skeleton): for a page about one measure that did not compile
    (`compiled['step_skeleton']`), and for each not_planned part that has candidates, the first candidate's (`row['step_skeleton']`).
    The whole script is written to <workspace>/drafts/<measure>-step.py; the page shows the first 600 characters of the flow."""
    from .step_skeleton import build, write
    from .catalog import _of
    from pathlib import Path as _P
    cat = _of(lib)
    types = {e['name']: (e.get('spec') or {}).get('type') for e in (cat.vocab['inputs'] if cat else [])}
    types = {k: (v if isinstance(v, str) else ' or '.join(v)) for k, v in types.items() if v}
    ports = compiled.get('measure_ports') or {}

    def one(measure, params, missing):
        made = build(measure, params, missing, compiled.get('inputs'), store, ports, types)
        root = _P(store.root)
        root = root.parent if root.name.startswith('.preview-') else root      # the workspace, not its disposable preview
        path = write(root, measure, made['script'])
        return {'measure': measure, 'text': made['page'], 'file': str(path)}
    if len(asked) == 1 and (compiled.get('errors') or compiled.get('needs')):
        missing = [e['where'].removeprefix('params.') for e in compiled.get('errors') or [] if e.get('where', '').startswith('params.')]
        missing += [n['param'] for n in compiled.get('needs') or [] if n.get('param')]
        order = {'caller': 0, 'data': 1, 'dataset': 1}
        resolved = sorted((r for r in (compiled.get('how') or {}).get('params') or []
                           if isinstance(r, dict) and r.get('name') != 'measures' and r.get('from') in order
                           and r.get('value') not in (None, [], {}, '') and r['name'] not in missing),
                          key=lambda r: order[r['from']])
        compiled['step_skeleton'] = one(asked[0], {r['name']: r['value'] for r in resolved}, list(dict.fromkeys(missing)))
    for row in rows or []:
        # the first candidate the plan does not already compute (one it computes only has to be named for the part)
        if row.get('status') == 'not_planned' and (first := next((c for c in row.get('candidates') or [] if not c.get('in_plan')), None)):
            row['step_skeleton'] = one(first['measure'], {}, [])


def public_receipt(receipt):
    out = {k: receipt.get(k) for k in PUBLIC}
    for field in ('step_owners', 'step_items', 'definitions', 'measure_ports', 'comparison', 'published_measures', 'count_matrix_hint', 'unread_inputs', 'step_skeleton'):
        if receipt.get(field):
            out[field] = receipt[field]
    if receipt.get('previous_run'):
        out['previous_run'] = receipt['previous_run']
    if receipt.get('replay'):
        out['replay'] = receipt['replay']
    if not receipt.get('plan_only') and not receipt.get('plan'):
        # a run's reply says which parts it did not give whole (the plan page and the README already do), in the caller's words
        from .planner.coverage import short_rows
        if short := short_rows(receipt.get('coverage')):
            out['coverage'] = [{k: row.get(k) for k in ('part', 'status', 'result', 'reason', 'give')} for row in short]
    if receipt.get('plan_only'):
        out['plan_only'] = True
        if receipt.get('will_not_produce'):
            hint = script_step_hint(receipt.get('gap_inputs') or [])
            out['will_not_produce'] = [
                {**row, 'fix': ' '.join(filter(None, [row.get('fix'), hint]))}
                for row in receipt['will_not_produce']]
            out['text_warnings'] = [*(receipt.get('text_warnings') or []), {'hint': hint}]
    if receipt.get('status') in ('failed', 'partial'):
        errors = []
        for error in receipt.get('errors') or []:
            step = error.get('where', '').removeprefix('steps.')
            if error.get('where', '').startswith('steps.') and not error.get('without'):
                hint = run_gap_hint(receipt, step)
                original = error.get('hint') or receipt.get('hint')
                error = {**error, 'hint': '\n'.join(filter(None, [original, hint]))}
            errors.append(error)
        out['errors'] = errors
    if receipt.get('status') in ('partial', 'failed') and receipt.get('failed_steps'):
        # a failed step with a fallback (`without`) is not a gap; the others get the script-step pointer
        out['failed_steps'] = [
            row if row.get('without') else
            {**row, 'error': '\n'.join(filter(None, [row.get('error'), run_gap_hint(receipt, row['step'])]))}
            for row in receipt.get('failed_steps') or []]
    if receipt.get('plan'):
        out['plan'] = receipt['plan']
        out['plan_inputs'] = receipt.get('plan_inputs', {})
        out['memory_plan'] = receipt.get('memory_plan')
        if receipt.get("plan_costs"):
            out["plan_costs"] = receipt["plan_costs"]
        # the measures left out and the same-depth checks off
        out['depth_plan'] = receipt.get('depth_plan')
        out['depth_reads'] = receipt.get('depth_reads')
        out['label_plan'] = receipt.get('label_plan')
        out['off_measures'] = receipt.get('off_measures')
        out['coverage'] = receipt.get('coverage')
        out['used_registered'] = receipt.get('used_registered')
        if receipt.get('method_choices'):
            out['method_choices'] = receipt['method_choices']
    if receipt.get('literal_warnings'):
        out['literal_warnings'] = receipt.get('literal_warnings_summary', receipt['literal_warnings'])
        if receipt.get('literal_warnings_detail'):
            out['literal_warnings_detail'] = receipt['literal_warnings_detail']
    if receipt.get('external_sets'):
        out['external_sets'] = receipt['external_sets']
    if receipt.get('inputs_matched'):
        out['inputs_matched'] = receipt['inputs_matched']
    if receipt.get('composed'):
        out['composed'] = receipt['composed']
    grouped = {}
    # receipt['checks'] is in completion order, which varies from run to run: read it in a fixed order, so the summary
    # (the first row's line, and its result unless another row overrides it) is the same for the same rows
    for row in sorted(receipt.get('checks', []), key=lambda r: (r['check'], str(r.get('step') or ''),
                                                                str(r.get('item') or ''), str(r.get('line') or ''))):
        name = row['check']
        if name not in grouped:
            grouped[name] = {'check': name, 'result': row['result'], 'line': row.get('line', '')}
            if name == 'assembly':
                # the compile-time stop's page reads the sets, the matrices' assembly and the fix (mcp_server.assembly_lines)
                grouped[name].update({k: row[k] for k in ('matrices', 'sets', 'past_end', 'hint') if k in row})
        elif row['result'] == 'mismatch':
            grouped[name].update(result='mismatch', line=row.get('line', ''))
        elif row['result'] == 'missing':
            grouped[name]['line'] += '; ' + row.get('line', '')
        elif row['result'] == 'unchecked' and grouped[name]['result'] != 'mismatch':
            # a unit not checked keeps the summary from reading pass, whichever row came first
            if grouped[name]['result'] == 'pass':
                grouped[name]['result'] = 'unchecked'
            grouped[name]['line'] += '; some units not checked'
        if row['result'] == 'mismatch' and 'stop_row' not in grouped[name]:
            # the stop page says where it stopped and what to do (mcp_server.stop_page): the first mismatch's step, its
            # title and hint
            grouped[name]['stop_row'] = True
            grouped[name].update({k: row[k] for k in ('step', 'item', 'title', 'hint') if row.get(k)})
        if row.get('withheld_detail'):
            # the step left these units out (checks.withheld_lines, on top of the answer like an accepted check)
            grouped[name].setdefault('withheld_details', []).append(row['withheld_detail'])
        if row.get('accepted'):
            grouped[name]['accepted'] = True
            if row.get('accepted_detail'):
                # the reply without cards says it on top (mcp_server.wire, checks.accepted_lines)
                grouped[name].setdefault('accepted_details', []).append(row['accepted_detail'])
    for row in grouped.values():
        row.pop('stop_row', None)
    out['checks'] = list(grouped.values())
    return out


def previous_comparison(path, lib, name, rows):
    """This run against the previous request's latest run of the same template (planning.history): the values
    its caller set that this run kept, the values that differ, and those set then and left to the default now. None without one."""
    from .planning import DEFAULT_SOURCES, history
    same = [run for run in history(path, lib) if run['query'] == name]
    if not same:
        return None
    before = {p['name']: p for p in same[-1]['params']}
    now = {r['name']: r for r in rows if r['name'] in before}
    chosen = [n for n in now if before[n]['from'] not in DEFAULT_SOURCES]
    return {'run_id': same[-1]['run_id'], 'query': name,
            'kept': [{'name': n, 'value': now[n]['value']} for n in chosen if now[n]['value'] == before[n]['value']],
            'changed': [{'name': n, 'before': before[n]['value'], 'now': now[n]['value']} for n in now
                        if now[n]['value'] != before[n]['value'] and now[n]['from'] not in DEFAULT_SOURCES],
            'dropped': [{'name': n, 'before': before[n]['value']} for n in chosen
                        if now[n]['value'] != before[n]['value'] and now[n]['from'] in DEFAULT_SOURCES]}


def plan_identity(compiled):
    """What the compiled plan does, independent of what the result store already holds: steps (without their
    reuse status or their memory estimate), selected inputs, outputs and values. The same base and overrides give the
    same identity. The memory estimate (compiler, hicagent.memory) sizes a job by what the store holds when it is
    compiled, so a plan validated before an earlier run in the same workspace would otherwise read as changed."""
    steps = [{k: v for k, v in step.items() if k not in ('reuse', 'memory')} for step in compiled.get('steps', [])]
    return sha256_json(dict(steps=steps, inputs=compiled.get('inputs', {}), outputs=compiled.get('outputs', {}),
                            params=compiled.get('params', {})))


def _dispatch_identity(plan, candidates):
    identity = plan_identity(plan)
    if candidates:
        return sha256_json([identity, {step: item['revision'] for step, item in candidates.items()}])
    return identity


def _execution_matches(plan, library):
    from .execution_identity import step_execution_identity

    config = Config()
    identities = {}
    for step in plan['steps']:
        if 'execution' not in step:
            continue
        environment = step['spec'].get('environment')
        cuda = step['spec'].get('execution', {}).get('cuda', False)
        key = environment, cuda
        if key not in identities:
            identities[key] = step_execution_identity(config, library, environment, cuda=cuda)
        if step['execution'] != identities[key]:
            return False
    return True


def _compile_record(reason, seconds):
    return {'status': 'recompiled', 'reason': reason, 'seconds': seconds} if reason else {'status': 'reused'}


def step_reuse(receipt):
    """Logical steps of an executed run, split into those with any job computed now and those wholly reused."""
    jobs = {}
    for row in receipt.get('steps', []):
        jobs.setdefault(row['id'], []).append(bool(row.get('reused_from')))
    return ([s for s, reused in jobs.items() if not all(reused)], [s for s, reused in jobs.items() if all(reused)])


class Workspace:
    def __init__(self, dataset, root=None, assets_dir=None, registry_dir=None, previous=None, asset_sets=None):
        # previous: the history.jsonl of the one earlier request planning may draw on; None = no history.
        self.previous = previous
        config = Config()
        self.dataset = Dataset(dataset, registry_dir or config.registry)
        # The asset repository (its sets/ hold the named sets) and the sets enabled
        # (config asset_sets / HICAGENT_ASSET_SETS; names or directories), hicagent.library.sets.
        assets_dir = assets_dir or config.path('assets')
        self.assets_dir = Path(assets_dir or ROOT / 'assets')
        from .library.sets import requested_sets
        self.asset_sets = list(asset_sets) if asset_sets is not None else requested_sets(config)
        self.store = Store(root or config.workspaces / dataset)
        with _WORKSPACE_LOCKS_GUARD:
            self._lifecycle_lock = _WORKSPACE_LOCKS.setdefault(self.store.root.resolve(), threading.RLock())
        self._library_context = threading.local()
        self._preview = False
        from .assembly_check import load_candidates
        from .workspace.registry import registered_library
        try:
            active, _ = registered_library(self.store, self.assets_dir, self.asset_sets, bootstrap=False)
        except FileNotFoundError:
            self.dataset.assembly_check = {}
        else:
            self.dataset.assembly_check = load_candidates(active / 'references')
        overlay = self.store.root / 'external_sets.json'
        if overlay.exists():
            self.dataset.external_sets.update(json.loads(overlay.read_text()))
        self._changes = threading.Condition()
        self._threads = {}
        self._top_readme = {}    # run id -> the README part of a step directory at the top of the run folder (_deliver)
        self._failed_early = {}   # run id -> Event set when a job failed and the run is failed while others still run
        with self._lifecycle_lock:
            self._repair_lifecycle_links()
        write_json(self.store.root / 'dataset.json', {'name': dataset, 'registry_sha256': sha256_file(self.dataset.path)})

    @property
    def local(self):
        """This workspace's writable layer, kept beside its run history."""
        return self.store.root / 'local'

    def _preflight(self):
        """Once per call, before any compilation or step: the image runner binds this workspace and the scratch folder
        into its worker, so a folder Apptainer cannot bind (under /dev/shm) is refused here with the path and the fix."""
        if not self._preview:
            check_runner_paths(Config(), self.store.root)

    def library(self):
        from .workspace.registry import registered_library
        from .assembly_check import load_candidates
        lib = getattr(self._library_context, 'pinned', None)
        if lib is None:
            root, record = registered_library(self.store, self.assets_dir, self.asset_sets)
            lib = load(root, self.local, record)
        self.dataset.assembly_check = load_candidates(lib.root / 'references')
        return lib

    @contextmanager
    def preview(self):
        """Compile against disposable imports without publishing workspace objects."""
        from .workspace.preview import preview_store
        lib = self.library()
        with preview_store(self.store) as store:
            workspace = copy(self)
            workspace.dataset = deepcopy(self.dataset)
            workspace.store = store
            workspace._preview = True
            workspace._library_context = threading.local()
            workspace._library_context.pinned = lib
            workspace._carry_confirmed = self._carry_confirmed
            workspace._like_base = self._like_base
            yield workspace

    @contextmanager
    def _protocol_session(self):
        # A confirmation and its execution use the same immutable asset revision.
        # Registration after this snapshot affects the next request.
        with self._lifecycle_lock:
            previous = getattr(self._library_context, 'pinned', None)
            self._library_context.pinned = self.library()
            try:
                yield
            finally:
                self._library_context.pinned = previous

    def ask(self, question, request, *, query=None, params=None):
        from .runtime_protocol import RuntimeProtocol
        with self._protocol_session():
            return RuntimeProtocol(self).ask(question, request, query=query, params=params)

    def explain(self, **invocation):
        from .runtime_protocol import RuntimeProtocol
        with self._protocol_session():
            return RuntimeProtocol(self).explain(**invocation)

    def run_plan(self, plan_id, choices=None, *, wait=None):
        from .runtime_protocol import RuntimeProtocol
        with self._protocol_session():
            result = RuntimeProtocol(self).run_confirmed(plan_id, choices, wait=0)
        # The worker finalizes lifecycle rows under the same lock. Wait only
        # after submission releases it so synchronous callers cannot deadlock.
        if result.get('status') == 'running' and wait != 0:
            self.join_run(result['run_id'], wait)
            result = self.refresh_plan(plan_id)
        return result

    def refresh_plan(self, plan_id):
        from .runtime_protocol import RuntimeProtocol
        with self._lifecycle_lock:
            return RuntimeProtocol(self).refresh(plan_id)

    def register_assets(self, source=None):
        from .workspace.registry import register_assets
        with self._lifecycle_lock:
            if source is not None and Path(source).resolve() != self.assets_dir.resolve():
                raise ValueError('Register this workspace\'s configured asset source; open another workspace to use a different source.')
            record = register_assets(self.store, self.assets_dir, self.asset_sets)
            self.library()
            return record

    def register_operator(self, manifest, *, replace=False):
        from .library import register_operator
        with self._lifecycle_lock:
            record = register_operator(self.library(), manifest, replace=replace)
            if 'name' in record:
                self.store.put_record('operators', record['name'], record)
            return record

    def _link_lifecycle(self, receipt, lifecycle):
        if not lifecycle:
            return
        receipt.update({key: lifecycle.get(key) for key in ('request_id', 'plan_id')})
        # Write the receipt first: its IDs repair a crash before the plan update.
        self.store.write_receipt(receipt)
        plan = self.store.get_record('plans', lifecycle['plan_id'])
        if plan is None:
            raise ValueError('No such lifecycle plan')
        plan.update(run_id=receipt['run_id'], status=receipt['status'])
        self.store.put_record('plans', plan['plan_id'], plan)
        if lifecycle.get('request_id'):
            request = self.store.get_record('requests', lifecycle['request_id'])
            if request.get('latest_plan_id', plan['plan_id']) != plan['plan_id']:
                return
            request.update(run_id=receipt['run_id'], status=receipt['status'])
            self.store.put_record('requests', request['request_id'], request)

    def _repair_lifecycle_links(self):
        pending = {row['plan_id']: row for row in self.store.list_records('plans')
                   if row.get('status') == 'running' or row.get('run_id')}
        if not pending:
            return
        for path in (self.store.root / 'runs').glob('*/receipt.json'):
            receipt = self.store.read_receipt(path.parent.name)
            if receipt.get('plan_id') in pending:
                owner = pending[receipt['plan_id']].get('owner')
                if receipt.get('status') == 'running' and owner and not _owner_alive(owner):
                    receipt.update(status='interrupted', finished=datetime.now(timezone.utc).isoformat())
                    receipt.setdefault('errors', []).append({'where': 'runtime', 'what': 'The execution engine stopped before finishing this run.'})
                self._link_lifecycle(receipt, receipt)
                self.refresh_plan(receipt['plan_id'])
                pending.pop(receipt['plan_id'])
        for plan_id, plan in pending.items():
            if plan.get('status') == 'running' and not _owner_alive(plan.get('owner')):
                plan.update(status='interrupted', refusal={'code': 'interrupted_submission',
                            'message': 'The previous engine stopped before creating a run receipt; explain again.'})
                self.store.put_record('plans', plan_id, plan)
                if plan.get('request_id'):
                    request = self.store.get_record('requests', plan['request_id'])
                    if request.get('latest_plan_id', plan_id) == plan_id:
                        request.update(status='interrupted')
                        self.store.put_record('requests', request['request_id'], request)

    def _check_local_name(self, name):
        if (self.library().root / 'queries' / name / 'query.yaml').exists():
            raise ValueError(f'{name!r} has the same name as a template in the asset set; choose another name (the flow\'s name, or name= of run)')

    def find(self, question='', shown=None):
        """The asset set's find page for this request (finding.find; shown: the caller's per-conversation memo of the
        lists already given)."""
        from .finding import find
        return find(self.library(), self.dataset, store=self.store, question=question, previous=self.previous, shown=shown)

    def describe(self, name):
        """The page of a registered name, or of each name of a list (finding.describe)."""
        from .finding import describe
        return describe(self.library(), self.dataset, name, store=self.store)

    def catalog(self, kind, family=None, needs=None, verdict=None, keywords=None):
        """The asset set's list of measures or of questions (finding.listing): everything in a fixed order, the
        optional filters narrow it; over the page budget it folds to one line per family."""
        from .finding import listing
        return listing(self.library(), self.dataset, kind, family=family, needs=needs, verdict=verdict, keywords=keywords)

    def compose(self, measures=None, qualifiers=None, overrides=None, params=None, provide=None, plan_only=False,
                accept=None, wait=None, question=None, name=None, external_sets=None, preset=None, base=None, add=None,
                drop=None, comparison=None, parts=None):
        """The short way to write a plan by measure names: the asset set's composer generates the query in memory
        (composing.py), and it takes the one lifecycle of run: plan_only=True explains it (the measures, shared and
        reused steps, every value and its source, and a plan_id for run(plan_id=...)); without plan_only the explained
        plan runs at once. preset: a named parameter set of the asset set (e.g. custardpy_defaults); params given here
        win over it. base: a scientific question whose measure list the composition starts from, with add (measure
        names) and drop (its measures left out); what it gives beyond its measures (endpoints, its defaults and
        limits) is kept, and the receipt says derived_from (composing.from_base)."""
        from . import catalog, composing
        from .planner import coverage
        parts = coverage.check_parts(parts)
        lib = self.library()
        if base is not None:
            if measures:
                raise ValueError('give base= with add=/drop=, or measures= without base, not both')
            measures, qualifiers, overrides, carried = composing.from_base(lib, base, add, drop, qualifiers, overrides)
            derived = {'base': base, 'add': list(add or []), 'drop': list(drop or [])}
        elif add or drop:
            raise ValueError('add= and drop= change a base question\'s measures: give base= too (or name every measure in measures=)')
        else:
            carried, derived = None, None
        if not measures:
            raise ValueError('compose needs measures=[names] or base=question name')
        if comparison:
            carried = {**(carried or {}), 'comparison': comparison}
        # <measure>@<variant>: the measure with that registered variant (as preset=<variant>); an unknown one is refused
        from .measure_schema import split_variants
        asked = list(measures)
        measures, chosen, refused = split_variants(lib.root, measures, preset)
        if refused:
            return {'status': 'needs_input', 'errors': refused, 'composed': {'measures': asked},
                    'hint': 'name a registered variant as <measure>@<variant>, or the measure alone for its default.'}
        preset = chosen or preset
        # a part whose target cannot be resolved adds no measure for it (the composer reads `unresolved`; the plan says what to give)
        from .planner import part_targets
        cut = part_targets.unresolved_parts(parts, self.dataset, external_sets) if parts else set()
        request = composing.request_of(measures, qualifiers, overrides, name, question, derived, carried,
                                       [{**p, 'unresolved': True} if i in cut else p for i, p in enumerate(parts)] if parts else parts)
        out = composing.generate(lib, request)
        if out['problems']:
            hint = ('use measure names as registered (catalog(kind="measures") lists them all); '
                    'measures not implemented cannot be composed yet.')
            if any(row['what'] in ('not registered', 'registered as not implemented') for row in out['problems']):
                from .earlier_objects import resolve_call
                _, _, _, records, _ = resolve_call(self.store, provide, external_sets, self.dataset.external_sets)
                hint += '\n' + script_step_hint(row['object'] for row in records if row.get('run'))
            return {'status': 'needs_input', 'errors': composing.errors(out), 'composed': request, 'hint': hint}
        params, notes, problems = catalog.switch_values(lib, params)
        # the switches the composer turned on for named measures, unless the caller set them
        notes = [x['note'] for x in out.get('switched_on') or [] if x['switch'] not in (params or {})] + notes
        # a shared runtime slot the named measures declare differently, unless the caller gives it (D109)
        problems = [{'where': f"params.{x['param']}", 'what': x['what'], 'hint': x['hint']}
                    for x in out.get('choices_refused') or [] if x['param'] not in (params or {})] + problems
        if problems:
            return {'status': 'needs_input', 'errors': problems, 'composed': request,
                    'hint': 'write a switch as [enabled] or []; write list parameters such as set names and conditions as a list of names.'}
        flow = {**out['flow'], 'composition': dict(request=request, notes=notes,
                **({'preset': preset} if preset else {}), **{k: out[k] for k in ('entries', 'added', 'families', 'resolved', 'ports')},
                **({'part_measures': out['part_measures']} if out.get('part_measures') else {}))}
        return self.run(flow=flow, params=params, provide=provide, accept=accept, question=question,
                        external_sets=external_sets, plan_only=plan_only, wait=wait, parts=parts)

    def run(self, query=None, flow=None, params=None, provide=None, plan_only=False,
            accept=None, wait=None, question=None, name=None, external_sets=None, like=None, parts=None):
        """Run a template or a flow through the one lifecycle: plan_only=True explains it (the receipt of the compile
        and a plan_id for run(plan_id=...)); without plan_only the explained plan runs at once."""
        return self._submit(dict(query=query, flow=flow, params=params, provide=provide, accept=accept, question=question,
                                 name=name, external_sets=external_sets, like=like, parts=parts), plan_only, wait)

    def _submit(self, invocation, plan_only, wait):
        """Explain the invocation; a preview returns the explained receipt with its plan_id, a direct call confirms the
        plan it just explained (an unresolved one is answered as it is: errors, needs, checks to accept)."""
        record = self.explain(**invocation)
        if plan_only or record['status'] != 'ready':
            return {**record['receipt'], 'plan_id': record['plan_id'], 'request_id': record['request_id']}
        return self.run_plan(record['plan_id'], wait=wait)

    def _run(self, query=None, flow=None, params=None, provide=None, plan_only=False,
             accept=None, wait=None, question=None, name=None, external_sets=None, like=None,
             lifecycle=None, capture_input_freshness=None, parts=None):
        """Compile and dispatch a registered query or flow for RuntimeProtocol."""
        from .planner import coverage
        parts = coverage.check_parts(parts)
        self._preflight()
        if plan_only and not self._preview:
            with self.preview() as preview:
                if capture_input_freshness:
                    preview._compile_objects = sha256_json(self.store.objects())
                result = Workspace._run(preview, query=query, flow=flow, params=params, provide=provide, plan_only=True,
                                        accept=accept, question=question, name=name, external_sets=external_sets,
                                        like=like, parts=parts,
                                        capture_input_freshness=capture_input_freshness)
                receipt = preview.store.read_receipt(result['run_id'])
                if receipt.get('kept_declarations'):
                    # the declarations of the call that were not refused stay in the workspace, so the call that fixes the
                    # refused one need not send them again (a plan that compiles is published only when it runs)
                    preview.store.publish()
                    self.dataset.external_sets.update(preview.dataset.external_sets)
                # Retain the explanation and its private, unpublished compile artifacts.
                original = preview.store.root / 'runs' / receipt['run_id']
                target = self.store.root / 'runs' / receipt['run_id']
                shutil.copytree(original, target, copy_function=os.link)
                if receipt.get('literal_warnings_detail'):
                    receipt['literal_warnings_detail']['path'] = str(target / 'literal-warnings.json')
                self.store.write_receipt(receipt)
                return public_receipt(receipt)
        from .compiler import compile_query
        from .executor import execute
        delivery_dir = Path.cwd()
        compile_started = time.monotonic()
        lib = self.library()
        base, based = None, None
        written = self._flow_document(flow) if flow else None
        if like:
            base = self._like_base(lib, like, query or (written and written['name']))
            if not query and not flow:
                query, flow = (None, base['source']) if base['flow'] else (base['query'], None)
                written = self._flow_document(flow) if flow else None
            provide = {**(base.get('provide') or {}), **(provide or {})}
            external_sets = {**(base.get('external_sets') or {}), **(external_sets or {})} or None
            parts = parts if parts is not None else base.get('parts')      # the parts of the call replayed, as it gave them
            accept = accept if accept is not None else base.get('accept')
        # checks the dataset's registry accepts by default (defaults.accept) join the call's own; the receipt keeps the
        # call's accept as it was and says which acceptances came from the registry (default_accept)
        caller_accept = list(accept or [])
        registered = list(self.dataset.defaults.get('accept') or [])
        default_accept = {c: 'the dataset registry (defaults.accept)' for c in registered if c not in caller_accept}
        accept = sorted({*caller_accept, *registered}) if registered else accept
        if bool(query) == bool(flow):
            raise ValueError('Give exactly one of query or flow')
        if query in lib.fragment_names:
            raise ValueError(f'{query} is a fragment and cannot be run on its own; use a template that includes it.')
        if query and query not in lib.queries:
            raise ValueError(unknown_template(lib, query))
        composition = None
        if flow:
            base_dir = delivery_dir if isinstance(flow, dict) else Path(flow).resolve().parent
            q = deepcopy(written)
            composition = q.pop('composition', None)
            if composition and composition.get('part_measures'):
                # the measures the call's parts added (compose select.part_measures): the lowering asks the composer again with
                # the flow's own measures and needs this to say who put them there
                q['part_measures'] = composition['part_measures']
            # A default written in the flow is the author's choice over the dataset's
            # same-named default; the saved query keeps that choice.
            for spec in q.get('parameters', {}).values():
                if 'default' in spec:
                    spec.setdefault('dataset_default', False)
        else:
            base_dir = lib.query_dir(query)
            q = lib.queries[query]
        from .planner.compose.lower import lower_measure_plan
        authored = q
        approved = self.store.get_record('plans', lifecycle['plan_id']) if lifecycle else None
        if approved:
            from .runtime_protocol import ProtocolError, RuntimeProtocol, _plan_hash, check_candidate_sources
        selections = set(params or {})
        if base:
            selections.update(p['name'] for p in base['params'] if self._caller_value(p.get('from', '')))
        try:
            lowering = lower_measure_plan(lib, authored, params=selections, provide=provide)
        except (OSError, ValueError, KeyError):
            if approved:
                check_candidate_sources(approved['fingerprints'])
            raise
        q = lowering.query
        if capture_input_freshness and lowering.candidates:
            from .confirmed_sources import candidate_sources
            from .plan_freshness import content
            candidate_files = {str(p): content(p) for p in candidate_sources(authored, lowering.candidates)}
        if base:
            chosen, dropped = self._replay_parameters(base['params'], q)
            based = {'run_id': base['run_id'], 'names': chosen.keys() - (params or {}).keys(),
                     'not_replayed': dropped, 'resolved': base['resolved']}
            params = {**chosen, **(params or {})}
        preset_errors, profile = [], None
        if composition and composition.get('preset'):
            from .catalog import preset_values
            values, notes, preset_errors = preset_values(lib, composition['preset'], q, composition)
            composition['notes'].extend(notes)
            # Resolve caller aliases before layering the call's values over the variant.
            profile = {'name': composition['preset'], 'values': values}
        # Confirmation compilation may import objects. Keep those writes private
        # until the exact dispatch plan and executable sources pass their guards.
        with self.preview() if lifecycle else nullcontext(self) as compilation:
            imported, import_errors = [], []
            # an earlier run's objects named in provide or external_sets (D77): object ids, used as they are
            from .earlier_objects import bind_provided_sets, inputs_taking, resolve_call
            provided, earlier, file_sets, earlier_records, earlier_errors = resolve_call(
                compilation.store, provide, external_sets, compilation.dataset.external_sets)
            params, carried = self._carry_confirmed(q, dict(params or {}))
            from .plan_freshness import input_stats
            bindings = sha256_json([authored, params, provide, external_sets, provided, earlier, accept, profile,
                                    carried['run_id'], based and based['run_id']] + ([parts] if parts else []))
            saved = None
            recompile_reason = None
            if approved:
                snapshot = self.store.root / 'runs' / approved['explain_run_id'] / '.compilation'
                if (snapshot / 'plan.json').is_file():
                    saved = json.loads((snapshot / 'plan.json').read_text())
                if saved is None or saved['engine'] != engine_commit() or 'provided' not in saved:
                    recompile_reason = 'stored_compilation_unavailable'
                elif saved['objects'] != sha256_json(self.store.objects()):
                    recompile_reason = 'workspace_objects_changed'
                elif saved['bindings'] != bindings:
                    recompile_reason = 'workspace_bindings_changed'
                elif saved['file_stats'] != input_stats(approved['fingerprints']['files']):
                    recompile_reason = 'input_file_metadata_changed'
                elif not _execution_matches(saved['plan'], lowering.library):
                    recompile_reason = 'execution_environment_changed'
                elif (earlier_errors or
                      _plan_hash({**saved['plan'], 'plan_identity': _dispatch_identity(saved['plan'], lowering.candidates)})
                      != approved['compiled_plan_hash']):
                    recompile_reason = 'dispatch_identity_changed'
            if approved and recompile_reason is None:
                compiled, imported, provided = saved['plan'], saved['imported'], saved['provided']
                compilation.dataset.external_sets.update(compilation.store.restore_imports(snapshot))
                ids = list(dict.fromkeys(oid for group in compiled['inputs'].values() for oid in group))
                check_runner_paths(Config(), inputs=(compilation.store, lowering.library, ids))
                if compilation.dataset.file_errors(ids, compilation.store):
                    raise ProtocolError('stale_plan', 'inputs', 'A plan input changed; explain again.',
                                        recompile_reason='input_file_metadata_changed')
                compile_seconds = 0.0
            else:
                draft_errors = []
                if file_sets:
                    # a metric_table with a count_matrix and no path asks for a draft sample sheet; the draft is the answer
                    from .sample_sheet_draft import draft_sheets
                    reference = (params or {}).get('reference_condition') or compilation.dataset.defaults.get('reference_condition')
                    # a plan_only call compiles in a disposable preview store; the draft belongs to the workspace itself
                    live = getattr(self.store, '_live', self.store)
                    file_sets, draft_errors = draft_sheets(file_sets, compilation.dataset, live.root, reference)
                if file_sets:
                    from .importing import declare_sets
                    imported, import_errors = declare_sets(file_sets, compilation.dataset, compilation.store)
                provided, binding_errors = bind_provided_sets(
                    compilation.dataset, compilation.store, provided, earlier, imported, external_sets or {})
                compiled = compile_query(lib, compilation.dataset, compilation.store, authored, params=params, lowering=lowering,
                                         provide=provided, accept=accept or [], base=base_dir, earlier=earlier,
                                         profile=profile, parts=parts or None,
                                         compose_resolution=bool(composition) and not lowering.candidates)
                if parts is not None and 'coverage_ledger' in compiled:
                    from .finding import measure_candidates
                    compiled['coverage'] = coverage.rows_of(
                        compiled, parts, candidates=lambda words: measure_candidates(lib, compilation.dataset, words))
                from .importing import fold_consequences
                if compiled.get('errors') or compiled.get('needs'):
                    from .catalog import composes, count_matrix_hint, external_inputs
                    if composes(lib):
                        # a count matrix can stand in for the gene tables of changes: say how, when one of them is what is missing
                        slots = {n for n in (compiled.get('query') or {}).get('inputs') or {}}
                        bindings = {n: b for n, b in external_inputs(lib).items() if n in slots}
                        missing = [e.get('where', '').split('.', 1)[-1].split('.')[0] for e in compiled.get('errors') or []
                                   if e.get('where', '').startswith(('inputs.', 'params.'))]
                        missing += [n.get('param') or n.get('input') for n in compiled.get('needs') or []]
                        if hint := count_matrix_hint(bindings, [m for m in missing if m]):
                            compiled['count_matrix_hint'] = hint
                if compiled.get('errors'):
                    from .input_sources import with_sources
                    asked_measures = [m for m in (((composition or {}).get('request') or {}).get('measures')
                                                  or (compiled.get('params') or {}).get('measures') or []) if isinstance(m, str)]
                    hit, compiled['errors'] = with_sources(lib, compilation.dataset, compiled, asked_measures)
                    kept = [m for m in asked_measures if m not in hit]
                    if hit and kept:       # the request the other measures make, as the caller writes it
                        given = {k: v for k, v in (params or {}).items() if k != 'measures'}
                        compiled['without'] = (f"compose(measures={json.dumps(kept, ensure_ascii=False)}, "
                                               f"params={json.dumps(given, ensure_ascii=False, default=str)})")
                if composition and (compiled.get('errors') or compiled.get('needs') or compiled.get('coverage')):
                    try:
                        step_skeletons(lib, self.store, compiled,
                                       [m for m in (composition.get('request') or {}).get('measures') or [] if isinstance(m, str)],
                                       compiled.get('coverage'))
                    except Exception:      # noqa: BLE001  the skeleton is a help; the plan stands without it
                        compiled.pop('step_skeleton', None)
                compiled['errors'] = (draft_errors + import_errors + earlier_errors + preset_errors + binding_errors
                                      + fold_consequences(import_errors, compiled.get('errors', []), file_sets))
                if flow:
                    try:
                        self._check_local_name(name or q['name'])
                    except ValueError as exc:
                        compiled['errors'].append({'where': 'name', 'what': str(exc)})
                for row in compiled.get('how', {}).get('params', []):
                    if row['name'] in carried['names']:
                        row['from'] = 'previous segment ' + carried['run_id']
                    if based and row['name'] in based['names']:
                        row['from'] = 'previous run ' + based['run_id']
                compile_seconds = time.monotonic() - compile_started
            plan = compiled
            dispatch_identity = _dispatch_identity(plan, lowering.candidates)
            input_freshness = None
            if capture_input_freshness and not (compiled.get('errors') or compiled.get('needs')):
                input_freshness = capture_input_freshness(plan, compilation, lib, provided, imported=imported)
            if lifecycle:
                actual = {'plan_identity': dispatch_identity, 'how': compiled.get('how', {})}
                check_candidate_sources(approved['fingerprints'])
                if (compiled.get('errors') or compiled.get('needs') or
                        _plan_hash(actual) != approved['compiled_plan_hash']):
                    raise ProtocolError('changed_plan', 'plan', 'The dispatch plan changed after validation; explain again.',
                                        recompiled=_compile_record(recompile_reason, compile_seconds))
                from .confirmed_sources import ConfirmedSourceError, freeze_sources
                try:
                    plan, frozen_flow = freeze_sources(plan, self.store.root, asset_root=lib.root, fingerprints=approved['fingerprints'],
                                                       flow=flow, candidates=lowering.candidates)
                except ConfirmedSourceError as exc:
                    raise ProtocolError('stale_source', 'sources', str(exc),
                                        recompiled=_compile_record(recompile_reason, compile_seconds)
                                        if recompile_reason else None) from exc
                try:
                    RuntimeProtocol(self).validate_dispatch(approved, plan, compilation, lib, provide=provided, imported=imported)
                except ProtocolError as exc:
                    if recompile_reason:
                        exc.recompiled = _compile_record(recompile_reason, compile_seconds)
                    raise
                if recompile_reason is None and saved['objects'] != sha256_json(self.store.objects()):
                    raise ProtocolError('changed_plan', 'plan', 'Workspace objects changed during validation; explain again.',
                                        recompile_reason='workspace_objects_changed')
                compilation.store.publish()
                # in place: Dataset.external_sets is the registry's raw['external_sets'] (dataset.py), and a fresh read
                # of the registry and the overlay (runtime_protocol._registry_state) has both; rebinding left raw behind
                # and every later explain of this workspace was refused as a changed registry (Q15, coverage wave)
                self.dataset.external_sets.update(compilation.dataset.external_sets)
        version = (lib.query_version(authored, base=frozen_flow.parent if lifecycle and frozen_flow else base_dir, lowering=lowering)
                   if not compiled.get('errors') else None)
        lib = lowering.library
        from .importing import not_declared_notes
        run_id, path = self.store.new_run()
        receipt = {'status': 'running', 'run_id': run_id,
                   'query': {'name': q['name'], 'status': 'composed' if composition else lib.query_status(query, version=version) if query and version else 'candidate',
                             **({'layer': str(lib.local)} if query in lib.local_names else {}),
                             'version': version,
                             'limits': q.get('limits', [])},
                   'how': compiled.get('how', {}), 'outputs': [],
                   'checks': plan.get('checks', []), 'values': [],
                   'errors': compiled.get('errors', []), 'needs': compiled.get('needs', []),
                   'hint': '\n'.join(e['hint'] for e in compiled.get('errors', []) if e.get('hint')), 'saved_as': None, 'progress': {'steps_done': 0, 'steps_total': 0},
                   'steps': [], 'expanded': plan.get('steps', []),
                   'reuse_warnings': compiled.get('reuse_warnings', []),
                   'unavailable_components': compiled.get('unavailable_components', []),
                   'preconditions': compiled.get('preconditions', []),
                   'replicate_notes': compiled.get('replicate_notes', []),
                   'weights_recomputed': compiled.get('weights_recomputed', {}),
                   # the name a caller reads for each step and the measures each step feeds: the cards say a step by its quantity
                   'step_items': compiled.get('items', {}), 'step_owners': compiled.get('owners', {}),
                   'pairing_notes': compiled.get('pairing_notes', []),
                   'unmet_needs': compiled.get('unmet_needs', []), 'switched_single': compiled.get('switched_single', []), 'single_sample': compiled.get('single_sample'),
                   # the registry's note asks for groups (dataset.Dataset): said only while the call gives none
                   'dataset_notes': ([] if params.get('groups') or params.get('confirmed_groups') else getattr(self.dataset, 'notes', []))
                                    + compiled.get('rebalance_notes', []) + compiled.get('conversion_notes', [])
                                    + compiled.get('unconverged_notes', [])
                                    + not_declared_notes(imported),
                   'skipped': compiled.get('skipped', []),
                   'skipped_outputs': compiled.get('skipped_outputs', {}),
                   # steps that got no input file of the caller's (not_produced.py), and what this call will not produce
                   'empty_inputs': compiled.get('empty_inputs', {}),
                   **({'unread_inputs': compiled['unread_inputs']} if compiled.get('unread_inputs') else {}),
                   **({'count_matrix_hint': compiled['count_matrix_hint']} if compiled.get('count_matrix_hint') else {}),
                   **({'without': compiled['without']} if compiled.get('without') else {}),
                   **({'step_skeleton': compiled['step_skeleton']} if compiled.get('step_skeleton') else {}),
                   'skipped_steps': compiled.get('skipped_steps', {}),
                   'skipped_tables': compiled.get('skipped_tables', {}),
                   'will_not_produce': compiled.get('will_not_produce', []),
                   # the template's measures this call did not ask for (params.measures): not computed, not carded
                   'left_out_measures': compiled.get('left_out_measures', []),
                   # which depth branch each family computes and each measure's main number reads (depth_rule.py)
                   'depth_plan': compiled.get('depth_plan'),
                   # per delivered measure, the branch its main number reads and why ({branch: main|depth, reason});
                   # the verdict cards read it (assets/tools/cards.py _branch_of)
                   'depth_reads': compiled.get('depth_reads'),
                   # whether the sample labels are checked before a change is read, and why (label_rule.py)
                   'label_plan': compiled.get('label_plan'),
                   # the measures a switch of theirs leaves off in this plan, with the value that turns each on
                   'off_measures': compiled.get('off_measures', []),
                   # what each asked part gets (planned / partial / not_planned / not_available), summed from the plan's
                   # ledger of what is and is not produced, which is kept beside it (planner/coverage.py)
                   'coverage': compiled.get('coverage', []), 'coverage_ledger': compiled.get('coverage_ledger', []),
                   # the registered results the plan uses instead of computing them (compiler.used_registered)
                   'used_registered': compiled.get('used_registered', []),
                   'text_warnings': compiled.get('text_warnings', []),
                   'vector_choices': compiled.get('vector_choices', []),
                   'unused_params': compiled.get('unused_params', {}),
                   'switched_off_outputs': compiled.get('not_produced', {}),
                   # each include's parameter values by alias path: delivers' alias.name switches (missing_delivers)
                   'switch_scopes': compiled.get('switch_scopes', {}),
                   'started': datetime.now(timezone.utc).isoformat(), 'finished': None,
                   'compile_seconds': compile_seconds, 'compute_seconds': 0, 'dataset': self.dataset.name, 'library': lib.version,
                   'library_manifest_sha256': lib.manifest_sha256, 'library_commit': lib.commit,
                   # the engine release that ran this (the citable version with the query's own version)
                   'engine_version': __version__, 'engine_commit': engine_commit(),
                   # the request in the words the caller gave it (ask's question), for the delivery README
                   'question': question,
                   'asset_set': dict(name=lib.name, release=lib.release, environment=lib.environment),
                   'asset_sets': [{k: e[k] for k in ('name', 'release', 'version', 'revision')} for e in lib.sets],
                   'environment': sha256_file(ROOT / 'environment.lock.txt'),
                    # Parameters the template marks as its same-depth switches (depth_match: true).
                    'depth_switches': [n for n, spec in q.get('parameters', {}).items() if spec.get('depth_match')],
                    'call': dict(query=query, flow=str(frozen_flow) if lifecycle and frozen_flow else flow, provide=provide or {},
                                 external_sets=external_sets or {}, accept=caller_accept, like=based and based['run_id'],
                                 **({'parts': parts} if parts else {})),
                    'default_accept': default_accept,
                    'plan_identity': dispatch_identity}
        from .measure_evidence import plan_definitions
        definitions = plan_definitions(compiled, lib, lowering=lowering, named=query in lib.queries)
        if q.get('comparison'):
            receipt['comparison'] = q['comparison']
        if definitions:
            receipt['definitions'] = definitions
            receipt['measure_ports'] = compiled.get('measure_ports', {})
        if input_freshness is not None:
            receipt['input_freshness'] = input_freshness
        if approved:
            receipt['compiled_from'] = _compile_record(recompile_reason, compile_seconds)
            receipt['memory_plan'] = memory_plan(receipt['expanded'])
        if composition:
            off = {row['measure'] for row in compiled.get('off_measures', [])}
            inactive = {row['measure'] for row in compiled.get('left_out_measures', []) if not row['producing_steps']}
            hidden = set(composition['added']) & inactive
            hidden.update(entry['measure'] for entry in composition['entries']
                          if entry.get('side') and entry['measure'] in off)
            if hidden:
                entries = [entry for entry in composition['entries'] if entry['measure'] not in hidden]
                families = {family: [measure for measure in names if measure not in hidden]
                            for family, names in composition['families'].items()}
                composition = {**composition, 'entries': entries,
                               'added': [name for name in composition['added'] if name not in hidden],
                               'families': {family: names for family, names in families.items() if names}}
            ports = {}
            for logical, spec in lowering.ports.items():
                if 'output' in spec:
                    port = logical.rsplit('.', 1)[-1]
                    ports.setdefault(spec['measure'], {})[port] = spec['output']
            for export, spec in q['outputs'].items():
                source = spec['from']
                if isinstance(source, str):
                    alias, _, port = source.partition('.')
                    if alias in lowering.candidates:
                        measure = lowering.candidates[alias]['name']
                        ports.setdefault(measure, {})[port] = export
            receipt['composed'] = {**composition, 'ports': ports}
        if lowering.candidates:
            receipt['candidate_revisions'] = lowering.candidates
            if capture_input_freshness:
                receipt['candidate_files'] = candidate_files
        if imported:
            receipt['external_sets'] = imported
            if import_errors:      # a refused declaration refuses that item only: the others registered (importing.declare_sets)
                receipt['kept_declarations'] = [row['name'] for row in imported]
        if earlier_records:
            receipt['earlier_objects'] = inputs_taking(earlier_records, compiled)
        if receipt['will_not_produce'] and plan_only:
            receipt['gap_inputs'] = [*(compiled.get('cached_outputs') or []),
                                     *(row['object'] for row in earlier_records if row.get('run'))]
        if self.previous:
            receipt['previous_run'] = previous_comparison(self.previous, lib, q['name'], receipt['how'].get('params', []))
        if based:
            receipt['replay'] = {'run_id': based['run_id'], 'not_replayed': based['not_replayed'],
                                 **({'resolved': based['resolved']} if based['resolved'] else {})}
        blocking = [c for c in receipt['checks'] if c['result'] == 'mismatch' and not c.get('accepted')]
        if compiled.get('literal_warnings'):
            receipt['literal_warnings'] = compiled['literal_warnings']
            from .literal_hint import warning_summaries
            receipt['literal_warnings_summary'] = warning_summaries(receipt['literal_warnings'], lib.root)
            detail_path = path / 'literal-warnings.json'
            write_json(detail_path, receipt['literal_warnings'])
            receipt['literal_warnings_detail'] = dict(path=str(detail_path), total=len(receipt['literal_warnings']),
                                                     receipt_field='literal_warnings')
        if not (receipt["errors"] or receipt["needs"] or blocking):
            from .plan_loop_positions import fixed_loop_positions
            if positions := fixed_loop_positions(lib, compilation.dataset, compiled, self.store):
                receipt["how"] = {**receipt["how"], "fixed_loop_positions": positions}
                if not plan_only:
                    plan = {**plan, "how": receipt["how"]}
        if receipt['errors'] or receipt['needs'] or blocking:
            receipt['status'] = 'needs_input'
            # how the caller's files are matched to the Hi-C maps, for the external-set parameters this reply is about
            from .input_matching import for_errors
            try:
                matched = for_errors(lowering.library, q, receipt['errors'], receipt['needs'])
            except Exception:    # noqa: BLE001  a hint on the page, never the reason a reply fails (a flow of an odd shape)
                matched = {}
            if matched:
                receipt['inputs_matched'] = matched
            for error in receipt['errors']:
                if error.get('where') == 'params.measures' and error.get('what') == 'unknown measure':
                    hint = script_step_hint(row['object'] for row in earlier_records if row.get('run'))
                    error['hint'] = '\n'.join(filter(None, [error.get('hint'), hint]))
            if receipt['errors'] and not receipt['hint']:
                receipt['hint'] = 'compile failed; fix the parameter locations and values given in errors, then run again.'
        elif plan_only:
            # 'completed' says the explanation went through (readers: the plan page, run(plan_id), the portal, tests);
            # plan_only says nothing ran, so a reader of the receipt does not take it for a finished run (round 2 H)
            receipt['status'] = 'completed'
            receipt['plan_only'] = True
            receipt['memory_plan'] = memory_plan(receipt['expanded'])
            from .plan_cost import plan_costs
            receipt["plan_costs"] = plan_costs(lib, compiled, self.store, receipt["memory_plan"])
            from .compiler import asked_measures
            from .measure_schema import registry
            from .method_choices import method_choice_lines, site_pair_pooling_note
            param_rows = receipt['how'].get('params', [])
            measures = list(dict.fromkeys(asked_measures(q, {p['name']: p['value'] for p in param_rows})))
            params_used = {row['name']: row for row in param_rows
                           if not row.get('unused') and row.get('applies', True)}
            measure_defs = registry(lib.root) if measures else {}
            pooling_note = site_pair_pooling_note(lib.root, measure_defs.get('site_pair_contacts', {}), params_used)
            receipt['plan'] = [plan_line(row, pooling_note if row.get('operator') == 'loop_pileup'
                                        and row['params'].get('result_key') == 'site_pair_contacts'
                                        and not row['params'].get('motif_class') else '')
                               for row in receipt['expanded']]
            method_choices = [f'- {measure} · {line}' for measure in measures
                              for line in method_choice_lines(lib.root, measure_defs.get(measure, {}), params_used,
                                                              names=measures) if line != pooling_note]
            if method_choices:
                receipt['method_choices'] = method_choices
            # what each input selected, by name: how.samples has None for objects that are not samples
            # (an external loop set), which three agents in a10 took for a missing input and checked with detail
            earlier = {r['object']: r.get('name') or r['object'] for r in receipt.get('earlier_objects') or []}
            def named(object_id):
                if object_id in earlier:
                    return earlier[object_id]
                identity = self.store.get(object_id)
                return (identity.get('facts', {}).get('sample', {}).get('value')
                        or identity.get('provenance', {}).get('external_set') or object_id)
            receipt['plan_inputs'] = {slot: [named(i) for i in ids] for slot, ids in compiled.get('inputs', {}).items()}
            if composition:
                from .composing import summary
                receipt['composed'].update(summary(lib, q, composition, compiled, lowering.measure_bindings))
            if input_freshness is not None:
                snapshot = path / '.compilation'
                write_json(snapshot / 'plan.json', dict(plan=compiled, imported=imported, provided=provided, engine=engine_commit(),
                           bindings=bindings, objects=self._compile_objects, file_stats=input_stats(input_freshness['files'])))
                self.store.save_imports(snapshot)
        if approved and receipt['status'] == 'running':
            preview_costs = self.store.read_receipt(approved['explain_run_id']).get('plan_costs', [])
            if costs := [row for row in preview_costs if row.get('explicit_bin')]:
                receipt['plan_costs'] = costs
        self._link_lifecycle(receipt, lifecycle)
        self.store.write_receipt(receipt)
        if receipt['status'] != 'running':
            if lifecycle:
                self.refresh_plan(lifecycle['plan_id'])
            return public_receipt(receipt)

        defining = any(s.get("defines") for s in authored["steps"])
        publishing = True
        def update(*args):
            visible = dict(receipt, status='running') if publishing and (receipt['status'] in DELIVERING or defining) else receipt
            self.store.write_receipt(visible)
            with self._changes:
                self._changes.notify_all()

        def work():
            nonlocal publishing
            delivery = None
            phase = 'execution'
            release = bind_scripts(lib)  # script steps import the set being run as 'assets', until the run ends
            try:
                result = execute(lib, self.store, plan, receipt, accept=accept or [], on_update=update,
                                 on_failure=None if defining else self._failed_early[run_id].set)
                if result is not receipt:
                    receipt.update(result)
                if receipt['left_out_measures']:
                    produced = {row['id'] for row in receipt['steps']
                                if row['status'] == 'completed' and row['outputs']}
                    for row in receipt['left_out_measures']:
                        row['produced'] = any(step in produced for step in row['producing_steps'])
                if flow:
                    from .candidate_measures import publish
                    published = publish(lib, authored, plan, receipt, candidates=lowering.candidates,
                                        assemblies=[a for a in [self.dataset.raw.get('assembly')] if a])
                    if published:
                        receipt['published_measures'] = published
                if receipt.get('previous_run'):
                    recomputed, reused = step_reuse(receipt)
                    receipt['previous_run'].update(recomputed=recomputed, reused=reused)
                if receipt['status'] in DELIVERING:
                    receipt['delivery_folder'], passed = delivery_folder(self.store, delivery_dir, name or q['name'],
                                                                         self._delivery_request(receipt))
                    receipt['delivery_directory'] = str(delivery_dir)   # the base of every result/… path the reply and the pages name
                    if passed:
                        receipt['delivery_note'] = (f"delivered to {receipt['delivery_folder']}, not into "
                                                    + '; '.join(passed) + ' (those files are left as they are)')
                if receipt['status'] in DELIVERING:
                    delivery = Delivery(self.store, delivery_dir)
                    phase = 'delivery'
                    self._deliver(receipt, delivery_dir, delivery, q)
                    # a declared table its switches asked for but this run did not deliver is said, not skipped (the
                    # verdict cards once lost a measure silently: its rows were not in the merged table)
                    record_declared_deliveries(q, receipt, delivery_dir, self.store)
                receipt['finished'] = datetime.now(timezone.utc).isoformat()
                if receipt['status'] in DELIVERING and receipt.get('delivery_info'):
                    from .delivery_summary import attach_delivery_summary
                    attach_delivery_summary(receipt, delivery_dir)
                    self._delivery_provenance(receipt, delivery_dir, delivery)
                if receipt['status'] in DELIVERING:
                    self._result_coverage(receipt, delivery_dir)
                    # the branch each delivered measure's main number reads, for the verdict cards (depth_rule.py)
                    # (a measure defined at equal depth reads it whatever the plan: registry equal_depth_definition)
                    from .compiler import measure_registry
                    from .delivers import delivered_measures
                    from .depth_rule import depth_reads
                    defined = {m: e['equal_depth_definition'] for m, e in measure_registry(lib).items()
                               if e.get('equal_depth_definition')}
                    reads = depth_reads(receipt.get('depth_plan'),
                                        delivered_measures(receipt['delivers']),
                                        defined)
                    if reads is not None:
                        receipt['depth_reads'] = reads
                    # the literature of the measures this run delivered (their registered source.paper keys)
                    receipt['papers'] = used_papers(lib, receipt)
                    # where the run's positions come from (a call in this run, a reused call, a registered set)
                    from .delivery_summary import position_sources
                    receipt['position_sources'] = position_sources(receipt, self.store)
                    # what an earlier run in this workspace made from the same sources with other settings (D77)
                    from .earlier_objects import differences
                    if found := differences(receipt, self.store):
                        receipt['earlier_differences'] = found
                    if lib.manifest.get('cards'):
                        verdict_cards(receipt, lib, q, self.dataset, delivery_dir)
                        self._deliver_cards(receipt, delivery_dir, delivery)
                        self._deliver_layered(receipt, delivery_dir, delivery, lib)
                    phase = 'publication'
                    # Publish only after delivery and its readable summary succeeded; a partial run (a quantity failed
                    # by a fault of the code) is delivered but is not a run that went through: nothing is saved for it.
                    if receipt['status'] == 'completed' and query:
                        # a registered query ran as it is: its run is recorded, nothing new is saved
                        target = lib.ran_dir(query)
                        target.mkdir(parents=True, exist_ok=True)
                        self._record_ran(target, receipt['query']['version'], receipt)
                        receipt['query_used'] = dict(name=query, version=receipt['query']['version'],
                                                     run_id=run_id, path=str(lib.query_dir(query)))
                    phase = 'delivery'
                    self._deliver_readme(receipt, delivery_dir, delivery, q, lib)
                    self._finish_delivery(receipt, delivery_dir, delivery)
            except Exception as exc:
                receipt['status'] = 'failed'
                receipt['hint'] = f"run failed; see errors and the step parameters with detail(run_id={run_id!r})."
                if phase == 'delivery':
                    receipt['hint'] = getattr(exc, 'hint', None) or f'delivery step failed, target path {delivery.path}; check write permission on that path and file/directory conflicts, fix them and run again; finished computations are reused.'
                receipt['errors'].append({'where': phase, 'what': f'{type(exc).__name__}: {exc}',
                                          **({'path': str(delivery.path), 'hint': receipt['hint']} if phase == 'delivery' else {})})
                receipt['finished'] = datetime.now(timezone.utc).isoformat()
            release()
            publishing = False
            update()
            self._append_history(receipt, lib, flow, q.get('parameters', {}))
            if lifecycle:
                self.refresh_plan(lifecycle['plan_id'])
        thread = threading.Thread(target=work)
        self._threads[run_id] = thread
        self._failed_early[run_id] = threading.Event()
        thread.start()
        self.join_run(run_id, wait)
        return public_receipt(self.store.read_receipt(run_id))

    def join_run(self, run_id, wait=None):
        """Wait for a run's thread, up to `wait` seconds (None: until it ends), but no longer than the first failed job: a
        failed run is answered at once (its receipt says what was cancelled and what still runs) and the jobs already
        running finish in the background (their results are kept for the rerun)."""
        thread, early = self._threads[run_id], self._failed_early.get(run_id)
        end = None if wait is None else time.monotonic() + wait
        while thread.is_alive() and not (early is not None and early.is_set() and self._answer_at_once(run_id)):
            left = None if end is None else end - time.monotonic()
            if left is not None and left <= 0:
                return
            thread.join(0.5 if left is None else min(0.5, left))

    def _answer_at_once(self, run_id):
        """After the first failed job: answer now while other jobs still compute (they finish in the background). Under layered,
        once no job is computing any more only the delivery is left (seconds): the answer waits for it, because the layered reply
        names the files the delivery writes (ANSWER.md) and a receipt read half-way through it has none of them. Classic answers
        at once as it always did."""
        if not self._layered():
            return True
        try:
            return bool((self.store.read_receipt(run_id).get('progress') or {}).get('running'))
        except (OSError, ValueError, KeyError):
            return True

    @staticmethod
    def _flow_document(flow):
        from .library.load import check_question_text
        document = flow if isinstance(flow, dict) else yaml.safe_load(Path(flow).read_text())
        if isinstance(document, dict):
            check_question_text('flow' if isinstance(flow, dict) else flow, document)
        return document

    def _like_base(self, lib, like, name):
        """The call run(like=...) replays: 'previous' is the previous request's (--previous history.jsonl) latest run
        of this template or same-named flow; a run_id is that run as resolved in this workspace's result store.
        Values traceable to its caller, with plan-generated, retired and after-results values left out."""
        from .planning import after_results, history, without_results
        resolved = None
        if like == 'previous':
            # "previous" is the previous request's run of this template when one was handed over (--previous); else, or
            # when that request did not run this template, this workspace's own latest run of it.
            runs = history(self.previous, lib) if self.previous else []
            same = [run for run in runs if run['query'] == name]
            if same:
                row = same[-1]
            else:
                own = self._own_run(lib, name)
                if not own:
                    if not self.previous:
                        raise ValueError(self._no_previous_text(lib, name))
                    ran = list(dict.fromkeys(run['query'] for run in runs))
                    raise ValueError(
                        f'like="previous" replays the previous request\'s run of the same template, and that request did not run {name}; '
                        f'it ran: {", ".join(ran) or "nothing"}, and this workspace has no run of {name} either. Its run ids belong to that request and cannot be given as like here. '
                        + (f'Either name one of those templates: run(query="{ran[0]}", like="previous", params={{only what changes now}}); or ' if ran else 'So ')
                        + f'send the whole call for this template with every value in params: run(query="{name}", params={{every value this run needs}}).')
                like = own['run_id']
                resolved = (f'like="previous" took this workspace\'s latest {own["status"]} run'
                            f'{" of " + name if name else ""}, {like}' + (' (the previous request did not run it)' if self.previous else '')
                            + '; to replay another run give its run_id as like')
        if like != 'previous':
            path = self.store.root / 'runs' / like / 'receipt.json'
            if not path.exists():
                raise ValueError(f'the result store has no {like}; like takes "previous" or a run_id of this workspace')
            receipt = json.loads(path.read_text())
            call = receipt.get('call', {})
            row = without_results(dict(run_id=like, query=receipt['query']['name'], flow=bool(call.get('flow')),
                                       source=call.get('flow'), params=receipt['how']['params'],
                                       **{k: call.get(k) for k in ('provide', 'external_sets', 'accept', 'parts')}),
                                  after_results(lib))
        return dict(row, resolved=resolved)

    @staticmethod
    def _caller_value(origin):
        return origin == 'caller' or origin.startswith(('previous run ', 'previous segment '))

    @staticmethod
    def _replay_parameters(rows, target):
        """Carry caller choices that the lowered target still accepts."""
        from .depth_rule import SEEDS
        from .planning import DEFAULT_SOURCES
        excluded = {name for name, spec in target.get('parameters', {}).items() if spec.get('after_results')}
        declared = target.get('parameters', {})
        aliases = target.get('parameter_aliases') or {}
        planned = set(target.get('depth_rule') or {})
        if planned and 'depth_seeds' in declared:
            planned.add('depth_seeds')
        chosen, dropped = {}, []
        for p in rows:
            param, origin = p['name'], p.get('from', '')
            actual = aliases.get(param, param)
            if actual in excluded:
                continue
            reason = None
            if actual not in declared and '.' not in param:
                reason = 'retired or absent from the current template'
            elif actual in planned and p['value'] and p['value'] != SEEDS:
                reason = 'the current plan uses the fixed same-depth seeds'
            elif not Workspace._caller_value(origin):
                reason = f'not a caller choice (source: {origin or "unknown"})'
            if reason:
                if origin not in DEFAULT_SOURCES:
                    dropped.append({'name': param, 'from': origin, 'reason': reason})
            else:
                chosen[param] = p['value']
        return chosen, dropped

    def _own_run(self, lib, name):
        """This workspace's own latest run `like="previous"` can replay: of template `name` (any template when the call
        names none), a completed one first, then a partial one, then whatever else the run ended as (a stopped run still
        holds the values its caller chose, which is what a rerun with one value changed wants)."""
        from .planning import earlier
        rows = [row for row in earlier(self.store, lib) if name is None or row['query'] == name]
        for status in ('completed', 'partial'):
            if any(row['status'] == status for row in rows):
                return [row for row in rows if row['status'] == status][-1]
        return rows[-1] if rows else None

    def _no_previous_text(self, lib, name):
        """Why like="previous" is refused: no earlier request was handed over and this workspace has no run of the
        template to replay instead; says which runs exist (other templates) and what to send."""
        from .planning import earlier
        rows = earlier(self.store, lib)
        if rows:
            ids = ', '.join(f"{row['run_id']} ({row['query']}, {row['status']})" for row in rows)
            return ('like="previous" is not available: this session has no earlier request to replay and no run of '
                    f'{name or "this template"} of its own. Runs of other templates made here, oldest first: {ids}. '
                    f'Give one of them, e.g. the latest, as run(like="{rows[-1]["run_id"]}", params={{only what changes now}}) to carry its values over, or send the whole call '
                    f'run(query="{name or "<template name>"}", params={{every value this run needs}}).')
        return ('like="previous" is not available: this session has no earlier request to replay, and no run of its own to replay either, '
                'so there is nothing to carry over. Send the whole call with every value in params, e.g. '
                f'run(query="{name or "<template name>"}", params={{every value this run needs}}); '
                'once it has run, run(like="previous", params={only what changes}) or its run_id as like replays it.')

    @staticmethod
    def _delivery_request(receipt):
        """What a delivery folder answers: the same request delivers into the same folder again."""
        return dict(query=receipt['query']['name'],
                    parameters={p['name']: p['value'] for p in receipt['how']['params']})

    def _carry_confirmed(self, query, params):
        """A stage that takes confirmed_groups and gets none continues the last confirmed run:
        its caller-chosen values (grouping, reference, exclusions, scope) become defaults."""
        declared = query.get('parameters', {})
        carried = {'names': set(), 'run_id': None}
        if 'confirmed_groups' not in declared or 'confirmed_groups' in params:
            return params, carried
        for run in sorted((self.store.root / 'runs').glob('run-*/receipt.json'), reverse=True):
            receipt = json.loads(run.read_text())
            rows = {r['name']: r for r in receipt.get('how', {}).get('params', [])}
            if receipt.get('status') != 'completed' or 'plan' in receipt or 'confirmed_groups' not in rows:
                continue
            chosen = {n: r['value'] for n, r in rows.items() if n in declared and n not in params and n != 'proposal'
                      and (r['from'] in ('caller', 'confirmed_groups') or r['from'].startswith('previous segment'))}
            carried = {'names': set(chosen), 'run_id': receipt['run_id']}
            return {**chosen, **params}, carried
        return params, carried

    def _deliver(self, receipt, destination, delivery, query):
        # Query output bundles reserve data/result/ for caller-facing files; each run's delivery
        # goes under its own folder (receipt['delivery_folder']).
        folder = receipt['delivery_folder']
        from .delivery import result_table_base

        exact_tables = nested_delivery_tables(active_delivers(query, receipt))
        planned, writers, steps, job_writers = {}, {}, {}, {}
        # This run's job for each object: a reused object's provenance names the step of the run that first made it,
        # so reading it would make the delivery depend on the store's history. Objects no step of this run made
        # keep their provenance.
        # Two steps of this run can share one object (same operator, inputs and parameters): the first in plan order
        # names it, since receipt['steps'] is in completion order.
        order = {step['id']: index for index, step in enumerate(receipt['expanded'])}
        job_of = {}
        for job in sorted(receipt['steps'], key=lambda job: (order[job['id']], job['job'])):
            for oid in job.get('outputs', []):
                job_of.setdefault(oid, job)
        for output in receipt['outputs']:
            rows = ([output] if 'object_id' in output else
                    json.loads(Path(output['manifest']).read_text()))
            for row in rows:
                data = self.store.root / 'objects' / row['object_id'] / 'data'
                identity = self.store.get(row['object_id'])
                origin = identity['provenance']
                job = job_of.get(row['object_id'])
                made_by = dict(step=job['id'], inputs=job['inputs']) if job else dict(step=origin['step'], inputs=origin['inputs'])
                digests = {f['path']: f['hash'] for f in identity['content']['files']}
                for source in sorted((data / 'result').rglob('*')):
                    if source.is_file():
                        relative = source.relative_to(data)
                        digest = digests['data/' + relative.as_posix()]
                        result_path = relative.relative_to('result')
                        base = result_table_base(result_path, exact_tables)
                        name = (Path(folder) / result_path).as_posix()
                        planned[name] = dict(source=source, digest=digest, sample=identity['facts'].get('sample', {}).get('value'),
                                             condition=identity['facts'].get('condition', {}).get('value'),
                                             base=(Path(folder) / base).as_posix(),
                                             info=dict(object_id=row['object_id'], sha256=digest,
                                                       step=made_by['step'], operator=origin['operator'],
                                                       inputs=made_by['inputs'], source=identity['label']['origin']),
                                             depth=len(base.parts))
                        writers.setdefault(name, {})[made_by['step']] = digest
                        # Jobs of one step (its for_each items) writing one name with different contents: only the
                        # last would be delivered, so that is an error. Every output of a multi-output step carries the
                        # same result/ tree (same bytes), so equal digests are no clash. Two different steps writing
                        # one name are handled below (each under its step id).
                        job_writers.setdefault((name, made_by['step']), {})[row['object_id']] = digest
                        steps.setdefault(name, []).append(planned[name])
        clashes = {name: ids for (name, _), ids in job_writers.items() if len(set(ids.values())) > 1}
        if clashes:
            raise DeliveryCollision(receipt, clashes, self.store)
        # Two steps whose operator writes the same file (e.g. contact_decay on the main matrices and on a QC
        # depth draw) would replace one another here: each goes one level down, under its step id, and the
        # step directory's long table tells them apart by `subset`. Names only one step writes stay as they are.
        for name, by_step in writers.items():
            if len(set(by_step.values())) < 2:
                continue
            del planned[name]
            for item in steps[name]:
                parts = Path(name).relative_to(folder).parts
                at = item['depth']
                moved = (Path(folder, *parts[:at], item['info']['step'], *parts[at:])).as_posix()
                planned[moved] = item
        for item in planned.values():
            item.pop('depth', None)
        from .foreach_delivery import plan_outputs, write_manifests
        each, groups = plan_outputs(self.store, receipt, folder)
        planned.update(each)
        copied, registered, located, tables = {}, {}, {}, {}
        # Outputs a switch left off: listed under the run folder, no empty tables written.
        from .planner import coverage
        receipt['not_produced'] = coverage.delivery_not_produced(receipt, folder)
        for name, item in reshape(planned).items():
            target = destination / name
            if name.endswith('.tsv') and (item['text'].count('\n') <= 1 if 'text' in item else header_only(Path(item['source']))):
                # A table with no rows is recorded with its reason, not delivered: its step got no input file of the
                # caller's, or the mode does not apply (not_produced.py).
                from .planner.coverage import MODE, reason
                empty = coverage.empty_step(receipt, item.get('info', {}).get('step'))
                # an empty summary (measure_summary found none of its declared tables) says so, naming them, not the generic mode
                from .delivery_summary import summary_line
                said = summary_line(self.store, item.get('info', {}).get('object_id'))
                receipt['not_produced'][name] = said or (reason(empty) if empty else MODE)
                receipt.setdefault('empty_delivery_tables', {})[name] = item['info']
                continue
            if 'text' in item:
                if not delivery.write_text(target, item['text']):
                    continue
                copied[name] = dict(item['info'], sha256=sha256_file(target))
            else:
                if not delivery.copy(item['source'], target, item['digest']):
                    continue
                registered[name] = item['digest'], item['source']
                copied[name] = dict(item['info'])
            located[name] = name, {}
            base = Path(name).parent
            for part in item['info'].get('parts', []):
                located[(base / part['file']).as_posix()] = name, part['rows']
            # Where each table's Parquet is and what a long table holds: index.json and provenance.json.
            tables[name] = {k: copied[name].pop(k) for k in ('parquet', 'parts', 'added_columns') if k in copied[name]}
        receipt['delivery_tables'] = {name: row for name, row in tables.items() if row}
        write_manifests(groups, located, destination, delivery, copied)
        if copied or delivery.info['preserved_files']:
            receipt['delivery_info'] = delivery.info
        if copied:
            from .source_index import index_sources
            indexed = {}
            for name, info in list(copied.items()):
                target = destination / name
                if target.suffix != '.json':
                    continue
                record = index_sources(target, write=delivery.write_json)
                if record:
                    indexed[name] = record
                    info['sha256'] = sha256_file(target)
                    records = target.parent / (target.stem + '-records')
                    for path in sorted(records.rglob('*.json')):
                        if str(path.relative_to(destination)) in delivery.written:
                            copied[str(path.relative_to(destination))] = dict(info, sha256=sha256_file(path))
            receipt['source_indexes'] = indexed
            parameters = {p['name']: p['value'] for p in receipt['how']['params']}
            methods = [{'step': step['id'], 'method': step.get('operator', step.get('script')),
                        'parameters': step['params']} for step in receipt['expanded']]
            feature_methods = {}
            for job in receipt['steps']:
                for oid in job['outputs']:
                    facts = self.store.get(oid)['facts']
                    settings = facts.get('parameters', {}).get('value', {})
                    if 'tad_method' in settings:
                        feature_methods[facts['sample']['value']] = settings
            checks = public_receipt(receipt)['checks']
            for directory in sorted({delivery_directory(name) for name in copied}):
                # The engine's own record goes to its own file; delivered files are never rewritten.
                name = str(Path(directory) / ENGINE_NOTES)
                target = destination / name
                products = {path: row for path, row in copied.items() if delivery_directory(path) == directory}
                if name in products or not delivery.target(target):
                    continue
                inputs = {}
                for row in products.values():
                    for slot, ids in row['inputs'].items():
                        inputs[slot] = list(dict.fromkeys(inputs.get(slot, []) + ids))
                text = ('Engine delivery record (a record the engine writes, not a script product)\n'
                    + 'query: ' + json.dumps(receipt['query'], ensure_ascii=False) + '\n'
                    + 'methods and fixed parameters used: ' + json.dumps(methods, ensure_ascii=False) + '\n'
                    + 'call parameters: ' + json.dumps(parameters, ensure_ascii=False) + '\n'
                    + 'input objects: per slot ' + ', '.join(f'{slot} {len(ids)}' for slot, ids in inputs.items() if ids) + '; object IDs in index.json and provenance.json\n'
                    + 'checks run: ' + json.dumps(checks, ensure_ascii=False) + '\n'
                    + 'sha256 of delivered files: ' + json.dumps({path: row['sha256'] for path, row in products.items()}, ensure_ascii=False) + '\n'
                    + (('per-sample feature source and calling method (insulation boundary domains are not Arrowhead TADs): '
                        + json.dumps(feature_methods, ensure_ascii=False) + '\n') if feature_methods else '')
                    + 'sha256 of ' + ENGINE_NOTES + ' itself: see index.json and provenance.json.\n')
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text)
                first = next(iter(products.values()))
                copied[name] = dict(object_id=first['object_id'], sha256=sha256_file(target), step='delivery',
                                    operator='engine_delivery', inputs=inputs, source='engine_record')
            from .delivery_summary import delivered_objects, directory_jobs, directory_readme, upstream_jobs, parameter_rows, parameters_table
            directories = sorted({delivery_directory(name) for name in copied})
            readmes = {}
            files = {name: info for name, info in copied.items() if info['source'] != 'engine_record'}
            delivered = delivered_objects(receipt, files)
            for directory in directories:
                products = {name: info for name, info in copied.items()
                            if delivery_directory(name) == directory and info['source'] != 'engine_record'}
                if not products:
                    # A table with no rows is not delivered (above), and the summary of a measure none of whose declared tables was
                    # delivered writes two such tables (measure_summary says so in its facts, and the reason recorded in not_produced
                    # is its line), so its step directory has no product: nothing to describe, and not a failure.
                    continue
                rows = parameter_rows(receipt, upstream_jobs(receipt, directory_jobs(receipt, products), delivered), self.store)
                readmes[str(Path(directory) / 'parameters.tsv')] = parameters_table(rows)
                readmes[str(Path(directory) / 'README.md')] = directory_readme(receipt, destination, products, rows)
            # The run-level README, at the top of the run's folder, is written once the answer is known
            # (_deliver_readme); a step directory there shares it, its part goes below.
            top = str(Path(receipt['delivery_folder']) / 'README.md')
            self._top_readme[receipt['run_id']] = readmes.pop(top, '')
            for name, text in readmes.items():
                # Preserve existing caller/script files using the same delivery rules.
                if name in copied or not delivery.write_text(destination / name, text):
                    continue
                directory = delivery_directory(name) if delivery_directory(name) in directories else directories[0]
                first = next(info for path, info in copied.items() if delivery_directory(path) == directory)
                copied[name] = dict(first, sha256=sha256_file(destination / name), step='delivery',
                                    operator='engine_delivery', source='engine_record')
            # Materialize receipt-derived files as an immutable engine product.
            # Their bytes differ from cached exports when the delivery run changes.
            for directory in sorted({delivery_directory(name) for name in copied}):
                staging = self.store.root / 'runs' / receipt['run_id'] / ('delivery-' + Path(directory).name)
                selected = {name: info for name, info in copied.items()
                            if delivery_directory(name) == directory}
                for name, info in selected.items():
                    target = staging / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if name in registered and registered[name][0] == info['sha256']:
                        # Unchanged product bytes: link the immutable source object's file.
                        os.link(registered[name][1], target)
                    else:
                        shutil.copyfile(destination / name, target)
                # Each sha256 above was taken of exactly the bytes now in staging.
                hashes = {name: selected[name]['sha256'] for name in sorted(selected, key=Path)}
                digest = sha256_json(hashes)
                oid = 'dlv-' + digest.split(':')[1][:12]
                inputs = sorted({info['object_id'] for info in selected.values()})
                identity = dict(format=1, object_id=oid, type='delivery_bundle',
                    content=dict(hash=digest, files=[{'path':'data/' + name,'hash':value} for name,value in hashes.items()]),
                    facts={}, unknown={}, provenance=dict(kind='engine_delivery', step='delivery',
                        operator='engine_delivery', run=receipt['run_id'], inputs={'products':inputs},
                        query=receipt['query']['name'], query_version=receipt['query']['version'], params=parameters),
                    label=dict(origin='engine_delivery', checks=None))
                self.store.register(identity, staging)
                receipt['outputs'].append(dict(name='delivered_' + Path(directory).name, object_id=oid,
                    paths={'files':str(self.store.root / 'objects' / oid / 'data' / directory)}, label=identity['label']))
                for info in selected.values():
                    info['source_object_id'] = info['object_id']
                    info['object_id'] = oid
                    info['materialized_by'] = 'engine_delivery'
            receipt['delivery_info'].update(files=copied, notes={
                name: (destination / name).read_text() for name, info in copied.items() if info['source'] == 'engine_record'})
            receipt['delivery'] = 'Copied to the caller\'s working directory (files of the same name overwritten): ' + ', '.join(sorted(copied))


    def _delivery_provenance(self, receipt, destination, delivery):
        files = receipt['delivery_info']['files']
        directories = sorted({delivery_directory(name) for name in files})
        receipt['receipt_path'] = str(self.store.root / 'runs' / receipt['run_id'] / 'receipt.json')

        def engine_file(path):
            # A delivered product keeps its bytes even when it shares a record's name.
            return str(path.relative_to(destination)) not in files and delivery.target(path)
        # One receipt copy and one provenance.json per run, at the top of its folder; each step
        # directory's index.json points to them.
        top = destination / receipt['delivery_folder']
        receipt_copy = top / 'receipt.json'
        copy_allowed = engine_file(receipt_copy)
        manifest = (str(Path(receipt['delivery_folder']) / 'provenance.json')
                    if engine_file(top / 'provenance.json') else receipt['receipt_path'])
        manifests = {directory: manifest for directory in directories}
        receipt['basis'] = [dict(file=str(Path(name).relative_to('result')),
                                 source=info['source'], object_ids=[info['object_id']],
                                 sha256=info['sha256'], provenance=manifests[delivery_directory(name)],
                                 **({'supporting_definitions': receipt['object_basis'][info['source_object_id']]}
                                    if info['source_object_id'] in receipt.get('object_basis', {}) else {}))
                            for name, info in sorted(files.items())]
        receipt['delivery_info']['provenance'] = []
        receipt['delivery_info']['indexes'] = []
        receipt['delivery_info']['receipts'] = []
        receipt['delivery_info']['hint'] = ('This segment\'s files are delivered; deliverables are readable per-file summaries, methodology gives the methods actually used and the checks, judgment how to fill in the judgment; basis can be cited directly. '
                                            + ENGINE_RECORDS)
        objects = {}
        def collect(oid):
            if oid in objects:
                return
            identity = self.store.get(oid)
            objects[oid] = identity
            for ids in identity['provenance'].get('inputs', {}).values():
                for parent in ids:
                    collect(parent)
        for info in files.values():
            collect(info['object_id'])
        def pointer(directory, path):
            return os.path.relpath(destination / path, destination / directory) if path != receipt['receipt_path'] else path
        receipt_record = str(receipt_copy.relative_to(destination)) if copy_allowed else receipt['receipt_path']
        for directory in directories:
            index = destination / directory / 'index.json'
            omitted = {str(Path(name).relative_to(directory)): reason
                       for name, reason in receipt.get('not_produced', {}).items() if delivery_directory(name) == directory}
            if engine_file(index) and delivery.write_json(index, dict(run_id=receipt['run_id'], query=receipt['query'],
                asset_set=receipt['asset_set'],
                parameters={p['name']: p['value'] for p in receipt['how']['params']},
                files=[dict(file=str(Path(name).relative_to(directory)),
                            role=Path(name).stem, format=Path(name).suffix.lstrip('.'),
                            source_object=info['source_object_id'], delivery_object=info['object_id'], source_step=info['step'],
                            sha256=info['sha256'],
                            # Tables keep their Parquet in the engine store; a long table lists the files it holds.
                            **receipt.get('delivery_tables', {}).get(name, {})) for name, info in sorted(files.items())
                       if delivery_directory(name) == directory],
                not_produced=omitted, **({'script_step': run_gap_hint(receipt)} if omitted else {}),
                provenance=pointer(directory, manifest), receipt=pointer(directory, receipt_record))):
                receipt['delivery_info']['indexes'].append(str(index.relative_to(destination)))
        copied_receipt = copy_allowed and delivery.write_json(receipt_copy, receipt)
        if copied_receipt:
            receipt['delivery_info']['receipts'].append(str(receipt_copy.relative_to(destination)))
        if manifest != receipt['receipt_path'] and delivery.write_json(top / 'provenance.json', dict(
            run_id=receipt['run_id'], query=receipt['query'],
            asset_set=receipt['asset_set'], asset_sets=receipt.get('asset_sets'),
            receipt={'path': str(receipt_copy.relative_to(destination)) if copied_receipt else receipt['receipt_path'],
                     'sha256': sha256_file(receipt_copy) if copied_receipt else sha256_file(Path(receipt['receipt_path']))},
            checks=public_receipt(receipt)['checks'], how=receipt['how'],
            actual_parameters={step['id']:dict(method=step.get('operator',step.get('script')), parameters=step['params'])
                               for step in receipt['expanded']},
            files={name: dict(info, **receipt.get('delivery_tables', {}).get(name, {})) for name, info in files.items()},
            objects=objects, basis=receipt['basis'], not_produced=receipt.get('not_produced', {}))):
            receipt['delivery_info']['provenance'].append(manifest)
        info = receipt['delivery_info']
        info['engine_records'] = sorted([*info['indexes'], *info['provenance'], *info['receipts'],
                                         *(name for name, row in files.items() if row['source'] == 'engine_record')])

    def _deliver_readme(self, receipt, destination, delivery, q, lib):
        """The delivery's page for the person who asked: <run folder>/README.md (delivery_summary.run_readme), written
        after the verdict cards so it carries the answer. An engine record like cards.md: listed in engine_records,
        readme_files and the run folder's index.json, its hash in the run's delivery-files.json (_finish_delivery).
        A README the caller or a script put there keeps its bytes."""
        info = receipt.get('delivery_info')
        part = self._top_readme.pop(receipt['run_id'], '')
        if not info:
            return
        from .compiler import measure_registry
        from .delivery_summary import run_readme
        name = f"{receipt['delivery_folder']}/README.md"
        text = run_readme(receipt, destination, self.store, q, lib.root, measure_registry(lib)) + ('\n' + part if part else '')
        extra = {}
        if self._layered() and info.get('layered'):
            # the same sections, the long trust section in a file of its own; the methods and the citation also as files
            from . import layered
            classic = text
            text, trust = layered.layered_readme(receipt, classic, layered.data_notes(receipt))
            extra = {'TRUST.md': trust, 'METHODS.md': layered.methods_md(classic), 'CITE.md': layered.cite_md(classic)}
        if name in info['files'] or not delivery.write_text(destination / name, text):
            return
        if extra:
            self._write_layered(receipt, destination, delivery, extra)
        info['readme_files'] = [name]
        info['engine_records'] = sorted({*info['engine_records'], name})
        index = destination / receipt['delivery_folder'] / 'index.json'
        if index.is_file() and str(index.relative_to(destination)) in info['indexes']:
            record = json.loads(index.read_text())
            record['files'] = [f for f in record['files'] if f['file'] != 'README.md'] + [
                dict(file='README.md', role='README', format='md', source_object=None, delivery_object=None,
                     source_step='engine', sha256=sha256_file(destination / name))]
            delivery.write_json(index, record)

    def _deliver_cards(self, receipt, destination, delivery):
        """The whole card page is also a file of the delivery (<run folder>/cards.md): a client that saves a long tool
        reply as a file shows only its first characters, and a later reader of the delivery finds the page here. It is
        an engine record: listed in delivery_info.engine_records and in the run folder's index.json, its hash in the
        run's delivery-files.json (written by _finish_delivery)."""
        page = receipt.get('cards')
        info = receipt.get('delivery_info')
        if not page or not info:
            return
        name = f"{receipt['delivery_folder']}/cards.md"
        text = page + '\n'
        if self._layered() and (receipt.get('card_details') or {}).get('measures'):
            from .layered import cards_index
            text = cards_index(receipt)       # the cards are files of their own (cards/<measure>.md), this is their index
        if name in info['files'] or not delivery.write_text(destination / name, text):
            return   # a delivered product, or a file of the caller's, keeps its bytes
        info['cards_files'] = [name]
        info['engine_records'] = sorted({*info['engine_records'], name})
        index = destination / receipt['delivery_folder'] / 'index.json'
        if index.is_file() and str(index.relative_to(destination)) in info['indexes']:
            record = json.loads(index.read_text())
            record['files'] = [f for f in record['files'] if f['file'] != 'cards.md'] + [
                dict(file='cards.md', role='cards', format='md', source_object=None, delivery_object=None,
                     source_step='engine', sha256=sha256_file(destination / name))]
            delivery.write_json(index, record)

    @staticmethod
    def _layered():
        """The run delivers the layered files (config presentation: layered, hicagent/layered.py); under classic nothing new
        is written, because an agent that lists the result folder would see the treatment."""
        return Config().presentation == 'layered'

    def _write_layered(self, receipt, destination, delivery, files):
        """Write files of the layered presentation into the run folder (name relative to it) and record them as engine
        records: listed in delivery_info.engine_records and layered.files, in the folder's index.json, hashed in the
        run's delivery-files.json (_finish_delivery). A file the caller put there keeps its bytes."""
        info, folder = receipt['delivery_info'], receipt['delivery_folder']
        written = []
        for rel, text in files.items():
            name = f'{folder}/{rel}'
            if name in info['files'] or not delivery.write_text(destination / name, text):
                continue
            written.append(name)
        if not written:
            return
        layered = info.setdefault('layered', {})
        layered['files'] = sorted({*layered.get('files', []), *written})
        info['engine_records'] = sorted({*info['engine_records'], *written})
        index = destination / folder / 'index.json'
        if index.is_file() and str(index.relative_to(destination)) in info['indexes']:
            record = json.loads(index.read_text())
            record['files'] = [f for f in record['files'] if f['file'] not in {Path(n).relative_to(folder).as_posix() for n in written}] + [
                dict(file=Path(n).relative_to(folder).as_posix(), role='layered', format=Path(n).suffix.lstrip('.') or 'md',
                     source_object=None, delivery_object=None, source_step='engine', sha256=sha256_file(destination / n))
                for n in written]
            delivery.write_json(index, record)

    def _deliver_layered(self, receipt, destination, delivery, lib):
        """The layered files of a run (hicagent/layered.py): ANSWER.md, cards/<measure>.md, tables/INDEX.tsv,
        data-notes.tsv and LIMITS.md, and what the short reply reads (delivery_info.layered). Only under presentation:
        layered; TRUST.md, METHODS.md and CITE.md follow with the README (_deliver_readme)."""
        if not self._layered() or not receipt.get('delivery_info') or not receipt.get('delivery_folder'):
            return
        from . import layered
        from .compiler import measure_registry
        measures = measure_registry(lib)
        tables = layered.summary_tables(receipt, destination)
        notes = layered.data_notes(receipt)
        answer = layered.answer_sheet(receipt, destination, tables, measures, notes)
        files = {'ANSWER.md': answer, 'data-notes.tsv': layered.data_notes_tsv(notes),
                 'tables/INDEX.tsv': layered.tables_index(receipt, destination), 'LIMITS.md': layered.limits_md(receipt, measures),
                 **layered.cards_files(receipt)}
        self._write_layered(receipt, destination, delivery, files)
        receipt['delivery_info'].setdefault('layered', {}).update(
            layered.reply_info(receipt, answer, notes, tables, receipt['delivery_info'].get('layered', {}).get('files', [])))

    def _result_coverage(self, receipt, destination):
        """Only exact delivered bytes count; local edits of an old delivery count as external."""
        known, stats = known_files(self.store, destination)
        current = dict(receipt.get('delivery_info', {}).get('files', {}))
        delivered = {name: info['sha256'] for name, info in current.items()}
        info = receipt.get('delivery_info', {})
        for name in info.get('indexes', []) + info.get('provenance', []) + info.get('receipts', []):
            delivered[name] = sha256_file(destination / name)
        for name, digest in delivered.items():
            known.setdefault(name, set()).add(digest)
        # Files this run wrote have the digests just recorded; only other files are read. Another workspace's
        # delivery folders are that workspace's, not the caller's notes or untracked tables of this run.
        elsewhere = [top for top in sorted((destination / 'result').glob('*'))
                     if top.is_dir() and delivered_elsewhere(self.store, top)]
        outside = [str(path.relative_to(destination)) for path in sorted((destination / 'result').rglob('*'))
                    if not any(path.is_relative_to(top) for top in elsewhere)
                    if path.is_file() and (delivered.get(str(path.relative_to(destination)))
                                           or file_digest(path, str(path.relative_to(destination)), stats))
                    not in known.get(str(path.relative_to(destination)), set())]
        # Text the caller wrote (README, plan, answer notes) is a delivery attachment as it is;
        # numbers and tables still come from query steps.
        attached = [name for name in outside if Path(name).suffix in ATTACHMENT_SUFFIXES]
        outside = [name for name in outside if name not in attached]
        if attached:
            self._attach(receipt, destination, attached)
        receipt['asset_coverage'] = dict(untracked_files=outside, attachments=attached, hint=(
            'These files did not enter the asset as delivered products. Numbers and tables come from query steps: write the computation that makes them as a script step in the query, '
            'have the step write to ctx.staging/result/, declare them as query outputs and run again; how: describe(names=["authoring"]) and describe(names=["script"]).'
            if outside else 'Every file in result/ traces to an engine delivery in this workspace or to an attachment registered in this run.'))

    def _attach(self, receipt, destination, names):
        """Register caller-written text under result/ as an immutable attachment of this run."""
        staging = self.store.root / 'runs' / receipt['run_id'] / 'attachments'
        for name in names:
            (staging / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(destination / name, staging / name)
        hashes = {name: sha256_file(staging / name) for name in names}
        digest = sha256_json(hashes)
        oid = 'dlv-' + digest.split(':')[1][:12]
        identity = dict(format=1, object_id=oid, type='delivery_bundle',
            content=dict(hash=digest, files=[{'path': 'data/' + name, 'hash': value} for name, value in hashes.items()]),
            facts={}, unknown={}, provenance=dict(kind='caller_attachment', step='delivery', operator='caller',
                run=receipt['run_id'], inputs={}, query=receipt['query']['name'], query_version=receipt['query']['version']),
            label=dict(origin='caller_attachment', checks=None))
        self.store.register(identity, staging)
        receipt_path = str(self.store.root / 'runs' / receipt['run_id'] / 'receipt.json')
        receipt['basis'] = (receipt.get('basis') or []) + [
            dict(file=str(Path(name).relative_to('result')), source='caller_attachment', object_ids=[oid],
                 sha256=value, provenance=receipt_path) for name, value in hashes.items()]

    def _finish_delivery(self, receipt, destination, delivery):
        # Keep the copied receipt identical to the final workspace receipt. Hashes of
        # these metadata files live beside it to avoid hashing a receipt into itself.
        info = receipt.get('delivery_info', {})
        text = dumps(receipt)  # one serialization for every copy of the final receipt
        for name in info.get('receipts', []):
            delivery.write_text(destination / name, text)
        for name in info.get('provenance', []):
            provenance = json.loads((destination / name).read_text())
            copy = destination / provenance['receipt']['path']
            if Path(provenance['receipt']['path']).is_absolute():
                write_text(copy, text)
            provenance['receipt']['sha256'] = sha256_file(copy)
            delivery.write_json(destination / name, provenance)
        files = {name: row['sha256'] for name, row in info.get('files', {}).items()}
        for name in (info.get('indexes', []) + info.get('provenance', []) + info.get('receipts', [])
                     + info.get('cards_files', []) + info.get('readme_files', []) + (info.get('layered') or {}).get('files', [])):
            files[name] = sha256_file(destination / name)
        write_json(self.store.root / 'runs' / receipt['run_id'] / 'delivery-files.json',
                   dict(directory=str(destination), folder=receipt['delivery_folder'],
                        request=self._delivery_request(receipt),
                        files=files, stats=file_stats(destination, files)))

    def _append_history(self, receipt, lib, flow, declared):
        """One line per executed run: what was asked of which asset, with which values; never results
        (parameters declared after_results are left out)."""
        from .planning import after_results, without_results
        row = dict(run_id=receipt['run_id'], started=receipt['started'], finished=receipt['finished'],
                   status=receipt['status'], query=receipt['query'].get('name'), version=receipt['query'].get('version'),
                   flow=bool(flow), library=str(lib.root), library_version=lib.version,
                   library_manifest_sha256=lib.manifest_sha256, library_commit=lib.commit,
                   asset_set=lib.name, asset_release=lib.release,
                   params=[{k: r[k] for k in ('name', 'value', 'from', 'unused') if k in r}
                           for r in receipt.get('how', {}).get('params', [])],
                   **{k: receipt['call'][k] for k in ('provide', 'external_sets', 'accept')},
                   **({'parts': receipt['call']['parts']} if receipt['call'].get('parts') else {}),
                   source=receipt['call']['flow'], dataset=self.dataset.name)
        row = without_results(row, after_results(lib, declared))
        self.store.append_history(row)

    @staticmethod
    def _record_ran(target, version, receipt):
        path = target / 'ran.yaml'
        records = yaml.safe_load(path.read_text()) if path.exists() else []
        records.append({'date': datetime.now(timezone.utc).isoformat(),
                        'hash': version, 'run_id': receipt['run_id']})
        pending = path.with_suffix('.yaml.tmp')
        pending.write_text(yaml.safe_dump(records, sort_keys=False))
        pending.replace(path)

    # the sections detail(run_id=...) answers (an unknown one is refused naming them, B8)
    RUN_SECTIONS = ('steps', 'jobs', 'values', 'checks', 'deliverables', 'methodology', 'limits', 'cards', 'table')

    def detail(self, run_id=None, object_id=None, section=None, check=None, page=0, page_size=None, wait=None, step=None, path=None,
               columns=None, where=None, measure=None, order_by=None, top=None):
        try:
            identity = self.store.get(object_id) if object_id else None
        except FileNotFoundError:
            raise ValueError(f"the result store has no object {object_id}") from None
        run_id = run_id or (identity['provenance']['run'] if identity else None)
        if run_id is None:
            raise ValueError(NO_RUN)
        if not (self.store.root / 'runs' / run_id / 'receipt.json').is_file():
            raise ValueError(f'the result store has no {run_id}: detail only looks up runs made in this workspace. The previous request\'s runs are not here; '
                             'their parameters are in the find catalog under "how the previous request was done"; to do the same with other values use run(query=…, like="previous", params=…).')
        receipt = self.store.read_receipt(run_id)
        if wait and receipt['status'] == 'running':
            with self._changes:
                before = receipt.get('progress')
                self._changes.wait_for(lambda: self.store.read_receipt(run_id).get('progress') != before or
                                       self.store.read_receipt(run_id)['status'] != 'running', timeout=wait)
            receipt = self.store.read_receipt(run_id)
        if identity and not step and (section == 'table' or section is None and receipt['status'] in ('failed', 'partial')):
            obj = self.store.resolve(object_id)
            if obj.path.is_file() and obj.path.suffix in ('.parquet', '.tsv'):
                note = f"{object_id} | parent run {run_id} | {receipt['status']}"
                return dict(object_id=object_id, run_id=run_id, run_status=receipt['status'], identity=identity,
                            page=note + '\n' + table_text(obj.path, columns, where, page, page_size, order_by, top, run_id))
            if section == 'table':
                raise ValueError(f"object {object_id} has no readable TSV or Parquet table")
            return dict(object_id=object_id, run_id=run_id, run_status=receipt['status'], identity=identity)
        if step:
            section = 'steps'
        if section and section not in self.RUN_SECTIONS:
            # a refusal the agent can act on, not a bare KeyError (B8, 11-20: section="parameters" asked of a run)
            raise ValueError(f'detail(run_id=...) has no section {section!r}; the sections of a run are '
                             + ', '.join(self.RUN_SECTIONS) + ' (or none: the run\'s summary). The resolved parameter values '
                             'of a run are in its summary (detail without section) and its delivered parameters table; '
                             'section="parameters" is for a plan (detail(plan_id=..., section="parameters")).')
        if section == 'steps':
            # What decides whether the plan is the one wanted: wiring, values, jobs and reuse. The verb's full
            # declaration, checks and version are per step on request (step=id).
            if step:
                rows = [row for row in receipt['expanded'] if row['id'] == step]
            else:
                jobs, made = {}, {}
                for job in receipt['steps']:
                    jobs[job['id']] = jobs.get(job['id'], 0) + 1
                    made.setdefault(job['id'], []).extend(job.get('outputs') or [])
                # the objects each step made or reused: a later request names one as an input by its id (D77)
                rows = [dict({k: row[k] for k in STEP_FIELDS if k in row}, jobs=jobs.get(row['id'], 0),
                             **({'objects': made[row['id']]} if made.get(row['id']) else {})) for row in receipt['expanded']]
        elif section == 'deliverables':
            # the run's first layer lists deliverables by directory; the per-file cards are here
            rows = [c for c in receipt.get('deliverables', []) if not path or c['file'] == path or c['file'].startswith(path.rstrip('/') + '/')]
        elif section == 'methodology':
            from .first_screen import text_parts
            method = receipt['methodology']
            parts = text_parts(method['text'])
            if len(parts) <= 1:
                return {'run_id': run_id, **method}
            if not 0 <= page < len(parts):
                raise ValueError(f'{run_id} methodology has {len(parts)} parts; page= takes 0 to {len(parts) - 1}')
            return {'run_id': run_id, 'page': f"{run_id} | {method['title']} (part {page + 1} of {len(parts)}"
                    + (f'; page={page + 1} reads the next)' if page + 1 < len(parts) else '; the last)') + '\n\n' + parts[page]}
        elif section == 'limits':
            from .delivery_summary import run_stated_limits
            stated = run_stated_limits(receipt)
            return {'run_id': run_id, 'page': '\n'.join(['Limits this template registers (all):']
                                                       + [f'- {x}' for x in receipt['query'].get('limits') or []]
                                                       + (['', 'Stated by this run (what it could not do on this data):']
                                                          + [f'- {x}' for x in stated] if stated else []))}
        elif section == 'cards':
            # the full verdict cards the run's first screen points to (asset set `cards:`, verdict_cards)
            stored = receipt.get('card_details')
            if not stored:
                raise ValueError(f'{run_id} has no full cards: section="cards" exists only for runs whose asset set registers verdict cards with a first screen and full cards.')
            full = stored.get('measures') or {}
            asked = [measure] if isinstance(measure, str) else list(measure or full)
            unknown = [n for n in asked if n not in full]
            if unknown:
                raise ValueError(f"{run_id} has no card for: {', '.join(unknown)}; measures with cards: {', '.join(full)}")
            from .first_screen import DETAIL_BUDGET, cards_index, pack
            if not measure and sum(len(full[n]) for n in asked) > DETAIL_BUDGET:
                # all the cards of a run are 270,000 characters: the index of them, each card by name
                return {'run_id': run_id, 'page': cards_index(full, run_id, stored.get('legend', ''))}
            return {'run_id': run_id, 'page': '\n'.join([f"{run_id} | Full verdict cards: {', '.join(asked)}. {stored.get('legend', '')}", '']
                                                     + pack(full, asked, run_id))}
        elif section == 'table':
            return {'run_id': run_id, 'page': table_text(self._delivered_table(run_id, receipt, path), columns, where, page, page_size, order_by, top, run_id, path)}
        elif section:
            rows = {'jobs': receipt['steps'], 'values': receipt['values'], 'checks': receipt['checks']}[section]
        elif check:
            details_path = self.store.root / 'runs' / run_id / 'checks.json'
            details = json.loads(details_path.read_text()) if details_path.exists() else receipt['checks']
            rows = [v for c in details if c['check'] == check for v in c.get('verdicts', [])]
        else:
            result = public_receipt(receipt)
            result.pop('values')
            steps = {}
            for job in receipt['steps']:
                row = steps.setdefault(job['id'], {'id': job['id'], 'jobs': 0, 'reused': 0})
                row['jobs'] += 1
                row['reused'] += bool(job['reused_from'])
            result['steps'] = list(steps.values())
            if identity:
                result['identity'] = identity
            return result
        page_size = page_size or 20
        return {'run_id': run_id, 'page': page, 'total': len(rows), 'items': rows[page * page_size:(page + 1) * page_size],
                **({'delivery_directory': receipt['delivery_directory']} if section == 'deliverables' and receipt.get('delivery_directory') else {})}


    def _delivered_table(self, run_id, receipt, path):
        """A delivered table of this run, named as the verdict cards name it (relative to the run's delivery folder,
        boundary_classes/pairs.tsv), from the caller's directory (result/<name>/boundary_classes/pairs.tsv) or absolute."""
        if not path:
            raise ValueError('section="table" needs path=a delivered table, e.g. boundary_classes/pairs.tsv as written on a verdict card.')
        record = self.store.root / 'runs' / run_id / 'delivery-files.json'
        delivered = json.loads(record.read_text()) if record.is_file() else {}
        base = Path(delivered.get('directory') or Path.cwd())
        folder = delivered.get('folder') or receipt.get('delivery_folder') or ''
        tried = [Path(path)] if Path(path).is_absolute() else \
            list(dict.fromkeys([base / folder / path, base / path, Path.cwd() / folder / path, Path.cwd() / path]))
        for candidate in tried:
            if candidate.is_file():
                return candidate
        prefix = folder.rstrip('/') + '/'
        tables = sorted(name[len(prefix):] if name.startswith(prefix) else name for name in delivered.get('files', {})
                        if name.endswith(('.tsv', '.parquet')))
        raise ValueError(f'{run_id} has no delivered table {path} (tried ' + ', '.join(map(str, tried)) + '). '
                         + (f'Tables delivered this time (relative to {folder}/): ' + ', '.join(tables) if tables else 'No tables were delivered this time.'))


STEP_FIELDS = ('id', 'operator', 'script', 'in', 'for_each', 'when', 'params', 'reuse')
TABLE_CHARACTERS = 8000


def asked_delivers(q, receipt):
    """Deliveries with at least one measure the call selected."""
    from .delivers import sources

    left = {r['measure'] for r in receipt.get('left_out_measures') or []}
    return [item for item in q.get('delivers', []) if sources(item).keys() - left]


def active_delivers(q, receipt):
    """The asked delivery items whose switches hold; a shared item names the sharing measures that are active."""
    from .delivers import held, sources

    values = {p['name']: p['value'] for p in (receipt.get('how') or {}).get('params', [])}
    scopes = receipt.get('switch_scopes')
    left = {r['measure'] for r in receipt.get('left_out_measures') or []}
    items = []
    for item in asked_delivers(q, receipt):
        active = {measure: when for measure, when in sources(item).items()
                  if measure not in left and held(item, values, scopes, measures={measure})}
        if not active:
            continue
        if 'shared_by' in item:
            measure, when = next(iter(active.items()))
            item = dict(item, measure=measure, when=when, shared_by=active)
        items.append(item)
    return items


def nested_delivery_tables(items):
    return {item['table'] for item in items if len(Path(item['table']).parts) > 2}


SUMMARY_KINDS = {'levels': 'Summary levels: the numbers its card prints, per condition, reading, scope and region',
                 'contrasts': 'Summary contrasts: effect, interval, test, p, q and flags of its card lines'}


def summary_delivers(receipt, delivered, ledger, root):
    """The summary tables of the delivered measures (`<measure>_summary_levels/levels.tsv`, `..._contrasts/contrasts.tsv`,
    written by the measure's summary step) as delivered tables of the run, so the reply lists them and
    detail(section="table", path=..., where=...) reads them on the summary keys. Only the files this run recorded."""
    folder = receipt.get('delivery_folder') or ''
    out = []
    from .delivers import delivered_measures
    for measure in delivered_measures(delivered):
        for kind, quantity in SUMMARY_KINDS.items():
            name = f'{folder}/{measure}_summary_{kind}/{kind}.tsv'
            if name in ledger and (root / name).is_file():
                with open(root / name) as stream:
                    columns = stream.readline().rstrip('\n').split('\t')
                out.append({'measure': measure, 'table': f'summary/{kind}.tsv', 'quantity': quantity, 'path': name,
                            'columns': columns})
    return out


def record_declared_deliveries(q, receipt, root, store):
    """Resolve the declarations once for checks, receipt, cards and README."""
    from .delivery import DeliveryDeclarationError, declared_table_paths

    items = active_delivers(q, receipt)
    paths = declared_table_paths(receipt, store, nested_delivery_tables(items))
    ledger = (receipt.get('delivery_info') or {}).get('files') or {}
    resolved, delivered = {}, []
    for item in items:
        candidates = paths(item)
        for name in candidates:
            if name in ledger and not (root / name).is_file():
                step = ledger[name].get('step')
                raise DeliveryDeclarationError(f"{item['table']}: step {step} recorded {name} but the file is missing")
        matches = [name for name in candidates if name in ledger and has_rows(root / name, item.get('where'))]
        resolved[id(item)] = candidates, matches
        if matches:
            row = dict(item, path=matches[0])
            if len(matches) > 1:
                row['paths'] = matches
            delivered.append(row)
    receipt['delivers'] = delivered + summary_delivers(receipt, delivered, ledger, root)
    missing = missing_delivers(items, receipt, root, resolved=resolved)
    if receipt.get('composed'):
        # Family declarations may have no measure tag. In a compose, enforce those
        # only when the current plan has a producer or records why it was skipped.
        missing = [row for row in missing if row['measure'] or row['in_selection']]
    receipt['checks'] += missing
    # A concrete table advertised by an exported, completed output is an engine contract.
    # Mode skips and empty rows have their own reasons, and a where filter can match no rows.
    unwritten = {row['table'] for row in missing if row['in_selection'] and not row['why']}
    if unwritten:
        validate_delivery_outputs(receipt, unwritten, resolved, items)



def validate_delivery_outputs(receipt, unwritten, resolved, items):
    from .delivery import DeliveryDeclarationError

    absent = {item['table'] for item in items if item['table'] in unwritten and not resolved[id(item)][0]}
    if not absent:
        return
    stage = receipt['delivery_folder']
    preserved = (receipt.get('delivery_info') or {}).get('preserved_files') or []
    absent -= {name.removeprefix(stage + '/') for name in preserved}
    if not absent:
        return
    expected = {}
    for step in receipt.get('expanded') or []:
        outputs = (step.get('spec') or {}).get('outputs') or {}
        advertised = {Path(name).with_suffix('.tsv').as_posix().removeprefix('result/')
                      for port in outputs.values() for name in port.get('files') or []
                      if name.startswith('result/') and Path(name).suffix in ('.parquet', '.tsv')}
        if missing := sorted(absent & advertised):
            expected[step['id']] = missing
    if not expected:
        return
    exported = set()
    for row in receipt.get('outputs') or []:
        if 'object_id' in row:
            exported.add(row['object_id'])
        elif row.get('manifest'):
            exported.update(r['object_id'] for r in json.loads(Path(row['manifest']).read_text()))
    for job in receipt.get('steps') or []:
        if (job['id'] in expected and job['status'] == 'completed' and
                exported.intersection(job.get('outputs') or [])):
            raise DeliveryDeclarationError(f"step {job['id']} completed without delivering "
                                           + ', '.join(expected[job['id']]))


def missing_delivers(items, receipt, root, *, resolved=None):
    """Check rows (check delivered_tables, result missing) for the template's declared quantities whose switches are
    on but whose table is not there or has no row its `where` picks. A switch is a run parameter (`name`) or an
    included template's parameter (`alias.name`, read from the receipt's switch_scopes: on in any instance of that
    include); a quantity under a switch that is off, or under an include that did not expand, is not expected.
    A table no step of this plan writes (its folder is no kept step's id, operator or result/ folder, nor a kept output's
    name) and that no skip or
    fault explains was left out with the measures the call did not select (N6 11-19: four loop tables of a boundary
    request): its row says in_selection false, stays in the receipt and detail, and is not said in the reply."""
    params = {p['name']: p['value'] for p in (receipt.get('how') or {}).get('params', [])}
    scopes = receipt.get('switch_scopes') or {}
    folder = receipt['delivery_folder']
    from .delivers import held
    from .planner import coverage
    failed = receipt.get('failed_steps') or []
    failed_measures = {m for f in failed for m in f.get('measures') or []}
    unavailable = {row['step']: row for row in receipt.get('unavailable') or []}
    # Each failed step records the downstream steps that its failure blocked.
    faults = {step: row for row in failed for step in [row['step'], *(row.get('left_out') or [])]}

    def runtime_reason(step_id):
        row = unavailable.get(step_id)
        while row and row.get('because') in unavailable:
            row = unavailable[row['because']]
        fault = faults.get(row.get('because') if row else step_id)
        cause = fault or row
        if cause:
            kind = 'failed' if fault else 'unavailable'
            return f"{kind}: {cause['reason']} (step {cause['step']})"

    # the folders a kept step can deliver into: its id, its result/ file folders (else its operator's), a kept output's
    # name. A step whose spec names its result/ folders delivers only there: an operator method writing its own folder
    # (loop_pileup juicer_apa, result/juicer_apa/) does not make the other method's measure_loops/ tables expected.
    written = {o['name'] for o in receipt.get('outputs') or []}
    runtime_by_folder = {}
    completed = {job['id'] for job in receipt.get('steps') or [] if job['status'] == 'completed'}
    completed_tables = set()
    ledger = (receipt.get('delivery_info') or {}).get('files') or {}
    empty_tables = receipt.get('empty_delivery_tables') or {}
    for step in receipt.get('expanded') or []:
        files = {f.removeprefix('result/') for spec in ((step.get('spec') or {}).get('outputs') or {}).values()
                 for f in spec.get('files') or [] if f.startswith('result/')}
        folders = {name.partition('/')[0] for name in files}
        step_id = step.get('id')
        if step_id in completed:
            completed_tables.update(Path(name).with_suffix('.tsv').as_posix()
                                    for name in files if Path(name).suffix in ('.tsv', '.parquet'))
        folders = (folders or {step.get('operator')}) | {step_id}
        written.update(folders)
        if cause := runtime_reason(step_id):
            for name in folders:
                runtime_by_folder.setdefault(name, {})[cause] = None
    rows, seen = [], set()
    for item in items:
        if not held(item, params, scopes):
            continue
        declared = f"{folder}/{item['table']}"
        if resolved is None:
            candidates, found = [declared], has_rows(root / declared, item.get('where'))
        else:
            candidates, found = resolved[id(item)]
        key = (item['table'], json.dumps(item.get('where') or {}, sort_keys=True, ensure_ascii=False))
        if key in seen or found:
            continue
        seen.add(key)
        skipped = coverage.table_skip_reason(receipt, item['table'])
        if skipped and skipped.startswith('not applicable'):
            continue
        where = f", where {json.dumps(item['where'], ensure_ascii=False)}" if item.get('where') else ''
        omitted = receipt.get('not_produced') or {}
        has_table = any((root / name).is_file() for name in candidates)
        producer_ran = (has_table or item['table'] in completed_tables or
                        any(name in ledger or name in empty_tables for name in candidates))
        if producer_ran:
            why = ('the table has no row that where selects' if has_table else
                   next((omitted[name] for name in candidates if name in empty_tables and name in omitted), None))
        else:
            why = next((omitted[name] for name in [declared, *candidates] if name in omitted), None)
            if not why:
                # A left-out step's operator writes result/<table> without its suffix (compiler skipped_tables).
                why = skipped
        if why and why.startswith('not applicable'):
            continue    # nothing would produce it (a control comparison on one condition): not a missing table
        table_folder, slash, _ = item['table'].partition('/')
        if not why and slash and not producer_ran:
            # a table of a step that was not run: that step's reason (the table's folder is its step or operator)
            why = coverage.step_skip_reason(receipt, table_folder)
        if not why and slash and table_folder in runtime_by_folder:
            why = '; '.join(runtime_by_folder[table_folder])
        if not why and item.get('measure') in failed_measures:
            why = f"failed: {item['measure']} depended on a failed step, see failed_steps"
        what = 'the table has no row that where selects' if has_table else 'this table was not delivered'
        rows.append({'check': 'delivered_tables', 'key': 'delivered_tables:' + ':'.join(key), 'result': 'missing',
                     'quantity': item['quantity'], 'table': item['table'], 'measure': item.get('measure'), 'why': why,
                     'in_selection': bool(why) or not slash or table_folder in written,
                     **({'producer_ran': True} if producer_ran else {}),
                     'line': f"registered delivery \"{item['quantity']}\" ({item['table']}{where}): {what}"
                             + (f" ({why})" if why and why != what else '')
                             + (f"; measure {item['measure']}" if item.get('measure') else '')})
    return rows


def same_cell(cell, wanted):
    """Whether a table cell is one of the wanted values (a value or a list of them): the same text, or the same
    number however written (a window written 200000 picks the rows a table stores as 200000.0).
    Booleans and text match as text only."""
    def same(a, b):
        if str(a) == str(b):
            return True
        if any(type(x).__name__ in ('bool', 'bool_') for x in (a, b)):
            return False
        try:
            return float(a) == float(b)
        except (TypeError, ValueError):
            return False
    return any(same(cell, v) for v in (wanted if isinstance(wanted, list) else [wanted]))


def header_only(path):
    """Whether a delivered TSV has at most one line (its header): read up to its second line, not the whole file (a
    fine whole-chromosome map table is gigabytes; read as text it took a multiple of that, Q13 r1)."""
    with path.open() as handle:
        return not handle.readline().endswith('\n') or not handle.readline().endswith('\n')


def has_rows(path, where=None):
    """Return whether the TSV file contains a data row matching every column filter in `where`.

    A list filter accepts any of its values. Without filters, any data row qualifies."""
    import csv
    if not path.is_file():
        return False
    with path.open(newline='') as handle:
        return any(all(k in row and same_cell(row[k], v) for k, v in (where or {}).items())
                   for row in csv.DictReader(handle, delimiter='\t'))


def table_text(path, columns=None, where=None, page=0, page_size=None, order_by=None, top=None, run_id=None, given=None):
    """Some rows and columns of a delivered table as plain tab-separated text, numbers to 6 significant digits.
    The smoke rerun (S5) read summary tables with `column -t` in Bash: 112k characters, a quarter of them
    alignment spaces, and one 30 KB print cut off and read again.
    Rows are ordered by order_by (a column; a leading - is descending), cut to the first `top`, then paged: page_size
    rows a page (without it, as many as fit TABLE_CHARACTERS), page counted from 0. A reply that leaves rows out ends
    in the call that reads the next rows, how to order, and the file to read whole (I-full B2, code audit row 21:
    page and page_size were accepted and ignored, and 8 of 8 Q10 sessions read 3 pairs of 253)."""
    import math
    import pandas as pd
    if page < 0 or (page_size is not None and page_size < 1) or (top is not None and top < 1):
        raise ValueError('page must be nonnegative; page_size and top positive.')
    frame = pd.read_parquet(path) if path.suffix == '.parquet' else pd.read_csv(path, sep='\t')
    descending = isinstance(order_by, str) and order_by.startswith('-') and order_by not in frame.columns
    order_column = order_by[1:] if descending else order_by
    unknown = [c for c in list(where or {}) + list(columns or []) + ([order_column] if order_by else []) if c not in frame.columns]
    if unknown:
        raise ValueError(f"{path.name} has no column {', '.join(map(str, unknown))}; its columns: {', '.join(map(str, frame.columns))}")
    for name, wanted in (where or {}).items():
        frame = frame[frame[name].map(lambda cell: same_cell(cell, wanted)).astype(bool)]
    if order_by:
        frame = frame.sort_values(order_column, ascending=not descending, kind='stable', na_position='last')
    if top:
        frame = frame.head(top)
    if columns:
        frame = frame[columns]
    total = len(frame)
    head = f"{path.name}: {total} rows, columns {', '.join(map(str, frame.columns))}"
    lines = frame.to_csv(sep='\t', index=False, float_format='%.6g').splitlines()
    header, rows = lines[0], lines[1:]
    if page_size is None:   # as many rows as fit the character limit, counted from the first row
        size, used = 0, len(header) + 1
        for row in rows:
            used += len(row) + 1
            if used > TABLE_CHARACTERS and size:
                break
            size += 1
        page_size = max(size, 1)
    start = page * page_size
    if start >= total and total:
        raise ValueError(f'{path.name} has {total} rows: page {page} of page_size={page_size} starts after the last one (pages 0 to {math.ceil(total / page_size) - 1}).')
    chosen, used = [], len(header) + 1
    for row in rows[start:start + page_size]:
        used += len(row) + 1
        if used > TABLE_CHARACTERS and chosen:
            break
        chosen.append(row)
    shown = len(chosen)
    if start:
        head += f"; rows {start + 1} to {start + shown}"
    text = '\n'.join([header] + chosen)
    if start + shown >= total:
        return head + '\n' + text
    # the next rows as a page of the same size, or, if this page was cut by the characters, the largest size that divides the start
    next_size = page_size if shown == page_size else (math.gcd(start, shown) if start else shown)
    next_page = (start + shown) // next_size
    whole = Path(path).resolve()
    return (head + '\n' + text + f"\n… rows {start + 1}–{start + shown} of {total} shown. Next rows: detail(run_id={run_id!r}, section=\"table\", path={given or str(whole)!r}, "
            f"page={next_page}, page_size={next_size}); ordered: order_by=\"<column>\" (prefix - for descending), top=<n>; the whole file: read_file(path={str(whole)!r}).")


def unknown_template(lib, query):
    """What run says for a name that is no template here: a composition's plan name is no template (compositions are not saved)."""
    import difflib
    if query in lib.invalid_queries:
        return lib.invalid_queries[query]
    if str(query).startswith('composed-'):
        return (f"query={query!r} is the name compose gave its plan, not a template run can find: run the explained "
                "composition with run(plan_id=<the plan_id compose(..., plan_only=true) returned>), or call compose "
                "again without plan_only.")
    close = difflib.get_close_matches(str(query), list(lib.queries), 3, 0.6)
    return (f"query={query!r} is not a template of this asset set"
            + (f"; did you mean {', '.join(close)}?" if close else '; describe(names=["catalog"]) lists the templates.'))


def open_workspace(dataset, root=None, assets_dir=None, registry_dir=None, previous=None, asset_sets=None):
    return Workspace(dataset, root, assets_dir, registry_dir, previous, asset_sets)
