"""A `hic query` or `hic measure` typed in a shell runs in a process of its own (hicrun.detach): the command follows it
and prints what it prints; killing the command (a stopped agent, a closed terminal) leaves the call running, and its
record says what happened to a call that was killed. Also `cores=`, `hic wait` printing only what changed and
`hic compare` on a measure's call."""
import io
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from hicrun import api, calls, cli, config, detach, runlog

from test_given_sets import _two_maps

SRC = Path(__file__).resolve().parents[1] / 'src'
# a stand-in for the worker: prints a page and a step line, waits FAKE_SLEEP seconds, writes its exit code (3)
FAKE = ('import os, sys, time, pathlib\n'
        'cid, args = sys.argv[1], sys.argv[2:]\n'
        'print("page", args, flush=True)\n'
        'print("step", file=sys.stderr, flush=True)\n'
        'time.sleep(float(os.environ.get("FAKE_SLEEP", "0")))\n'
        'pathlib.Path(os.environ["HICRUN_WORK"], ".calls", cid + ".exit").write_text("3\\n")\n')


def _wait_for(check, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        time.sleep(0.1)
    return False


def test_the_command_follows_its_call_and_ends_with_its_exit_code(tmp_path, monkeypatch):
    monkeypatch.setenv('HICRUN_WORK', str(tmp_path))
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    monkeypatch.setattr(detach, 'COMMAND', [sys.executable, '-c', FAKE])
    folder = tmp_path / runlog.CALLS
    pid = detach.spawn('abc123', ['measure', 'm', 'd'], folder)
    assert pid != os.getpid()
    out, err = io.BytesIO(), io.BytesIO()
    assert detach.follow('abc123', pid, folder, out, err) == 3
    assert out.getvalue().decode() == "page ['measure', 'm', 'd']\n" and err.getvalue().decode() == 'step\n'
    assert [p.name for p in folder.iterdir()] == ['abc123.json']    # followed to its end: its output files are gone
    first = json.loads((folder / 'abc123.json').read_text())          # the record written as the worker started
    assert first['pid'] == pid and first['kind'] == 'measure' and first['state'] == 'running'
    assert calls.state(first) == 'gone'                              # its process ended without a record of its own


def test_a_killed_command_leaves_its_call_running_to_its_end(tmp_path):
    """The shell that started the call is killed with its whole process group (as a stopped agent's shell is); the
    call goes on and ends."""
    env = {'PATH': '/usr/bin:/bin', 'PYTHONPATH': str(SRC), 'HOME': str(tmp_path), 'HICRUN_WORK': str(tmp_path),
           'HICRUN_CONFIG': str(tmp_path / 'none.yaml'), 'FAKE_SLEEP': '2'}
    (tmp_path / 'none.yaml').write_text('{}\n')
    starter = (f'import sys\nfrom hicrun import detach\ndetach.COMMAND = [sys.executable, "-c", {FAKE!r}]\n'
               'sys.exit(detach.run(["query", "q", "d"]))\n')
    shell = subprocess.Popen([sys.executable, '-c', starter], env=env, cwd=tmp_path, start_new_session=True,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    folder = tmp_path / runlog.CALLS
    assert _wait_for(lambda: any(p.suffix == '.out' and p.read_text() for p in folder.glob('*.out')))
    os.killpg(shell.pid, signal.SIGKILL)
    shell.wait()
    assert _wait_for(lambda: list(folder.glob('*.exit')))       # the call ended on its own after its shell was gone
    [code] = folder.glob('*.exit')
    assert code.read_text() == '3\n' and code.with_suffix('.out').read_text().startswith('page')


def test_stop_stops_the_running_calls_of_a_session(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    worker = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], start_new_session=True)
    folder = tmp_path / runlog.CALLS
    folder.mkdir()
    base = {'host': os.uname().nodename, 'kind': 'query', 'name': 'q', 'started': '2026-12-10T10:00:00+09:00',
            'state': 'running'}
    (folder / 'aaa111.json').write_text(json.dumps({**base, 'id': 'aaa111', 'pid': worker.pid, 'session_id': 's1'}))
    (folder / 'bbb222.json').write_text(json.dumps({**base, 'id': 'bbb222', 'pid': os.getpid(), 'session_id': 's2'}))
    assert detach.stop('s1') == ['aaa111']
    assert worker.wait(10) == -signal.SIGINT


def test_history_and_session_count_a_killed_call_alike(tmp_path, monkeypatch):
    ds, _ = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 100})
    monkeypatch.setenv(runlog.SESSION_ENV, 's1')
    api.measure('calls', ds, samples=['a', 'b'])
    with pytest.raises(RuntimeError):
        api._logged('measure', 'x', None, lambda: (_ for _ in ()).throw(RuntimeError('no')), lambda stop: {})
    work = config.work()
    folder = work / runlog.CALLS
    (folder / 'dead01.json').write_text(json.dumps({
        'id': 'dead01', 'pid': 2 ** 22 + 12345, 'host': os.uname().nodename, 'kind': 'query',
        'name': 'boundary_comparison', 'label': None, 'started': '2026-12-10T10:00:00+09:00', 'state': 'running',
        'session_id': 's1'}))
    (folder / 'dead02.json').write_text(json.dumps({
        'id': 'dead02', 'pid': 2 ** 22 + 12346, 'host': os.uname().nodename, 'kind': 'measure', 'name': 'm',
        'label': None, 'started': '2026-12-10T09:00:00+09:00', 'state': 'stopped', 'session_id': None}))
    session = work / 'sessions' / 's1'
    session.mkdir(parents=True)
    (session / 'session.json').write_text(json.dumps({
        'id': 's1', 'question': 'Do they differ?', 'agent': 'claude', 'status': 'done', 'call_attribution': 'session_id',
        'started': '2026-12-10T09:30:00+09:00', 'answer': 'answer.md', 'calls': []}))
    text = calls.history_text()
    said = '3 calls: 1 with a result, 1 failed, 1 stopped without a result'
    assert f'session s1 (claude, done, {said})' in text
    assert '\n    [dead01] query boundary_comparison: killed (its process ended without a result)' in text
    assert 'call [dead02] measure m: stopped (Ctrl-C or a signal)' in text
    assert calls.session_count(work, 's1') == said


