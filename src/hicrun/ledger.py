"""The run ledger: one JSON line per job, measure call, comparison and query, in <work>/ledger.jsonl.

A script plus this ledger is the record of what was computed: recipe and image digests, inputs (path, size, mtime),
every parameter with whether it was the measure's default or the caller's, output digests, seconds.

Every entry has a `caller`: {'query': <name>, 'id': <that query's ledger id>} when it was made inside a verified
query, else 'direct' (the agent's own call). A query's own entry has the id its inner entries point to."""
import contextlib
import contextvars
import json
import os
import socket
import threading
import time
import uuid

from hicrun import config

_LOCK = threading.Lock()
_CALLER = contextvars.ContextVar('hicrun_caller', default=None)


def path():
    return config.work() / 'ledger.jsonl'


def new_id():
    return uuid.uuid4().hex[:10]


def caller():
    current = _CALLER.get()
    return dict(current) if current else 'direct'


@contextlib.contextmanager
def inside_query(name, query_id):
    """Entries appended in this block (and in threads started with contextvars.copy_context()) name the query."""
    token = _CALLER.set({'query': name, 'id': query_id})
    try:
        yield
    finally:
        _CALLER.reset(token)


def append(**entry):
    entry = {'id': new_id(), 'time': time.strftime('%Y-%m-%dT%H:%M:%S%z'), 'host': socket.gethostname(),
             'pid': os.getpid(), 'caller': caller(), **entry}
    kind = entry.get('kind')
    if kind in {'measure', 'compare', 'query'} or kind == 'job' and entry.get('folder'):
        from hicrun import provenance
        if kind == 'job':
            provenance.job_receipt(entry)
        else:
            from hicrun import runlog
            runlog.identify(entry)
            entry.setdefault('provenance', provenance.snapshot())
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK, p.open('a') as handle:
        handle.write(json.dumps(entry, default=str) + '\n')
    return entry


def read(kind=None):
    p = path()
    if not p.exists():
        return []
    rows = [json.loads(line) for line in p.read_text().splitlines() if line.strip()]
    return [r for r in rows if kind is None or r.get('kind') == kind]
