"""Durable ask/explain/confirm over an existing Workspace and its lifecycle Store.

Workspace integration pins one registered library revision across validation and
execution, verifies the final compiled dispatch identity, and snapshots executable
sources. Dataset payloads must remain read-only during a confirmed run; this helper
detects their changes between calls. Workspace.run accepts lifecycle={request_id, plan_id}, persists these
in its INITIAL receipt, and attach run_id/state to the plan before scheduling.
Use refresh(plan_id) after asynchronous progress/join to finalize linked records.
The Store must provide put_record/get_record/list_records and normal receipts
(SqliteStore); there is deliberately no storage fallback.

Choices at confirmation are echoes of explained parameter values, keyed by name.
Changing a choice, supplying a missing input or accepting a failed check requires
another explain. Domain questions are English supplied by the caller; original
requests are stored verbatim and are never interpreted here.
"""
from copy import deepcopy
from datetime import datetime, timezone
from functools import lru_cache, partial
import hashlib
import json
from pathlib import Path
import uuid

from .dataset import Dataset
from .plan_freshness import InputChanged, compiled_inputs, content as _content


class ProtocolError(ValueError):
    """A located refusal that the MCP integration can return without parsing prose."""

    def __init__(self, code, location, message, *, recompile_reason=None, recompiled=None):
        super().__init__(message)
        self.code, self.location = code, location
        self.recompile_reason, self.recompiled = recompile_reason, recompiled

    def as_dict(self):
        return {'code': self.code, 'location': self.location, 'message': str(self)}


def _hash(value):
    return 'sha256:' + hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
        allow_nan=False).encode()).hexdigest()


def _now():
    return datetime.now(timezone.utc).isoformat()


def _id(prefix):
    return prefix + '-' + uuid.uuid4().hex


def _library_content(root, local=None):
    """Code/declarations, excluding mutable records beside a pinned asset set.

    ran_dir for a saved local query is its query directory, so exclude its record
    files rather than the entire directory. A local layer nested under the pinned
    root is hashed separately. library.version remains authoritative for registered
    operator revisions; Workspace must keep runtime records out of that version.
    """
    root = Path(root).resolve()
    local = Path(local).resolve() if local else None
    def runtime_record(path):
        relative = path.relative_to(root)
        if '.ran' in relative.parts or (local is not None and path.is_relative_to(local)):
            return True
        return ((root.name == 'queries' or 'queries' in relative.parts) and path.name in
                ('ran.yaml', 'ran.yaml.tmp'))
    return _content(root, exclude=runtime_record)


def _dataset_state(dataset):
    return {name: deepcopy(getattr(dataset, name, None)) for name in
            ('name', 'raw', 'samples', 'defaults', 'conditions', 'external_sets', 'time_axis')}


@lru_cache(maxsize=8)
def _registry_state(name, registry, registry_digest, overlay, overlay_digest):
    fresh = Dataset(name, registry.parent)
    if overlay_digest:
        fresh.external_sets.update(json.loads(overlay.read_text()))
    if _content(registry).get('sha256') != registry_digest or _content(overlay).get('sha256') != overlay_digest:
        raise ProtocolError('stale_dataset', 'dataset', 'Registry declarations changed while reading them.')
    return _dataset_state(fresh)


def _decisions(receipt, owner):
    """Preserve compiler payloads, schema types, values and provenance verbatim."""
    rows = []
    for kind, entries in (('need', receipt.get('needs') or []),
                          ('error', receipt.get('errors') or []),
                          ('unknown', receipt.get('unknowns') or [])):
        for index, payload in enumerate(entries):
            payload = deepcopy(payload)
            location = f'{kind}s.{index}'
            if isinstance(payload, dict):
                location = payload.get('where') or (
                    'params.' + payload['param'] if 'param' in payload else
                    'provide.' + payload['input'] if 'input' in payload else
                    'params.' + payload['name'] if kind == 'unknown' and 'name' in payload else location)
            rows.append(dict(kind=kind, location=location, required=True, status='open', detail=payload))
    for index, check in enumerate(receipt.get('checks') or []):
        if check.get('result') == 'mismatch' and not check.get('accepted'):
            rows.append(dict(kind='check', location=check.get('step') or f'checks.{index}',
                             required=True, status='open', detail=deepcopy(check)))
    for value in receipt.get('how', {}).get('params', []):
        rows.append(dict(kind='parameter', location='params.' + value['name'],
                         required=False, status='resolved', detail=deepcopy(value)))
    for index, row in enumerate(rows):
        row.update(decision_id=f'{owner}:{index}', owner_id=owner)
    return rows