def test_wait_says_each_change_in_full_and_a_quiet_minute_in_one_short_line(tmp_path, monkeypatch):
    """Q20 (12-10): a single 21-minute job gave no line at all, and the agent polled every 10 s."""
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    folder = tmp_path / runlog.CALLS
    folder.mkdir()
    rec = {'id': 'abc123', 'pid': os.getpid(), 'host': os.uname().nodename, 'kind': 'query', 'name': 'q',
           'label': None, 'started': '2026-12-08T05:00:00+09:00', 'state': 'running', 'step': 'measure m since 05:01',
           'jobs_total': 4, 'jobs_done': 1}
    (folder / 'abc123.json').write_text(json.dumps(rec))
    now = [0.0]
    lines = []

    def sleep(s):
        now[0] += s
        if now[0] == 100:            # a job ends between the second and the third look
            (folder / 'abc123.json').write_text(json.dumps({**rec, 'jobs_done': 2}))
    assert calls.wait('abc', most=200, every=60, out=lines.append, sleep=sleep, clock=lambda: now[0]) == 3
    beats = [x for x in lines if x.startswith('hic wait: [abc123]')]
    assert 'jobs done 1/4' in beats[0] and 'jobs done 2/4' in beats[2] and 'jobs done' not in beats[1] + beats[3]
    assert beats[1].startswith('hic wait: [abc123] still running, ') and beats[1].endswith('waiting on measure m since 05:01')


def test_wait_ends_with_each_call_s_end_line(tmp_path, monkeypatch):
    """The retrial (12-10): agents cut `hic wait` with `tail -3` and `grep -v running` to find the status; the end
    line of the call that ended first sat under the other's heartbeats. Each end line is said again last."""
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    folder = tmp_path / runlog.CALLS
    folder.mkdir()
    base = {'pid': os.getpid(), 'host': os.uname().nodename, 'kind': 'measure', 'label': None,
            'started': '2026-12-08T05:00:00+09:00', 'state': 'running', 'step': '', 'jobs_total': 4, 'jobs_done': 1}
    for cid in ('aaa111', 'bbb222'):
        (folder / f'{cid}.json').write_text(json.dumps({**base, 'id': cid, 'name': cid[:3]}))
    now, lines = [0.0], []

    def done(cid, number):
        (folder / f'{cid}.json').write_text(json.dumps({**base, 'id': cid, 'name': cid[:3], 'state': 'ended',
                                                        'status': 'ok', 'number': number,
                                                        'result': str(tmp_path / cid / 'RESULT.md')}))

    def sleep(s):
        now[0] += s
        if now[0] == 5:
            done('aaa111', 1)
        if now[0] == 200:
            done('bbb222', 2)
    assert calls.wait(['aaa111', 'bbb222'], most=900, every=60, out=lines.append, sleep=sleep,
                      clock=lambda: now[0]) == 0
    first = lines.index(next(x for x in lines if x.startswith('hic wait: [aaa111] measure aaa: ok')))
    assert any('[bbb222]' in x for x in lines[first + 1:-3])                  # the other call's lines came after it
    assert lines[-2].startswith('hic wait: [aaa111] measure aaa: ok (run log line 1)')
    assert lines[-1].startswith('hic wait: [bbb222] measure bbb: ok (run log line 2)')
    # one call whose end line is already the last one said: not repeated
    lines.clear()
    assert calls.wait('aaa111', out=lines.append) == 0 and len(lines) == 2 and lines[-1].startswith('Read it whole')


