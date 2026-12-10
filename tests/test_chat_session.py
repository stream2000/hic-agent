"""`hic session` (hicrun.setup.session): a conversation in an agent's own chat recorded as a session of the work folder,
with its questions, the calls made between a question and its answer, and the answers, as hic ui, hic history and
hic export read it. Calls are made with runlog.call as hic query makes them; no agent, engine or network."""
import json
import re
import time

import pytest

from hicrun import config, ledger, runlog
from hicrun.setup import session
from hicrun.ui.history import History


@pytest.fixture
def work(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    for name in (runlog.SESSION_ENV, *(var for var, _ in session.AGENT_ENV)):
        monkeypatch.delenv(name, raising=False)
    return tmp_path


def _call(work, name):
    folder = work / 'queries' / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'RESULT.md').write_text(f'# query {name}\n')
    with runlog.call('query', name):
        ledger.append(kind='query', query=name, folder=str(folder))
        runlog.write('query', name, 'ok', folder / 'RESULT.md')


def test_a_question_its_calls_a_follow_up_and_the_answers_make_one_session(work, monkeypatch, capsys):
    _call(work, 'before')                                         # no question open: outside any session
    monkeypatch.setenv('CLAUDECODE', '1')
    record = session.start('Do the compartments change?')
    _call(work, 'first')
    session.answer('They do: 4.4% of bins switch.')
    _call(work, 'between')                                        # answered: outside again
    session.follow_up('Does it hold at equal depth?')
    _call(work, 'second')
    session.answer('Yes (+1.09 log2).')
    folder = work / 'sessions' / record['id']
    saved = json.loads((folder / 'session.json').read_text())
    assert saved['agent'] == 'claude chat' and saved['status'] == 'done' and saved['mode'] == 'chat'
    assert [t['question'] for t in saved['turns']] == ['Do the compartments change?', 'Does it hold at equal depth?']
    assert saved['calls'] == ['queries/first', 'queries/second']
    answer = (folder / 'answer.md').read_text()
    assert 'They do: 4.4% of bins switch.' in answer and 'Yes (+1.09 log2).' in answer     # both answers kept
    # each answer makes the session's report (as hic ask and hic serve do when theirs ends): nobody types hic report
    report = re.sub(r'<[^>]+>', '', (folder / 'report' / 'report.html').read_text())    # its text, values marked or not
    assert saved['report'] == 'report/report.html' and '+1.09 log2' in report
    history = History(work)
    assert [c['name'] for c in history.sessions[0]['items']] == ['first', 'second']
    assert sorted(c['name'] for group in history.outside for c in group) == ['before', 'between']
    from hicrun import calls
    assert str(folder / 'answer-2.md') in calls.history_text(0)       # the follow-up's own answer file


def test_answer_needs_an_open_question_and_a_new_start_stops_an_unanswered_one(work):
    with pytest.raises(SystemExit, match='no open question'):
        session.answer('text')
    first = session.start('Q1')
    second = session.start('Q2')
    old = json.loads((work / 'sessions' / first['id'] / 'session.json').read_text())
    assert old['status'] == 'stopped' and old['error']
    assert runlog.chat_session(work) == second['id']
    with pytest.raises(SystemExit, match='empty'):
        session.answer('  ')


def test_a_question_left_open_for_hours_takes_no_more_calls(work):
    record = session.start('Q')
    pointer = work / 'sessions' / runlog.CHAT_POINTER
    stale = json.loads(pointer.read_text())
    stale['asked'] = time.time() - (runlog.CHAT_OPEN_HOURS + 1) * 3600
    pointer.write_text(json.dumps(stale))
    assert runlog.chat_session(work) is None
    _call(work, 'later')
    assert [c['name'] for c in History(work).sessions[0]['items']] == [] and record['id']


def test_under_hic_ask_the_commands_do_nothing(work, monkeypatch, capsys):
    monkeypatch.setenv(runlog.SESSION_ENV, 'ask-1')
    assert session.main(['start', 'Q']) == 0 and not (work / 'sessions').exists()
    _call(work, 'q')
    assert runlog.calls_of(work)[0]['session_id'] == 'ask-1'


def test_answer_from_stdin_or_a_file(work, tmp_path, monkeypatch):
    import io
    session.main(['start', 'Q'])
    monkeypatch.setattr('sys.stdin', io.StringIO('From stdin.\n'))
    assert session.main(['answer']) == 0
    sid = runlog.chat_session(work) or json.loads((work / 'sessions' / runlog.CHAT_POINTER).read_text())['id']
    assert (work / 'sessions' / sid / 'answer.md').read_text() == 'From stdin.\n'
    session.main(['ask', 'Q2'])
    (tmp_path / 'a.md').write_text('From a file.')
    assert session.main(['answer', '--file', str(tmp_path / 'a.md')]) == 0
    assert (work / 'sessions' / sid / 'answer-2.md').read_text() == 'From a file.\n'
