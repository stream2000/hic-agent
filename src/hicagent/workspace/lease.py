"""One engine process owns a workspace, including on shared filesystems."""
import fcntl
from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import threading
import weakref


class WorkspaceBusy(RuntimeError):
    """Another engine process holds this workspace's writer lease."""


_leases = {}
_guard = threading.RLock()


def _after_fork():
    global _guard
    # Close the child's copy; LOCK_UN would release the parent's shared lock.
    for fd, _, _ in _leases.values():
        os.close(fd)
    _leases.clear()
    _guard = threading.RLock()


os.register_at_fork(before=lambda: _guard.acquire(),
                    after_in_parent=lambda: _guard.release(), after_in_child=_after_fork)


def _release(key, pid):
    if os.getpid() != pid:
        return
    with _guard:
        fd, count, init_lock = _leases[key]
        if count == 1:
            del _leases[key]
            os.close(fd)
        else:
            _leases[key] = fd, count - 1, init_lock


def acquire(store, root):
    key = str(Path(root).resolve())
    pid = os.getpid()
    with _guard:
        if key in _leases:
            fd, count, init_lock = _leases[key]
            _leases[key] = fd, count + 1, init_lock
        else:
            path = Path(key) / '.metadata' / 'writer.lock'
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                owner = json.dumps({'host': socket.gethostname(), 'pid': pid}).encode()
                os.ftruncate(fd, 0)
                os.write(fd, owner)
            except BlockingIOError:
                try:
                    owner = os.read(fd, 4096).decode(errors='replace')
                finally:
                    os.close(fd)
                raise WorkspaceBusy(f'Workspace {key} is owned by another engine ({owner}). '
                                    'Close that engine before opening this workspace.') from None
            except BaseException:
                os.close(fd)
                raise
            init_lock = threading.RLock()
            _leases[key] = fd, 1, init_lock
    return pid, weakref.finalize(store, _release, key, pid), init_lock


@contextmanager
def connection_lease(store):
    """An open transaction retains ownership even if its Store is closed."""
    pid, key = os.getpid(), str(store.root)
    with _guard:
        if store._lease_pid != pid or not store._lease.alive:
            raise RuntimeError('Workspace Store is closed or inherited by a worker; reopen it in the engine.')
        fd, count, init_lock = _leases[key]
        _leases[key] = fd, count + 1, init_lock
    try:
        yield
    finally:
        _release(key, pid)