def test_cores_is_a_word_of_the_command_and_a_keyword_of_the_call(tmp_path, monkeypatch):
    monkeypatch.delenv('HICRUN_CORES', raising=False)
    with config.call_cores(3):
        assert os.environ['HICRUN_CORES'] == '3' and config.cores() == 3
    assert 'HICRUN_CORES' not in os.environ                  # for that call only
    for bad in (0, 'many', True, 2.5):
        with pytest.raises(ValueError, match='whole number'):
            config.check_cores(bad)
    ds, seen = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 100})
    during = []
    monkeypatch.setattr(api, '_measure', lambda *a, **k: during.append(os.environ.get('HICRUN_CORES')))
    api.measure('calls', ds, samples=['a'], cores=2)          # the Python call takes what the command line takes
    assert during == ['2']


def test_compare_on_a_measure_call_binds_the_call_again(tmp_path, monkeypatch):
    ds, seen = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 100})
    monkeypatch.setattr(sys, 'argv', ['hic', 'measure', 'calls', str(ds.path), '--samples', 'a,b'])
    made = api.measure('calls', ds, samples=['a', 'b'])
    jobs = len(seen)
    for given in (made.result_path.parent, made.values_path, str(made.entry)):
        again = cli._compared(str(given))
        assert isinstance(again, api.MeasureResult) and again.entry == made.entry
        assert again.result_path == made.result_path
    assert runlog.entries()[-1]['number'] == made.entry           # binding it again wrote no run log line
    assert len(seen) > jobs                                      # (the fake runs its jobs again; a real call reuses them)
    monkeypatch.setattr(sys, 'argv', ['pytest'])                 # a call made in Python: its record keeps no command
    other = api.measure('calls', ds, samples=['a', 'b'], resolution=10000)
    assert cli._compared(str(other.values_path)) == str(other.values_path)    # its table, as given
    with pytest.raises(ValueError, match='call folder'):
        cli._compared(str(other.result_path.parent))
    assert cli._compared(str(tmp_path / 'own.tsv')) == str(tmp_path / 'own.tsv')
    # the command now gives another call (here its record's command changed, as a library update would): refused,
    # naming the call's own table, never a comparison of another call
    rec = calls.call_of(str(made.entry))
    path = config.work() / runlog.CALLS / f'{rec["id"]}.json'
    path.write_text(json.dumps({**rec, 'argv': [*rec['argv'], 'resolution=10000']}))
    with pytest.raises(ValueError, match=f'cannot be bound again as it was.*{made.values_path}'):
        cli._compared(str(made.entry))