def _plan_hash(receipt):
    # Workspace's full receipt carries the actual compiled identity. Public
    # `plan` is a list of display strings, not the compiler's step dictionaries.
    identity = receipt.get('plan_identity')
    if not identity:
        raise ProtocolError('missing_plan_identity', 'receipt.plan_identity',
                            'Workspace must persist the compiler plan identity.')
    return _hash({'compiled': identity,
                  'values': {r['name']: r['value'] for r in receipt.get('how', {}).get('params', [])}})


def capture_inputs(plan, compilation, library, provide, *, live_store, imported=()):
    """Capture dependencies before imported identities leave the preview store."""
    try:
        return compiled_inputs(plan, compilation.dataset, library, compilation.store,
                               live_store, provide, imported=imported)
    except (InputChanged, OSError) as exc:
        raise ProtocolError('stale_plan', 'inputs', str(exc)) from exc


def _files_match(dependencies):
    registered = dependencies['registered']
    return (all(_content(path, record=registered.get(path)) == value
                for path, value in dependencies['files'].items())
            and all(not Path(path).exists() or _content(path) == value
                    for path, value in dependencies.get('object_files', {}).items()))


def check_candidate_sources(fingerprints):
    for path, expected in fingerprints.get('candidate_files', {}).items():
        if _content(path) != expected:
            raise ProtocolError('stale_source', 'sources', f'Candidate source changed after explain: {path}')


def _moved(key, approved, current):
    """Whether a fingerprint moved since the plan was explained. The external sets (`external_sets`, `overlay`: name -> hash of
    the record) move only when a set the plan was explained with is gone or changed; a set added since (another run of the
    workspace published its declaration) is no change of this plan."""
    if key in ('external_sets', 'overlay') and isinstance(approved, dict) and isinstance(current, dict):
        return any(current.get(name) != digest for name, digest in approved.items())
    return approved != current


