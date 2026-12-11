"""A `hic query`, `hic measure` or `hic compare` typed in a shell owns its work: the computation runs in a process of its own (its own
session and process group, its parent gone), and the command the shell started only follows it, printing what it
prints and ending with its exit code. A closed terminal, a dropped ssh connection, a shell tool's time limit or a
stopped agent ends the following, not the computing; `hic wait <call id>` picks the call up from its record
(<work>/.calls/<id>.json, runlog.Running), and a rerun of the same command reuses its finished jobs either way.

  run(argv)           what cli.py does for query, measure and compare: start the worker, follow it, return its exit code
  stop(session_id)    stop the running calls of a session (hic ask stopped, hic serve's hic_cancel), as Ctrl-C does

The worker is `python -m hicrun.detach run <id> <argv>` with HICRUN_CALL_ID=<id>: it runs the command in-process,
names its call record <id> (runlog.Running) and writes <id>.exit (its exit code) when it ends. Its stdout and stderr go
to <id>.out and <id>.err beside the record; the follower copies them to its own as they grow and removes the three files
when it has followed the call to its end (otherwise they stay, and `hic wait` names the .err of a call that died).

Ctrl-C in the following shell stops the call (SIGINT to the worker's process group, as Ctrl-C did when the call ran in
the shell's own group); SIGTERM and SIGHUP end only the following, which says how to pick the call up. The worker is
started through a process that exits at once (a double fork), so a parent that stops its children by walking the
process tree does not reach it."""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from hicrun import config, ledger, runlog

POLL = 0.2
COMMAND = [sys.executable, '-m', 'hicrun.detach', 'run']      # the worker; a test swaps it


def _files(folder, call_id):
    return {k: folder / f'{call_id}.{k}' for k in ('out', 'err', 'exit')}


def spawn(call_id, argv, folder):
    """Start the worker for `hic <argv>` as call `call_id` and return its pid. It runs in a session of its own and is
    not this process's child (the process between them exits at once)."""
    files = _files(folder, call_id)
    folder.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, runlog.CALL_ENV: call_id}
    read, write = os.pipe()
    middle = os.fork()
    if middle == 0:                       # the process between: start the worker, say its pid, exit
        try:
            os.close(read)
            with open(files['out'], 'wb') as out, open(files['err'], 'wb') as err:
                proc = subprocess.Popen([*COMMAND, call_id, *argv], stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                        env=env, start_new_session=True)
            _first_record(folder, call_id, proc.pid, argv)
            os.write(write, str(proc.pid).encode())
        finally:
            os._exit(0)
    os.close(write)
    with os.fdopen(read) as handle:
        said = handle.read()
    os.waitpid(middle, 0)
    if not said:
        raise RuntimeError(f'hic: could not start call {call_id} (see {files["err"]})')
    return int(said)


def _first_record(folder, call_id, pid, argv):
    """The call's record from the moment its worker exists, before the worker has imported hic and written its own
    (runlog.Running replaces it): so a stop at that moment (hic ask ending, hic_cancel) finds the call."""
    import json
    record = runlog.call_record(call_id, pid, *(list(argv[:2]) + ['', ''])[:2], None, argv)
    try:
        with open(folder / f'{call_id}.json', 'x') as handle:
            handle.write(json.dumps(record) + '\n')
    except OSError:
        pass                              # the worker wrote its own first


class _Copy:
    """Copies what a file gained since the last look to a stream."""

    def __init__(self, path, stream):
        self.path, self.stream, self.at = path, stream, 0

    def __call__(self):
        try:
            with open(self.path, 'rb') as handle:
                handle.seek(self.at)
                chunk = handle.read()
        except OSError:
            return
        if chunk:
            self.at += len(chunk)
            self.stream.write(chunk)
            self.stream.flush()


def follow(call_id, pid, folder, out=None, err=None, sleep=time.sleep):
    """Print what the worker prints until it ends; its exit code (1 when it died without writing one)."""
    files = _files(folder, call_id)
    copies = [_Copy(files['out'], out or sys.stdout.buffer), _Copy(files['err'], err or sys.stderr.buffer)]
    start = runlog.process_start(pid)
    while True:
        done = files['exit'].exists() or not runlog.alive(pid, start)
        for copy in copies:
            copy()
        if done:
            break
        sleep(POLL)
    try:
        code = int(files['exit'].read_text().strip())
    except (OSError, ValueError):
        line = (f'hic: call {call_id}: its process ({pid}) ended without a result (killed, or out of memory?); its '
                f'finished jobs are kept and a rerun of the same command reuses them. Its output: {files["err"]}')
        (err or sys.stderr.buffer).write((line + '\n').encode())
        return 1
    for path in files.values():
        path.unlink(missing_ok=True)
    return code


