"""`hic wait`: job states read from the job folders, the summary, the change and timeout exits, and no writes."""
import fcntl
import io
import json
import threading
import time

from hicrun import cli, config, run


def _jobs(work):
    jobs = work / 'jobs' / 'compartment_baseline'
    done, running, failed = (jobs / f'{label}-k{i}' for i, label in enumerate(('reference', 'pooled', 'condition')))
    for folder in (done, running, failed):
        folder.mkdir(parents=True)
        (folder / '.lock').write_text('')
        (folder / 'job.json').write_text('{}')
    (done / 'result.json').write_text('{}')
    (running / 'log.txt').write_text('/usr/bin/apptainer exec ...\nMerging 10 maps\nICE chr5: iteration 50, variance is 0.01\n'
                                     '  continuation line\nUserWarning: noise\n')
    (failed / 'log.txt').write_text('cmd\nTraceback (most recent call last):\n  File "x.py", line 1\n'
                                    '    raise ValueError("no map")\nValueError: no map\n')
    entries = [dict(kind='job', measure='compartment_baseline', seconds=60, reused=False),
               dict(kind='job', measure='compartment_baseline', seconds=120, reused=False),
               dict(kind='job', measure='compartment_baseline', seconds=5, reused=True),
               dict(kind='job', measure='compartment_baseline', folder=str(failed), error=True, error_kind='data')]
    (work / 'ledger.jsonl').write_text(''.join(json.dumps(e) + '\n' for e in entries))
    lock = open(running / '.lock')
    fcntl.flock(lock, fcntl.LOCK_EX)   # as run_job holds it while the job runs
    return done, running, failed, lock


def _snapshot(work):
    return {str(p): (p.stat().st_mtime_ns, p.stat().st_size) for p in work.rglob('*')}


def test_states_and_summary(tmp_path):
    done, running, failed, lock = _jobs(tmp_path)
    states = run.job_states(tmp_path)
    assert {f: s for f, (s, _) in states.items()} == {done: 'done', running: 'running', failed: 'failed'}
    text = run.wait_summary(states, work=tmp_path)
    lines = text.splitlines()
    assert lines[0] == 'jobs: 1 done, 1 running, 1 failed'
    assert lines[1].startswith('running  compartment_baseline pooled')
    assert 'typically 1.5 min, 2 earlier runs' in lines[1] and lines[1].endswith('ICE chr5: iteration 50, variance is 0.01')
    assert lines[2].startswith('failed   compartment_baseline condition') and ' data ' in lines[2]
    assert str(failed / 'log.txt') in lines[2]
    lock.close()


def test_summary_is_capped(tmp_path):
    now = time.time()
    states = {tmp_path / 'jobs' / 'm' / f'r{i}-k': ('running', now - 10) for i in range(12)}
    states.update({tmp_path / 'jobs' / 'm' / f'x{i}-k': ('failed', now - 3600) for i in range(5)})
    lines = run.wait_summary(states, work=tmp_path, shown=10, now=now).splitlines()
    assert lines[0] == 'jobs: 0 done, 12 running, 5 failed'
    assert len(lines) == 13 and lines[-2] == '+2 more'
    assert lines[-1] == '5 earlier failed job(s) not listed (hic ledger job)'   # failed before these jobs started


def test_timeout_exit_and_read_only(tmp_path):
    *_, lock = _jobs(tmp_path)
    before = _snapshot(tmp_path)
    out = io.StringIO()
    assert run.wait(timeout=0.3, poll=0.05, work=tmp_path, out=out) == 0
    assert 'still running' in out.getvalue() and 'running  compartment_baseline pooled' in out.getvalue()
    assert _snapshot(tmp_path) == before
    lock.close()


def test_a_finished_job_does_not_end_the_wait_a_failed_one_does(tmp_path):
    _, running, _, lock = _jobs(tmp_path)
    other = running.parent / 'second-k9'
    other.mkdir()
    (other / '.lock').write_text('')
    (other / 'job.json').write_text('{}')
    held = open(other / '.lock')
    fcntl.flock(held, fcntl.LOCK_EX)

    def finish_then_fail():
        time.sleep(0.2)
        (running / 'result.json').write_text('{}')      # a job finishes: inside a query this happens all the time
        lock.close()
        time.sleep(0.4)
        held.close()                                    # a job ends without a result: failed

    threading.Thread(target=finish_then_fail).start()
    out = io.StringIO()
    started = time.time()
    assert run.wait(timeout=10, poll=0.05, work=tmp_path, out=out) == 0
    assert 0.5 < time.time() - started < 5
    assert '1 job(s) failed' in out.getvalue()


def test_returns_when_no_job_runs_and_no_call_ends(tmp_path):
    _, running, _, lock = _jobs(tmp_path)

    def finish():
        time.sleep(0.1)
        (running / 'result.json').write_text('{}')
        lock.close()

    threading.Thread(target=finish).start()
    out = io.StringIO()
    assert run.wait(timeout=10, poll=0.05, work=tmp_path, out=out, idle=0.3) == 0
    assert 'no job has run for' in out.getvalue()


def test_nothing_running_and_cli(tmp_path, monkeypatch, capsys):
    (tmp_path / 'jobs' / 'm' / 'a-k').mkdir(parents=True)
    (tmp_path / 'jobs' / 'm' / 'a-k' / 'result.json').write_text('{}')
    monkeypatch.setenv('HICRUN_WORK', str(tmp_path))
    config.config.cache_clear()
    try:
        assert cli.main(['wait', '--timeout', '5']) == 0
    finally:
        config.config.cache_clear()
    out = capsys.readouterr().out
    assert 'nothing is running' in out and 'jobs: 1 done, 0 running, 0 failed' in out
    assert run.wait(timeout=10_000, work=tmp_path, out=io.StringIO()) == 0   # the cap applies; returns at once here