def test_the_cores_hint_is_said_once_a_call(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    assert runlog.once('cores')                          # outside a call: always
    with runlog.call('query', 'q'):
        assert runlog.once('cores')
        with runlog.call('measure', 'step'):             # a step of the query: the call said it already
            assert not runlog.once('cores') and runlog.once('other')
    with runlog.call('query', 'q2'):                     # the next call says it again
        assert runlog.once('cores')


def test_a_pid_given_to_another_process_is_not_the_calls(tmp_path, monkeypatch):
    """A record keeps its process's start time: a pid that now belongs to another process (here this test's own, with
    another start time) reads as gone and is not signalled by a stop."""
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    folder = tmp_path / runlog.CALLS
    folder.mkdir()
    mine = runlog.process_start(os.getpid())
    rec = {'id': 'old001', 'pid': os.getpid(), 'pid_start': (mine or 0) + 1, 'host': os.uname().nodename,
           'kind': 'query', 'name': 'q', 'started': '2026-12-10T10:00:00+09:00', 'state': 'running', 'session_id': 's9'}
    (folder / 'old001.json').write_text(json.dumps(rec))
    assert calls.state(rec) == 'gone' and detach.stop('s9', wait=0) == []
    assert calls.state({**rec, 'pid_start': mine}) == 'running'


def test_a_closed_output_ends_the_following_and_the_call_goes_on(tmp_path):
    """`hic query ... | head -1`: the reader goes away; the command says the call goes on and ends quietly."""
    talk = FAKE.replace('time.sleep(', 'print("more", flush=True); [print("line", i, flush=True) or time.sleep(0.05) '
                        'for i in range(40)]; time.sleep(')
    env = {'PATH': '/usr/bin:/bin', 'PYTHONPATH': str(SRC), 'HOME': str(tmp_path), 'HICRUN_WORK': str(tmp_path),
           'HICRUN_CONFIG': str(tmp_path / 'none.yaml'), 'FAKE_SLEEP': '1'}
    (tmp_path / 'none.yaml').write_text('{}\n')
    starter = (f'import sys\nfrom hicrun import detach\ndetach.COMMAND = [sys.executable, "-c", {talk!r}]\n'
               'sys.exit(detach.run(["query", "q", "d"]))\n')
    shell = subprocess.Popen([sys.executable, '-c', starter], env=env, cwd=tmp_path, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE)
    shell.stdout.readline()
    shell.stdout.close()                              # as head does after its first line
    err = shell.stderr.read().decode()
    assert shell.wait(20) == 0 and 'its output was closed); it goes on' in err and 'Broken pipe' not in err
    assert _wait_for(lambda: list((tmp_path / runlog.CALLS).glob('*.exit')))     # the call ran to its end


def test_a_call_started_with_a_trailing_ampersand_can_still_be_stopped(tmp_path, monkeypatch):
    """`hic query ... &` from a non-interactive shell (an agent's nohup) inherits SIGINT ignored: the worker restores
    it, and a process that still ignores it gets SIGTERM after the wait (12-10, a sandboxed hic ask run)."""
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    seen = {}
    monkeypatch.setattr(cli, 'main', lambda argv: seen.setdefault('handler', signal.getsignal(signal.SIGINT)) and 0)
    previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        (tmp_path / runlog.CALLS).mkdir()
        detach.worker('ccc333', ['query', 'q', 'd'])
    finally:
        signal.signal(signal.SIGINT, previous)
    assert seen['handler'] is signal.default_int_handler
    deaf = subprocess.Popen([sys.executable, '-c', 'import signal, time; signal.signal(signal.SIGINT, signal.SIG_IGN); '
                             'time.sleep(60)'], start_new_session=True)
    (tmp_path / runlog.CALLS / 'ddd444.json').write_text(json.dumps({
        'id': 'ddd444', 'pid': deaf.pid, 'host': os.uname().nodename, 'kind': 'query', 'name': 'q',
        'started': '2026-12-10T10:00:00+09:00', 'state': 'running', 'session_id': 's7'}))
    time.sleep(0.3)                                   # its SIGINT handler is set
    assert detach.stop('s7', wait=0.5) == ['ddd444']
    assert deaf.wait(10) == -signal.SIGTERM


def test_inside_codexs_sandbox_a_container_failure_says_why_and_a_call_from_outside_is_not_called_gone(tmp_path,
                                                                                                         monkeypatch):
    """12-10, Codex 0.172 in its default sandbox: pid 1 is codex-linux-sandbox (no variable says so), a job's
    `apptainer exec` fails with a FATAL socket line, and the sandbox's own pid namespace hides calls started outside."""
    from hicrun import engine, run
    proc = tmp_path / 'proc'
    (proc / '1').mkdir(parents=True)
    (proc / '1' / 'cmdline').write_bytes(b'/x/codex-arg0/codex-linux-sandbox\0--sandbox-policy-cwd\0/p\0')
    assert engine.in_codex_sandbox(proc)
    (proc / '1' / 'cmdline').write_bytes(b'/sbin/init\0')
    assert not engine.in_codex_sandbox(proc) and not engine.in_codex_sandbox(tmp_path / 'none')
    fatal = 'FATAL: socket communication error: file file+net unix: getsockopt: operation not permitted\n'
    monkeypatch.setattr(engine, 'in_codex_sandbox', lambda: True)
    assert run.error_line(fatal, 'log').endswith(f'({engine.CODEX_SANDBOX_HINT})')
    assert 'Codex' not in run.error_line('ValueError: no such column\n', 'log')      # a recipe's own error: as it was
    monkeypatch.setattr(engine, 'in_codex_sandbox', lambda: False)
    assert 'Codex' not in run.error_line(fatal, 'log')
    rec = {'id': 'out001', 'pid': 2 ** 22 + 7, 'host': os.uname().nodename, 'state': 'running',
           'pid_ns': 'pid:[1]', 'kind': 'query', 'name': 'q'}
    assert calls.state(rec) == 'running'                       # not visible from here: not judged gone
    assert calls.state({**rec, 'pid_ns': runlog.pid_namespace()}) == 'gone'
