"""Failed jobs: a failed job's reason is its log's last exception line, an outside kill is 'stopped', not 'timeout';
a changed copy of the assets is named; a second call of the same job waits for the first and reuses it."""
import types

import pytest

from hicrun import ledger, run

from test_gpu_jobs import MEASURES, PARAMS, lab  # noqa: F401  (the fixture)

TRACE = ('Traceback (most recent call last):\n  File "/opt/recipes/virtual_4c.py", line 31, in parse\n'
         "    raise ValueError(f'{what} is chrom:position or chrom:start-end, got {text!r}')\n"
         "ValueError: region is chrom:position or chrom:start-end, got 'chrXmat'\n")


def _failing(lab, monkeypatch, text, code):
    def fake_run(argv, stdout=None, **kwargs):
        stdout.write(text)
        stdout.flush()
        return types.SimpleNamespace(returncode=code)
    monkeypatch.setattr(run.subprocess, 'run', fake_run)
    return run.run_job('plain', 's', 'plain.py', {'map': f'{lab.data}::/resolutions/5000'}, dict(PARAMS), {})


def test_a_failed_jobs_first_line_names_the_exception_of_its_log(lab, monkeypatch):
    job = _failing(lab, monkeypatch, TRACE, 1)
    first = job.error.splitlines()[0]
    assert "ValueError: region is chrom:position or chrom:start-end, got 'chrXmat'" in first
    assert str(job.folder / 'log.txt') in first
    assert [e['error_kind'] for e in ledger.read('job')] == ['data']


def test_a_log_without_an_error_line_says_so_and_a_long_line_is_cut(lab, monkeypatch):
    job = _failing(lab, monkeypatch, 'some output\n', 1)
    assert f'no error line in {job.folder / "log.txt"}' in job.error.splitlines()[0]
    long = 'ValueError: invalid literal for int() with base 10: ' + 'x' * 5000
    assert len(run.error_line(long, 'log.txt')) < run.ERROR_LINE + 100
    # a refusal naming several ways out is printed whole, the last way included
    refusal = 'ValueError: ' + 'the map is at 40000 bp: give resolution=5000, or caller=dots, ' * 8 + \
        'or give a loop list instead (reference_loops calls={name: BEDPE})'
    assert run.error_line(refusal, 'log.txt') == refusal


@pytest.mark.parametrize('code', [137, 143, -9])
def test_an_outside_kill_is_stopped_not_a_timeout(code):
    assert run.error_kind(code, 'Killed\n') == 'stopped'


def test_a_failed_jobs_problem_names_every_failed_job_with_its_reason(tmp_path, monkeypatch):
    """Four of four jobs failed: the problem names all four, each with its exception line."""
    import hicrun
    from hicrun import api
    from hicrun.run import JobResult
    from test_result_file import _fake, _record, _registry
    ds = _registry(tmp_path)
    _fake(tmp_path, monkeypatch, {'frac': _record('frac', ['A'])}, lambda m, l: {'A': 1})
    real = api.run_many

    def failing(jobs, cores_per_job=1):
        out = real(jobs, cores_per_job)
        return [r if j['measure'] == 'map_depth' else
                JobResult(r.label, r.folder, {}, {}, {}, [], 0, False,
                          error=f'frac {r.label} failed (exit 1): ValueError: bad {r.label} (log {r.folder}/log.txt)\nx')
                for j, r in zip(jobs, out)]
    monkeypatch.setattr(api, 'run_many', failing)
    r = hicrun.measure('frac', ds)
    (p,) = [x for x in r.problems if x['kind'] == 'failed jobs']
    assert all(f'ValueError: bad {s}' in p['text'] for s in ('wt0', 'wt1', 'ko2', 'ko3')) and 'more' not in p['text']
    assert p['means'] == 'these have no values in this call' and p['action'].endswith('reuses the jobs that ended')


def test_a_changed_copy_of_the_assets_is_named_in_the_run_log_and_each_result(tmp_path, monkeypatch):
    """HICRUN_ASSETS pointing to a patched copy left no mark; the run log head and each result name the set used
    and, where it is not the configured one, whether its content is."""
    from pathlib import Path
    from hicrun import config, page, runlog
    registered, copy = tmp_path / 'registered', tmp_path / 'copy'
    for root in (registered, copy):
        (root / 'recipes').mkdir(parents=True)
        (root / 'recipes' / 'm.py').write_text('x = 1\n')
    cfg = tmp_path / 'config.yaml'
    cfg.write_text(f'assets: {registered}\n')
    monkeypatch.setenv('HICRUN_CONFIG', str(cfg))
    monkeypatch.setattr(config, 'assets', lambda: Path(copy))
    assert 'same content as the configured' in config.assets_text()
    (copy / 'recipes' / 'm.py').write_text('x = 2\n')                 # patched
    text = config.assets_text()
    assert f'NOT the configured {registered}' in text and config.assets_digest(registered) in text
    assert config.assets_digest(copy) in text and config.assets_digest(copy) != config.assets_digest(registered)
    assert text in page.page('measure', 'm', 'line', [], [], '', [page.reading('a', 1)], [], [])
    runlog.write('measure', 'm', 'ok', tmp_path / 'a' / 'RESULT.md', work=tmp_path / 'w')
    assert text in (tmp_path / 'w' / 'RUNLOG.md').read_text()
    monkeypatch.setattr(config, 'assets', lambda: Path(registered))   # the registered set itself: no mark
    assert 'HICRUN_ASSETS' not in config.assets_text()
    monkeypatch.setenv('HICRUN_CONFIG', str(tmp_path / 'none.yaml'))
    (tmp_path / 'none.yaml').write_text(f'assets: {tmp_path / "missing"}\n')
    monkeypatch.setattr(config, 'assets', lambda: Path(copy))       # no configured set on disk: nothing to mark
    assert 'HICRUN_ASSETS' not in config.assets_text()


def test_a_second_call_of_the_same_job_waits_for_the_first_and_reuses_it(lab, monkeypatch):
    """A hand-started measure and a query's step with the same job share one folder; the second waits on the
    folder's lock (held here as another process would) and reuses the result instead of writing beside it."""
    import json
    import threading
    first = run.run_job('plain', 's', 'plain.py', {'map': f'{lab.data}::/resolutions/5000'}, dict(PARAMS), {})
    (first.folder / 'result.json').unlink()                          # as if the first were still running
    ran = len(lab.calls)
    lock = open(first.folder / '.lock', 'w')
    run.fcntl.flock(lock, run.fcntl.LOCK_EX)
    done = []
    worker = threading.Thread(target=lambda: done.append(run.run_job(
        'plain', 's', 'plain.py', {'map': f'{lab.data}::/resolutions/5000'}, dict(PARAMS), {})))
    worker.start()
    worker.join(0.5)
    assert worker.is_alive() and not done                           # waits on the lock
    (first.folder / 'result.json').write_text(json.dumps({'tables': {}, 'files': {}, 'facts': {'x': 1}, 'notes': []}))
    run.fcntl.flock(lock, run.fcntl.LOCK_UN)
    worker.join()
    assert done[0].reused and done[0].facts == {'x': 1} and len(lab.calls) == ran
