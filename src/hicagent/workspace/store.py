"""Workspace metadata in SQLite plus the file exports other code reads (identity.json, receipt.json,
history.jsonl). The exports are live, not legacy. Bulk output stays on disk."""

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import sqlite3
import struct
import time
from urllib.parse import quote
import uuid

from hicagent.schema import StepInput
from .lease import acquire, connection_lease


def dumps(value):
    return json.dumps(value, ensure_ascii=False, indent=2, default=str, allow_nan=False) + '\n'


def write_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name('.' + uuid.uuid4().hex + '.tmp')
    try:
        tmp.write_text(text, encoding='utf-8')
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def write_json(path, value):
    write_text(path, dumps(value))


def _history_lines(rows):
    return ''.join(json.dumps(row, ensure_ascii=False, default=str, allow_nan=False) + '\n' for row in rows)


def _reuse_key(key):
    return key.removeprefix('sha256:')


# The current metadata schema. Databases are only ever created at this version;
# anything else was made by another engine and is refused, never upgraded.
SCHEMA_VERSION = 3
_SCHEMA = (
    'CREATE TABLE objects (id TEXT PRIMARY KEY, payload TEXT NOT NULL)',
    'CREATE TABLE reuse (key TEXT PRIMARY KEY, payload TEXT NOT NULL)',
    'CREATE TABLE runs (id TEXT PRIMARY KEY, receipt TEXT NOT NULL)',
    '''CREATE TABLE steps (
           run_id TEXT NOT NULL REFERENCES runs(id), ordinal INTEGER NOT NULL,
           payload TEXT NOT NULL, PRIMARY KEY (run_id, ordinal)
       )''',
    '''CREATE TABLE records (
           kind TEXT NOT NULL, key TEXT NOT NULL, payload TEXT NOT NULL,
           PRIMARY KEY (kind, key)
       )''',
    'CREATE TABLE history (position INTEGER PRIMARY KEY, payload TEXT NOT NULL)',
    'CREATE TABLE pending_exports (path TEXT PRIMARY KEY, payload TEXT NOT NULL)',
    'CREATE TABLE asset_revisions (id TEXT PRIMARY KEY, root TEXT NOT NULL)',
    '''CREATE TABLE asset_files (
           revision TEXT NOT NULL REFERENCES asset_revisions(id), path TEXT NOT NULL,
           mode INTEGER NOT NULL, contents BLOB NOT NULL, PRIMARY KEY (revision, path)
       )''',
    '''CREATE TABLE active_assets (
           source TEXT PRIMARY KEY, revision TEXT NOT NULL REFERENCES asset_revisions(id)
       )''',
    # Binds the database file to workspace.json, so a swapped file is refused.
    'CREATE TABLE workspace_identity (singleton INTEGER PRIMARY KEY CHECK (singleton = 1), uuid TEXT NOT NULL)',
)
_DATABASE = '.metadata/workspace.sqlite3'
# Seconds one connection waits inside SQLite for a lock before _open tries again (sqlite3's own default is 5); each
# try past the first is logged with the holder's pid.
BUSY_TIMEOUT = 30
# Seconds a connection waits in all before the call fails with WorkspaceLocked. Basis: the longest lock seen is a commit
# stalled behind the host's disk writeback, over 30 s twice in one Q05 run on euphonium (spinning disk, load 28-90,
# 2026-11-21); 10 min is twenty times that, set by the coverage-wave fix lead: a lock held longer is a stuck process,
# not a slow disk, and a clear error beats a silent hang.
LOCK_WAIT_LIMIT = 600
log = logging.getLogger(__name__)


class WorkspaceLocked(RuntimeError):
    """The workspace database stayed locked by another process past LOCK_WAIT_LIMIT."""