def run(argv):
    """`hic <argv>` (query, measure or compare) as a call of its own, followed here; the exit code."""
    call_id = ledger.new_id()[:6]
    folder = runlog.calls_dir()
    pid = spawn(call_id, argv, folder)

    def interrupt(signum, frame):        # Ctrl-C: the call stops, as it did in the shell's own process group
        try:
            os.killpg(pid, signal.SIGINT)
        except ProcessLookupError:
            pass

    def leave(signum, frame):            # the shell went away: the call goes on
        try:
            print(f'\nhic: stopped following call {call_id}; it goes on. `hic wait {call_id}` waits for it and prints '
                  'its result', file=sys.stderr, flush=True)
        except OSError:
            pass
        os._exit(128 + signum)

    previous = {signal.SIGINT: signal.signal(signal.SIGINT, interrupt)}
    for sig in (signal.SIGTERM, signal.SIGHUP):
        previous[sig] = signal.signal(sig, leave)
    try:
        return follow(call_id, pid, folder)
    except BrokenPipeError:              # `hic query ... | head`: the reader went away, the call goes on
        try:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
            print(f'hic: stopped following call {call_id} (its output was closed); it goes on. `hic wait {call_id}` '
                  'waits for it and prints its result', file=sys.stderr, flush=True)
        except OSError:
            pass
        return 0
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def stop(session_id, work=None, wait=30, sleep=time.sleep, only=None):
    """Stop the calls of a session that are running on this host (their call records): SIGINT to each worker's process
    group, as Ctrl-C, then wait up to `wait` seconds for them to end (each writes its record `stopped` as it goes: a
    sandbox removed under it would lose that); one still running then gets SIGTERM. `only`: these call ids alone.
    Returns the ids stopped."""
    from hicrun import calls
    stopped, pids = [], {}
    end = time.monotonic() + wait
    while True:      # read the records again each round: a call started a moment ago has written its record since
        for rec in calls.records(work):
            if (rec.get('session_id') != session_id or rec.get('id') in stopped or calls.state(rec) != 'running'
                    or rec.get('host') != os.uname().nodename or only is not None and rec.get('id') not in only):
                continue
            try:
                os.killpg(int(rec['pid']), signal.SIGINT)
                stopped.append(rec['id'])
                pids[int(rec['pid'])] = rec.get('pid_start')
            except (ProcessLookupError, PermissionError, KeyError, ValueError):
                continue
        left = [p for p, s in pids.items() if runlog.alive(p, s)]
        if not left:
            return stopped
        if time.monotonic() >= end:      # still there after the wait: ended without its record's last word
            for pid in left:
                try:
                    os.killpg(pid, signal.SIGTERM)
                except (ProcessLookupError, PermissionError):
                    pass
            return stopped
        sleep(POLL)


def worker(call_id, argv):
    """The worker's body: `hic <argv>` in this process; writes <id>.exit when it ends (130 after Ctrl-C)."""
    from hicrun import cli
    # A call started as `hic ... &` from a non-interactive shell inherits SIGINT ignored (and Python then installs no
    # KeyboardInterrupt): a stop (Ctrl-C, hic ask ending, hic_cancel) must still reach it.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    sys.argv = [sys.argv[0], *argv]      # the call record keeps the command as typed (runlog.Running: argv)
    code = 1
    try:
        code = cli.main(argv)
    except SystemExit as stop_:
        code = stop_.code if isinstance(stop_.code, int) else (0 if stop_.code is None else 1)
    except KeyboardInterrupt:
        print(f'hic: call {call_id} stopped (Ctrl-C)', file=sys.stderr, flush=True)
        code = 130
    finally:
        sys.stdout.flush()
        sys.stderr.flush()
        exit_file = _files(runlog.calls_dir(), call_id)['exit']
        exit_file.write_text(f'{int(code or 0)}\n')
    return int(code or 0)


if __name__ == '__main__':
    if sys.argv[1:2] != ['run'] or len(sys.argv) < 4:
        sys.exit('usage: python -m hicrun.detach run <call id> <hic arguments>')
    sys.exit(worker(sys.argv[2], sys.argv[3:]))