class RuntimeProtocol:
    """Single-writer lifecycle service. All records survive a Workspace reopen."""

    def __init__(self, workspace):
        self.ws, self.store = workspace, workspace.store

    def _get(self, kind, key):
        record = self.store.get_record(kind, key)
        if record is None:
            raise ProtocolError('not_found', kind + '.' + key, 'No such lifecycle record.')
        return deepcopy(record)

    def _save(self, kind, key, record):
        record['updated'] = _now()
        self.store.put_record(kind, key, record)

    def _save_decisions(self, rows):
        for row in rows:
            self._save('decisions', row['decision_id'], row)

    def _compile(self, invocation, *, capture=False):
        observer = partial(capture_inputs, live_store=self.store) if capture else None
        public = self.ws._run(**deepcopy(invocation), plan_only=True,
                              capture_input_freshness=observer)
        full = self.store.read_receipt(public['run_id'])
        return public, full

    def _fingerprints(self, invocation):
        """Recheck registry declarations, library and source flow across compilation."""
        ws = self.ws
        registry = _content(ws.dataset.path)
        overlay = self.store.root / 'external_sets.json'
        overlay_content = _content(overlay)
        loaded = _dataset_state(ws.dataset)
        if _registry_state(ws.dataset.name, ws.dataset.path, registry.get('sha256'),
                           overlay, overlay_content.get('sha256')) != loaded:
            raise ProtocolError('stale_dataset', 'dataset',
                                'Workspace dataset differs from the current registry; reopen before explain.')
        library = ws.library()
        # the external sets are listed by name: a set another run of the workspace registered after this plan was explained
        # does not move them (`_moved`); the plan is validated again when it is dispatched (api._run), and a set that changes
        # what it compiles to refuses it there
        sets = {name: _hash(record) for name, record in ws.dataset.external_sets.items()}
        published = json.loads(overlay.read_text()) if overlay.is_file() else {}
        # (the dataset's raw record holds the same sets, so they are left out of it too)
        rest = {k: ({n: x for n, x in v.items() if n != 'external_sets'} if k == 'raw' and isinstance(v, dict) else v)
                for k, v in loaded.items() if k != 'external_sets'}
        return {'metadata': _hash(rest),
                'external_sets': sets, 'overlay': {name: _hash(record) for name, record in published.items()},
                'registry': _hash(registry),
                'flow': (_content(invocation['flow']) if isinstance(invocation['flow'], str)
                         else _hash(invocation['flow']) if invocation['flow'] else None),
                'library': _hash({'root': str(library.root), 'version': library.version,
                                  'content': _library_content(library.root, getattr(library, 'local', None)),
                                  'local': _library_content(ws.local / 'queries')}),
                'directory': str(Path.cwd().resolve())}

    def _provided_inputs(self, provided, external_sets):
        if provided:
            from .earlier_objects import provided_ids
            set_names = self.ws.dataset.external_sets.keys() | external_sets.keys()
            ids = provided_ids(self.store, provided, set_names)
            return capture_inputs({}, self.ws, self.ws.library(), ids, live_store=self.store)
        return None

    def _check_freshness(self, invocation, approved, explained=None):
        try:
            current = self._fingerprints(invocation)
        except ProtocolError as exc:
            if exc.code == 'stale_dataset':
                exc.recompile_reason = 'dataset_registry_changed'
            raise
        changes = {key for key, value in current.items() if _moved(key, approved.get(key), value)}
        if changes:
            reason = ('library_changed' if 'library' in changes else
                      'dataset_registry_changed' if changes & {'registry', 'overlay', 'metadata', 'external_sets'} else None)
            raise ProtocolError('stale_plan', 'inputs', 'Library, dataset, flow or delivery directory changed.',
                                recompile_reason=reason)
        if not _files_match(approved):
            raise ProtocolError('stale_plan', 'inputs', 'A plan input changed; explain again.',
                                recompile_reason='input_files_changed')
        if explained is not None:
            from .confirmed_sources import ConfirmedSourceError, source_fingerprints
            check_candidate_sources(approved)
            try:
                current = source_fingerprints(explained, flow=explained['call']['flow'], asset_root=self.ws.library().root)
            except ConfirmedSourceError as exc:
                raise ProtocolError('stale_source', 'sources', str(exc)) from exc
            if current != approved['sources']:
                raise ProtocolError('stale_source', 'sources', 'An executable source changed; explain again.')

    def validate_dispatch(self, approved, compiled, compilation, library, *, provide, imported):
        """Repeat the dependency checks at the final pre-publication guard."""
        try:
            self._check_freshness(approved['invocation'], approved['fingerprints'])
            current = capture_inputs(compiled, compilation, library, provide,
                                     live_store=self.store, imported=imported)
            keys = current.keys() | (approved['fingerprints'].keys() & {'object_files'})
            if any(current.get(key) != approved['fingerprints'].get(key) for key in keys):
                raise ProtocolError('stale_plan', 'inputs', 'The dispatch inputs changed after validation; explain again.')
        except (OSError, ValueError) as exc:
            if isinstance(exc, ProtocolError):
                raise
            raise ProtocolError('stale_plan', 'inputs', str(exc)) from exc

    def _record_recompile(self, record, error):
        """Record on the explanation why confirmation refused a stale plan. No diagnostic compile:
        the caller explains again, and that compile is the one that counts."""
        validation = error.recompiled
        if validation is None and error.recompile_reason:
            validation = {'status': 'stale', 'reason': error.recompile_reason}
        if validation:
            receipt = self.store.read_receipt(record['explain_run_id'])
            receipt['compiled_from'] = validation
            self.store.write_receipt(receipt)

    def ask(self, question, original_request, *, query=None, params=None):
        """Record the request (both texts). With query: compile it with params (no job runs) and record that compile's
        decisions and receipt; without: the keyword matcher's candidates, none selected."""
        if not question.strip():
            raise ValueError('question must be a nonempty English domain question')
        key = _id('request')
        record = dict(request_id=key, question=question, original_request=original_request,
                      status='matching', created=_now(), plan_ids=[], supplied_params=deepcopy(params))
        self._save('requests', key, record)
        try:
            if query is not None:
                _, evidence = self._compile(dict(query=query, params=params or {}))
                matched = {'query': query, 'compile_run_id': evidence['run_id'], 'status': evidence['status']}
            else:
                from .planning import keyword_v1, plan_context
                context = plan_context(self.ws.library(), self.ws.dataset)
                matched = {'question': question, 'candidates': keyword_v1(question, context)}
                # A catalog alone must never silently select its first candidate.
                evidence = matched
            rows = _decisions(evidence, key)
            self._save_decisions(rows)
            record.update(match=matched, decisions=rows,
                          status='needs_input' if any(r['required'] for r in rows) else 'matched')
        except Exception as exc:
            record.update(status='failed', error={'type': type(exc).__name__, 'message': str(exc)})
            self._save('requests', key, record)
            raise
        self._save('requests', key, record)
        return deepcopy(record)

    def explain(self, *, query=None, flow=None, params=None, provide=None, accept=None,
                external_sets=None, request_id=None, name=None, question=None, like=None, parts=None):
        """Compile only; freeze resolved arguments and persist a confirmable plan.

        The invocation retains the caller's arguments. Resolved values are
        recorded separately: computed settings are not necessarily legal caller
        overrides. Pinned sources and the compiled identity freeze their meaning.
        Inline flow documents are part of the invocation record.
        """
        request = self._get('requests', request_id) if request_id else None
        if flow and not isinstance(flow, dict):
            flow = str(Path(flow).resolve())
        invocation = dict(query=query, flow=deepcopy(flow),
                          params=deepcopy(params or {}), provide=deepcopy(provide or {}),
                          accept=deepcopy(accept), external_sets=deepcopy(external_sets or {}), name=name,
                          question=request['question'] if request else question, like=like, parts=deepcopy(parts))
        # Detect stale cached metadata before compilation can use it.
        before = self._fingerprints(invocation)
        provided = invocation['provide']
        before_provided = self._provided_inputs(provided, invocation['external_sets'])
        public, full = self._compile(invocation, capture=True)
        resolution = deepcopy(full.get('how', {}).get('params', []))
        key = _id('plan')
        rows = _decisions(full, key)
        ready = full['status'] == 'completed' and not any(r['required'] for r in rows)
        fingerprints = self._fingerprints(invocation)
        if full.get('kept_declarations'):     # this call registered its valid declarations itself: the overlay moved by design
            before = {**before, 'overlay': fingerprints['overlay'], 'metadata': fingerprints['metadata'],
                      'external_sets': fingerprints['external_sets']}
        dependencies = full.get('input_freshness')
        if ready and dependencies is None:
            raise ProtocolError('missing_input_freshness', 'receipt.input_freshness',
                                'The compile receipt is missing its input dependencies.')
        if (before != fingerprints or before_provided != self._provided_inputs(provided, invocation['external_sets'])
                or (dependencies is not None and not _files_match(dependencies))):
            raise ProtocolError('changed_during_explain', 'inputs', 'Inputs changed while explaining; explain again.')
        if ready:
            from .confirmed_sources import source_fingerprints
            fingerprints.update(dependencies, sources=source_fingerprints(full, flow=full['call']['flow'], asset_root=self.ws.library().root))
            if full.get('candidate_files'):
                fingerprints['candidate_files'] = full['candidate_files']
                check_candidate_sources(fingerprints)
        record = dict(plan_id=key, request_id=request_id, status='ready' if ready else 'needs_input',
                      created=_now(), invocation=invocation, resolution=resolution, decisions=rows,
                      fingerprints=fingerprints, compiled_plan_hash=_plan_hash(full),
                      explain_run_id=full['run_id'], receipt=public)
        self._save_decisions(rows)
        self._save('plans', key, record)
        if request:
            request['plan_ids'].append(key)
            request.update(status='explained' if ready else 'needs_input', latest_plan_id=key)
            self._save('requests', request_id, request)
        return deepcopy(record)

    def run_confirmed(self, plan_id, choices=None, *, wait=None):
        """Run exactly an explained invocation once; never apply unseen overrides."""
        record = self._get('plans', plan_id)
        if record['status'] != 'ready':
            raise ProtocolError('plan_not_ready', 'plans.' + plan_id,
                                'Plan is unresolved, stale or already submitted; explain again.')
        if any(r['required'] and r['status'] == 'open' for r in record['decisions']):
            raise ProtocolError('unresolved_decisions', 'decisions', 'Explain with all required inputs first.')
        choices = {} if choices is None else choices
        params = {row['name']: row['value'] for row in record['resolution']}
        for name, value in choices.items():
            if name not in params or _hash(value) != _hash(params[name]):
                raise ProtocolError('changed_choice', 'params.' + name,
                                    'This choice was not explained; explain again with that value.')
        # Check the accepted dependencies before staging dispatch. Workspace repeats the
        # guard just before publishing any imports.
        try:
            explained = self.store.read_receipt(record['explain_run_id'])
            self._check_freshness(record['invocation'], record['fingerprints'], explained)
        except (ProtocolError, OSError, ValueError) as exc:
            record.update(status='stale', refusal=exc.as_dict() if isinstance(exc, ProtocolError)
                          else {'code': 'unreadable_inputs', 'message': str(exc)})
            self._save('plans', plan_id, record)
            self._request_state(record, 'stale')
            if isinstance(exc, ProtocolError):
                self._record_recompile(record, exc)
            raise
        from .api import lifecycle_owner
        record.update(status='running', confirmed_choices=deepcopy(choices), confirmed=_now(),
                      updated=_now(), owner=lifecycle_owner())
        if not self.store.claim_record('plans', plan_id, 'ready', record):
            raise ProtocolError('plan_not_ready', 'plans.' + plan_id,
                                'Another confirmation already claimed this plan; explain again.')
        self._request_state(record, 'running')
        try:
            receipt = self.ws._run(**deepcopy(record['invocation']), wait=wait,
                                   lifecycle={'request_id': record['request_id'], 'plan_id': plan_id})
        except Exception as exc:
            record = self._get('plans', plan_id)
            record.update(status='stale' if isinstance(exc, ProtocolError) else 'failed',
                          error={'type': type(exc).__name__, 'message': str(exc)})
            if isinstance(exc, ProtocolError):
                record['refusal'] = exc.as_dict()
            self._save('plans', plan_id, record)
            self._request_state(record, record['status'])
            if isinstance(exc, ProtocolError):
                self._record_recompile(record, exc)
            raise
        record = self._get('plans', plan_id)
        record['run_id'] = receipt['run_id']
        self._save('plans', plan_id, record)
        return self.refresh(plan_id)

    def refresh(self, plan_id):
        """Reconcile async completion (or reopen after a crash) from normal receipts.

        Workspace startup repairs missing links and reconciles completed receipts.
        An abandoned submission is interrupted; callers must explain again.
        """
        from .api import public_receipt

        record = self._get('plans', plan_id)
        if not record.get('run_id'):
            return record
        full = self.store.read_receipt(record['run_id'])
        receipt = public_receipt(full)
        record['status'] = receipt['status']
        self._save('plans', plan_id, record)
        delivery = dict(delivery_id=receipt['run_id'], plan_id=plan_id, request_id=record['request_id'],
                        run_id=receipt['run_id'], status=receipt['status'], receipt=receipt)
        self._save('deliveries', receipt['run_id'], delivery)
        self._request_state(record, receipt['status'])
        return {'plan_id': plan_id, 'request_id': record['request_id'], **receipt}

    def _request_state(self, plan, status):
        if plan['request_id']:
            request = self._get('requests', plan['request_id'])
            if request.get('latest_plan_id', plan['plan_id']) != plan['plan_id']:
                return
            request.update(status=status, latest_plan_id=plan['plan_id'])
            if plan.get('run_id'):
                request['run_id'] = plan['run_id']
            self._save('requests', request['request_id'], request)