def lock_holder(path):
    """The pid of a process holding SQLite's lock bytes on path (POSIX record locks, F_GETLK), or None: not known for
    a lock of this same process, an open-file-description lock or a platform without F_GETLK."""
    try:
        import fcntl
        fields = 'hh4xqqi4x'  # struct flock on Linux 64-bit: l_type, l_whence, l_start, l_len, l_pid
        with open(path, 'rb') as handle:
            # PENDING, RESERVED and the SHARED range: 512 bytes from 2**30 (sqlite os_unix.c)
            got = fcntl.fcntl(handle, fcntl.F_GETLK, struct.pack(fields, fcntl.F_WRLCK, os.SEEK_SET, 2 ** 30, 512, 0))
        kind, _, _, _, pid = struct.unpack(fields, got)
        return pid if kind != fcntl.F_UNLCK and pid > 0 else None
    except (ImportError, OSError, struct.error):
        return None
NOT_CREATED_HERE = ('{root}: this workspace was not created by this engine (it may come from an older engine); '
                    'start a new workspace.')


def _save_receipt(db, receipt):
    run_id = receipt['run_id']
    payload = dumps(receipt)
    db.execute('''INSERT INTO runs VALUES (?, ?)
                  ON CONFLICT(id) DO UPDATE SET receipt = excluded.receipt''', (run_id, payload))
    steps = receipt.get('steps', [])
    db.executemany('''INSERT INTO steps VALUES (?, ?, ?)
                      ON CONFLICT(run_id, ordinal) DO UPDATE SET payload = excluded.payload
                      WHERE steps.payload != excluded.payload''',
                   ((run_id, ordinal, dumps(step)) for ordinal, step in enumerate(steps)))
    db.execute('DELETE FROM steps WHERE run_id = ? AND ordinal >= ?', (run_id, len(steps)))
    return payload


