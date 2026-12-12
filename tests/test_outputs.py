"""Optional output hooks see only the outer call and cannot turn a completed analysis into a failed one."""
from hicrun import outputs, runlog, schedule
from test_decision_page import RECORDS, _query


def test_sections_see_logged_query_and_collectors_see_final_page(tmp_path, monkeypatch, capsys):
    session = tmp_path / 'work' / 'sessions' / 'example'
    session.mkdir(parents=True)
    monkeypatch.setenv('HICRUN_SESSION_ID', 'example')
    events = []

    def section(call):
        events.append((call, runlog.entries()[-1]['status']))
        pictures = call.result_path.parent / 'figures'
        pictures.mkdir()
        (pictures / 'previous.png').write_bytes(b'old')
        (pictures / 'current.png').write_bytes(b'new')
        return '## Figures\n- figures/current.png: extra text'

    def collect(call):
        events.append(call.result_path.read_text())

    with outputs.use(sections=(section,), collectors=(collect, outputs.session_files)):
        out = _query(tmp_path, monkeypatch, RECORDS)
    (call, status), collected = events
    assert (call.kind, call.name, call.number, call.status) == ('query', 'q', out.entry, status)
    assert status == out.status == '2 problems, 1 open fork'
    step = out.results['e1']
    assert {s.label: s.table_dir for s in call.sources} == {k: j.folder for k, j in step.jobs.items()}
    assert collected.endswith('## Figures\n- figures/current.png: extra text\n')
    assert [p.name for p in (session / 'figures').iterdir()] == [f'call-{out.entry}-current.png']
    assert collected == out.text == out.result_path.read_text() == capsys.readouterr().out
    assert (session / 'calls' / f'call-{out.entry}-RESULT.md').read_text() == out.text
    assert 'extra text' not in step.text


def test_output_failures_allow_other_handlers_to_finish(tmp_path, monkeypatch, capsys):
    seen = []

    def broken(call):
        raise ValueError('missing export directory')

    with outputs.use(sections=(broken, lambda call: 3, lambda call: 'still here'), collectors=(broken, seen.append)):
        out = _query(tmp_path, monkeypatch, RECORDS)
    assert out.text.endswith('still here\n') and out.text == out.result_path.read_text()
    assert len(seen) == 1 and seen[0].status == out.status == runlog.entries()[-1]['status']
    errors = capsys.readouterr().err
    assert errors.count('missing export directory') == 2 and 'Markdown' in errors


def test_nested_selection_is_local_to_each_parallel_call(tmp_path, monkeypatch):
    from hicrun import api, config
    monkeypatch.setattr(config, 'work', lambda: tmp_path)

    def publish(name):
        folder = tmp_path / name
        folder.mkdir()
        result = api.QueryResult(name, folder)
        result.text = 'core\n'
        result.result_path.write_text(result.text)
        return outputs.publish('query', name, result)

    def custom():
        with outputs.use(sections=()):
            disabled = publish('off')
        return disabled, publish('on')

    with outputs.use(sections=(lambda call: call.name,), collectors=()):
        assert schedule.batch([custom, lambda: publish('other')], 2) == [
            ('core\n', 'core\n\non\n'), 'core\n\nother\n']