class SqliteStore:
    """SQLite metadata with the workspace's original file layout for payloads."""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.database = self.root / _DATABASE
        self._database_uuid = None
        self._lease_pid, self._lease, init_lock = acquire(self, self.root)
        try:
            # Stores share a process lease, but creation is serial.
            with init_lock:
                self._open_or_create()
        except BaseException:
            self.close()
            raise

    def _open_or_create(self):
        manifest_path = self.root / 'workspace.json'
        if not manifest_path.exists() and not self.database.exists():
            self._create(manifest_path)
        else:
            identity = json.loads(manifest_path.read_text()).get('database') if manifest_path.exists() else None
            if not identity or identity.get('path') != _DATABASE:
                raise ValueError(NOT_CREATED_HERE.format(root=self.root))
            if not self.database.is_file():
                raise ValueError(f'{self.database}: workspace database is missing; restore it before opening.')
            try:
                with closing(sqlite3.connect(f'file:{quote(str(self.database))}?mode=ro', uri=True)) as db:
                    version = db.execute('PRAGMA user_version').fetchone()[0]
            except sqlite3.DatabaseError as exc:
                raise ValueError(f'{self.database}: workspace database is unreadable; restore it.') from exc
            if version != SCHEMA_VERSION:
                raise ValueError(NOT_CREATED_HERE.format(root=self.root))
            self._database_uuid = identity['uuid']
        self._flush_exports()

    def _create(self, manifest_path):
        # Build the database aside and publish it before workspace.json names it.
        for name in ('objects', 'runs'):
            (self.root / name).mkdir(parents=True, exist_ok=True)
        self.database.parent.mkdir(exist_ok=True)
        staged = self.database.with_name('create-' + uuid.uuid4().hex + '.sqlite3')
        database_uuid = uuid.uuid4().hex
        try:
            with closing(sqlite3.connect(staged)) as db, db:
                for statement in _SCHEMA:
                    db.execute(statement)
                db.execute('INSERT INTO workspace_identity VALUES (1, ?)', (database_uuid,))
                db.execute(f'PRAGMA user_version = {SCHEMA_VERSION}')
            staged.replace(self.database)
        finally:
            staged.unlink(missing_ok=True)
        write_json(manifest_path, {'format': 1, 'created': datetime.now(timezone.utc).isoformat(),
                                   'database': {'path': _DATABASE, 'uuid': database_uuid}})
        self._database_uuid = database_uuid

    def _identity_path(self, object_id):
        return self.root / 'objects' / object_id / 'identity.json'

    def _receipt_path(self, run_id):
        return self.root / 'runs' / run_id / 'receipt.json'

    def resolve(self, object_id):
        obj = self.get(object_id)
        external = obj['content'].get('external')
        if external:
            path, internal = Path(external['path']), external.get('internal')
        else:
            path = self.root / 'objects' / object_id / obj['content']['files'][0]['path']
            internal = None
        return StepInput(object_id, obj['type'], path, internal,
                         {k: v['value'] for k, v in obj['facts'].items()})

    def new_run(self):
        run_id = 'run-' + datetime.now().strftime('%Y%m%d-%H%M%S-') + uuid.uuid4().hex[:6]
        path = self.root / 'runs' / run_id
        (path / 'staging').mkdir(parents=True)
        return run_id, path

    def close(self):
        """Release this store's lease; other stores in this process retain theirs."""
        self._lease()

    @contextmanager
    def _connect(self, *, write=False):
        # Short-lived connections can be used from API request threads without
        # ever sharing a sqlite3 connection with a step worker.
        with connection_lease(self), closing(self._open(write)) as db, db:
            yield db

    def _open(self, write):
        """A connection inside its transaction: a read holds its shared lock from the identity check to the end of the
        block, a write its reserved lock. SQLite locks belong to live transactions (they go with their process), so a
        busy database is mostly a writer about to finish, however long its commit stalls on a loaded disk (a reader on
        euphonium gave up after the 30 s busy timeout, 11-21). The lock is waited out up to LOCK_WAIT_LIMIT, each
        wait past BUSY_TIMEOUT logged; then WorkspaceLocked, never a broken database."""
        uri = f'file:{quote(str(self.database))}?mode=rw'
        started = time.monotonic()
        while True:
            left = LOCK_WAIT_LIMIT - (time.monotonic() - started)
            db = sqlite3.connect(uri, uri=True, timeout=max(0.0, min(BUSY_TIMEOUT, left)))
            try:
                db.execute('PRAGMA foreign_keys = ON')  # a no-op inside a transaction: set it first
                db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
                row = db.execute('SELECT uuid FROM workspace_identity WHERE singleton = 1').fetchone()
            except sqlite3.OperationalError as exc:
                db.close()
                if exc.sqlite_errorcode in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                    waited, holder = time.monotonic() - started, lock_holder(self.database)
                    who = f'process {holder}' if holder else 'another process (pid not known)'
                    if waited >= LOCK_WAIT_LIMIT:
                        raise WorkspaceLocked(
                            f'The workspace database {self.database} is locked by {who}; this call waited '
                            f'{waited:.0f} s for it (the limit is {LOCK_WAIT_LIMIT} s) and stopped. Steps that finished '
                            'are kept: a retry of the same call reuses them.') from exc
                    log.warning('workspace database %s locked by %s; waited %.0f s so far (%s)',
                                self.database, who, waited, 'write' if write else 'read')
                    continue
                raise ValueError('Workspace database identity is missing; restore the matching database.') from exc
            except BaseException:
                db.close()
                raise
            if not row or row[0] != self._database_uuid:
                db.close()
                raise ValueError('Workspace database identity does not match its manifest; restore it before opening.')
            return db

    def _queue_export(self, db, path, payload):
        db.execute('''INSERT INTO pending_exports VALUES (?, ?)
                      ON CONFLICT(path) DO UPDATE SET payload = excluded.payload''',
                   (str(path.relative_to(self.root)), payload))

    def _flush_exports(self):
        # Commit the authoritative record first. A failed or interrupted export
        # can be replayed on reopen. Serialize file writes in DB commit order.
        with self._connect(write=True) as db:
            for path, payload in db.execute('SELECT path, payload FROM pending_exports'):
                write_text(self.root / path, payload)
            db.execute('DELETE FROM pending_exports')

    def _get_json(self, statement, args):
        with self._connect() as db:
            row = db.execute(statement, args).fetchone()
        return json.loads(row[0]) if row else None

    def get(self, object_id):
        identity = self._get_json('SELECT payload FROM objects WHERE id = ?', (object_id,))
        if identity is None:
            raise FileNotFoundError(self._identity_path(object_id))
        return identity

    def objects(self):
        """[(object id, identity)] of every object the workspace holds."""
        with self._connect() as db:
            return [(row[0], json.loads(row[1])) for row in db.execute('SELECT id, payload FROM objects ORDER BY id')]

    def rewrite(self, identity):
        object_id = identity['object_id']
        payload = dumps(identity)
        with self._connect(write=True) as db:
            db.execute('''INSERT INTO objects VALUES (?, ?)
                          ON CONFLICT(id) DO UPDATE SET payload = excluded.payload''', (object_id, payload))
            self._queue_export(db, self._identity_path(object_id), payload)
        self._flush_exports()

    def register(self, identity, staged_dir=None):
        object_id = identity['object_id']
        path = self._identity_path(object_id)
        with self._connect(write=True) as db:
            if db.execute('SELECT 1 FROM objects WHERE id = ?', (object_id,)).fetchone() is None:
                payload = dumps(identity)
                if staged_dir is not None:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    data = path.parent / 'data'
                    # A retry can find the complete bundle after an interrupted DB commit.
                    if not data.exists():
                        Path(staged_dir).rename(data)
                db.execute('INSERT INTO objects VALUES (?, ?)', (object_id, payload))
                self._queue_export(db, path, payload)
        self._flush_exports()
        return object_id

    def reuse(self, key):
        return self._get_json('SELECT payload FROM reuse WHERE key = ?', (_reuse_key(key),))

    def record_reuse(self, key, ids, run_id):
        payload = dumps({'objects': list(ids), 'run_id': run_id})
        with self._connect(write=True) as db:
            db.execute('''INSERT INTO reuse VALUES (?, ?)
                          ON CONFLICT(key) DO UPDATE SET payload = excluded.payload''', (_reuse_key(key), payload))
        self._flush_exports()

    def write_receipt(self, receipt):
        with self._connect(write=True) as db:
            payload = _save_receipt(db, receipt)
            self._queue_export(db, self._receipt_path(receipt['run_id']), payload)
        self._flush_exports()

    def read_receipt(self, run_id):
        receipt = self._get_json('SELECT receipt FROM runs WHERE id = ?', (run_id,))
        if receipt is None:
            raise FileNotFoundError(self._receipt_path(run_id))
        return receipt

    def put_record(self, kind, key, record):
        with self._connect(write=True) as db:
            db.execute('''INSERT INTO records VALUES (?, ?, ?)
                          ON CONFLICT(kind, key) DO UPDATE SET payload = excluded.payload''', (kind, key, dumps(record)))

    def claim_record(self, kind, key, expected_status, record):
        """Compare and transition a lifecycle record in one write transaction."""
        with self._connect(write=True) as db:
            row = db.execute('SELECT payload FROM records WHERE kind = ? AND key = ?', (kind, key)).fetchone()
            if row is None or json.loads(row[0]).get('status') != expected_status:
                return False
            db.execute('UPDATE records SET payload = ? WHERE kind = ? AND key = ?', (dumps(record), kind, key))
            return True

    def get_record(self, kind, key):
        return self._get_json('SELECT payload FROM records WHERE kind = ? AND key = ?', (kind, key))

    def list_records(self, kind):
        """Return fresh record values in key order."""
        with self._connect() as db:
            return [json.loads(row[0]) for row in db.execute(
                'SELECT payload FROM records WHERE kind = ? ORDER BY key', (kind,))]

    def append_history(self, row):
        with self._connect(write=True) as db:
            db.execute('INSERT INTO history(payload) VALUES (?)', (dumps(row),))
            self._queue_export(db, self.root / 'history.jsonl', _history_lines(self._history(db)))
        self._flush_exports()

    @staticmethod
    def _history(db):
        return [json.loads(row[0]) for row in db.execute('SELECT payload FROM history ORDER BY position')]

    def read_history(self):
        with self._connect() as db:
            return self._history(db)


Store = SqliteStore
FileStore = SqliteStore  # assets/tools/render.py imports this name
