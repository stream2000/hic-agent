"""A session's page as a person reads it (hicrun.ui.reading, hicrun.ui.blocks): the agent's answer as written, then the
session's figures and one line per call; the session folder as the one place of its figures and tables; the check
`hic session answer` makes before it records an answer.
Calls are made with runlog.call as hic measure makes them; synthetic records only; no agent, engine or network."""
import re

import pytest

from hicrun import config, ledger, runlog
from hicrun.setup import session
from hicrun.ui import blocks, build, reading
from hicrun.ui.history import History

DESIGN = {'kind': 'design', 'object': 'one unit a condition', 'measure': 'm', 'n': 2, 'of': 2, 'unit': 'conditions',
          'items': ['A', 'B'], 'text': 'One unit a condition for A, B.', 'means': 'a difference between these maps'}
LEFT = {'kind': 'left out', 'object': 'loops', 'n': 2, 'of': 2, 'unit': 'samples', 'items': ['a', 'b'],
        'text': 'n_loops_left_out 9.63e+03 of 1.26e+04.', 'means': ''}
FAILED = {'kind': 'failed jobs', 'object': 'jobs of m', 'measure': 'm', 'n': 1, 'of': 1, 'unit': 'jobs',
          'items': ['group'], 'text': 'm group failed (exit 143): no error line in /x/log.txt (log /x/log.txt).'}


@pytest.fixture
def work(tmp_path, monkeypatch):
    work = tmp_path / 'proj' / 'hic'
    work.mkdir(parents=True)
    monkeypatch.setattr(config, 'work', lambda: work)
    monkeypatch.chdir(tmp_path / 'proj')
    for name in (runlog.SESSION_ENV, *(var for var, _ in session.AGENT_ENV)):
        monkeypatch.delenv(name, raising=False)
    return work


def _call(work, name, status='ok', problems=(), changed=None, params=None, result='## Result\n| reading | value |\n'
          '|---|---|\n| strength (main: the centre) | A 2.75; B 1.37 |\n'):
    folder = work / name / f'{len(list(work.glob(name + "/*"))):02d}'
    folder.mkdir(parents=True)
    (folder / 'RESULT.md').write_text(f'# measure {name}\n\n{result}')
    with runlog.call('measure', name):
        ledger.append(kind='measure', measure=name, folder=str(folder), dataset='d', assembly='hg38',
                      samples={'a': 'A', 'b': 'B'}, params=params or {'resolution': 10000, 'chroms': ['chr1']},
                      changed=changed or {'chroms': {'default': 'all_nuclear', 'value': ['chr1']}})
        return runlog.write('measure', name, status, folder / 'RESULT.md', problems=list(problems))


def _answered(work, text, calls=()):
    record = session.start('Are loops weaker?', agent='claude')
    for call in calls:
        _call(work, **call)
    session.answer(text)
    return record


ANSWER = '''# Loops after knockdown
## Loops
Loops are weaker in B, about half as strong.

![Pile-ups, A beside B (call 2).](fig.png)

### What was done
Loop strength at the control loops (call 2), against A (call 3).

### What it depends on
- One map a condition (calls 3).

| condition | strength |
|---|---|
| A | 2.75 |
| B | 1.37 |

Centre strength (call 2).
'''


def test_citations_are_read_as_call_numbers_with_ranges():
    assert reading.numbers('12–16, 18') == [12, 13, 14, 15, 16, 18]
    assert reading.numbers('4, 5 and 13') == [4, 5, 13]
    assert reading.cited('Loops (call 9) and (calls 12-13); not call 7, not (2 calls)') == [9, 12, 13]
    assert reading.cited('A table (call 15; my summary of its rows):') == [15]


def test_values_read_as_a_person_writes_them():
    assert blocks.region_text('chr21:24000000-32000000') == 'chr21:24–32 Mb'
    assert blocks.plain('resolution', 500000) == '500 kb' and blocks.plain('chroms', ['chr1', 'chr2']) == 'chr1, chr2'
    assert blocks.plain('equal_depth', False) == 'each map at its own depth'
    assert blocks.number('9.63e+03') == '~9,630' and blocks.number(12636) == '12,636'      # a rounded count says so
    assert blocks.span_text([4, 5, 12, 13, 14, 16]) == '4, 5, 12–14, 16'


def test_the_header_counts_leave_out_a_failure_run_again_and_a_design_caveat(work):
    _call(work, 'm', 'failed', [FAILED])
    _call(work, 'm', '1 problem', [LEFT])
    _call(work, 'other', '1 problem', [DESIGN])
    calls = History(work).outside[0]
    assert blocks.retries(calls) == {1: 2}
    assert blocks.counts(calls) == (3, 1, 0, 1)          # the caveat is not counted, the repaired failure is not failed
    assert blocks.failure_text(calls[0]).startswith('stopped')
    lines = blocks.summary(None, calls)
    assert lines[0] == '3 calls on d: 2 finished; 1 failed on the first try and was run again (1 → 2).'
    assert any(line.startswith('Holds for call 3: one unit a condition') for line in lines)
    assert not any('e+0' in line for line in lines)


def test_the_answer_is_shown_as_written_with_its_calls_marked_and_one_line_per_call_below(work):
    (work.parent / 'fig.png').write_bytes(b'\x89PNG\r\n\x1a\n')
    record = _answered(work, ANSWER, [dict(name='m', status='failed', problems=[FAILED]),
                                      dict(name='m', status='1 problem', problems=[LEFT]),
                                      dict(name='ref', status='1 problem', problems=[DESIGN]),
                                      dict(name='unused')])
    site = work.parent / 'site'
    site.mkdir()
    build(History(work), site, datasets={}, catalog_groups=[])
    page = (site / 'sessions' / record['id'] / 'index.html').read_text()
    answer = page.split('class="card answer"')[1].split('</section>')[0]
    assert 'Loops after knockdown' in page and '<h1>Loops after knockdown' not in answer     # its title is the page's
    order = [answer.index(s) for s in ('<h2>Loops</h2>', 'Loops are weaker', '<figure>', '<h3>What was done',
                                       '<h3>What it depends on', '<table>', 'Centre strength')]
    assert order == sorted(order)                                       # the agent's order, nothing moved
    assert '<a class="m" href="#call-2"' in answer and '(call 2)' not in re.sub(r'<[^>]+>', ' ', answer)
    assert '<b>Figure 1.</b> Pile-ups, A beside B' in answer             # its number among the session's figures
    lines = page.split('class="calllines"')[1]
    assert all(f'id="call-{n}"' in lines for n in (1, 2, 3, 4))       # every call, one line each, nothing folded
    assert re.search(r'id="call-2".*?a, b \(d, hg38\).*?chr1 <span class="agent">\(set by the agent\)', lines, re.S)
    assert 'failed</span>: stopped' in lines and 'Loops left out' not in lines and 'In short' not in page
    keep = page.split('id="keep"')[1].split('</section>')[0]            # each problem once, above the calls
    assert '<b>Loops left out' in keep and '<b>One unit a condition' in keep and 'Failed' not in keep


def test_a_session_of_calls_without_an_answer_shows_its_figures_and_calls_and_says_nothing_was_stopped(work):
    import json
    record = session.start('Show VCAM1', agent='claude')
    _call(work, 'm')
    folder = work / 'sessions' / record['id']
    saved = json.loads((folder / 'session.json').read_text())
    saved['status'] = 'done'
    (folder / 'session.json').write_text(json.dumps(saved))
    (folder / 'figures').mkdir()
    (folder / 'figures' / 'call-1-region_tracks.png').write_bytes(b'\x89PNG')
    site = work.parent / 'site'
    site.mkdir()
    build(History(work), site, datasets={}, catalog_groups=[])
    page = (site / 'sessions' / record['id'] / 'index.html').read_text()
    assert 'stopped before an answer' not in page and '<details open><summary>Figures (1)' in page
    assert 'id="call-1"' in page


def test_a_citation_of_a_call_that_is_not_there_is_said_on_the_page_and_refused_when_recorded(work):
    with pytest.raises(SystemExit, match=r'calls? 7 that the run log does not have.*files that are not there: nope.png'):
        _answered(work, 'Weaker (call 7). ![x](nope.png)', [dict(name='m')])
    session.answer('Weaker (call 1).')                                   # corrected: recorded
    calls_, files = session.missing('Weaker (call 9).', work, work / 'sessions')
    assert calls_ == [9] and files == []


def test_the_help_of_answer_is_what_the_agent_is_told(capsys):
    with pytest.raises(SystemExit):
        session.main(['answer', '--help'])
    said = capsys.readouterr().out
    assert 'The conclusion in one to three plain sentences' in said and '(call 9)' in said
    assert 'hic checks that each call and file you cite exists' in said


# ---- the session folder as the one place of its figures and tables; a session's own problems and history; <br>

def test_a_call_s_figures_and_tables_go_into_the_session_folder_once_and_the_answer_s_come_first(work):
    from hicrun import session_folder
    job = work / 'jobs' / 'e1_concordance' / 'group-0123456789abcdef' / 'out'
    job.mkdir(parents=True)
    (job / 'by_chrom.tsv').write_text('chrom\tr\nchr1\t0.97\n')
    record = _answered(work, 'Done.', [dict(name='m', result=f'## Result\nrows\n\n## More\nby_chrom.tsv ({job / "by_chrom.tsv"})\n')])
    folder = work / 'sessions' / record['id']
    result = next(work.glob('m/*/RESULT.md'))
    (result.parent / 'figures').mkdir()
    (result.parent / 'figures' / 'decay_curve.png').write_bytes(b'\x89PNG a')
    (result.parent / 'values.tsv').write_text('x\n1\n')
    call = {'number': 1, 'path': result}
    session_folder.collect(work, record['id'], call)
    session_folder.collect(work, record['id'], call)                   # again: the same file is left, not copied twice
    assert sorted(p.name for p in (folder / 'figures').iterdir()) == ['call-1-decay_curve.png']
    assert sorted(p.name for p in (folder / 'tables').iterdir()) == ['call-1-e1_concordance-group-by_chrom.tsv',
                                                                     'call-1-values.tsv']
    assert session_folder.place(result.parent / 'figures' / 'decay_curve.png', folder / 'figures', 'decay_curve.png') \
        == folder / 'figures' / 'call-1-decay_curve.png'               # the answer naming it: the same file, once
    (folder / 'figures' / 'own.png').write_bytes(b'\x89PNG b')
    (folder / 'answer.md').write_text(f'![Decay]({result.parent / "figures" / "decay_curve.png"})\n')
    # the answer names the call's own file; its hard link in figures/ is the same file, and comes first
    assert [p.name for _, p in session_folder.figures(folder)] == ['call-1-decay_curve.png', 'own.png']


def test_problems_and_history_read_the_session_given_or_the_runs_own(work, monkeypatch):
    from hicrun import calls, mcp
    first = _answered(work, 'One.', [dict(name='m', status='1 problem', problems=[LEFT])])
    second = _answered(work, 'Two.', [dict(name='other', status='1 problem', problems=[DESIGN])])
    mine = runlog.problems_text(session=second['id'])
    assert mine.startswith(f'# Problems of session {second["id"]}') and 'loops' not in mine and 'one unit' in mine
    assert 'loops' in runlog.problems_text()                              # the whole work folder
    text = calls.history_text(session=first['id'])
    assert 'call 1: measure m' in text and 'other' not in text
    monkeypatch.setenv(runlog.SESSION_ENV, second['id'])                 # a headless run: its own session by default
    assert calls.scope() == second['id'] and calls.scope(everything=True) is None
    assert mcp._argv('hic_problems', {}) == ['problems', '--all']        # over MCP, no session given: every call
    assert mcp._argv('hic_history', {'session': first['id']})[-2:] == ['--session', first['id']]
    assert mcp._argv('hic_problems', {'all': True}) == ['problems', '--all']


def test_a_line_break_in_a_table_cell_is_kept_and_nothing_else_passes():
    from hicrun.ui import markdown
    html = markdown.render('| a |\n|---|\n| 0.905<br>0.959 <b>x</b> |')
    assert '0.905<br>0.959 &lt;b&gt;x&lt;/b&gt;' in html and '&lt;br&gt;' not in html


def test_the_zip_is_the_session_folder_and_the_result_pages_of_the_calls_its_answer_cites(work):
    import io, zipfile
    from hicrun import session_folder
    record = _answered(work, 'Weaker (call 2).', [dict(name='m'), dict(name='m')])
    names = zipfile.ZipFile(io.BytesIO(session_folder.zip_bytes(work, record['id']))).namelist()
    sid = record['id']
    assert f'{sid}/answer.md' in names and f'{sid}/calls/call-2-RESULT.md' in names
    assert f'{sid}/calls/call-1-RESULT.md' not in names and len(names) == len(set(names))


# ---- interactive or headless: one choice at submit, the prompt's few lines

def test_the_run_choice_changes_only_the_prompt_s_few_lines():
    from hicrun.setup import ask
    assert ask.check_run(None) == 'interactive' and ask.check_run('headless') == 'headless'
    with pytest.raises(ValueError, match='interactive .* or headless'):
        ask.check_run('batch')
    interactive, headless = ask.run_lines('interactive', replies=True), ask.run_lines('headless', replies=True)
    assert ask.ASK_PREFIX in interactive and 'figures' in interactive
    assert ask.ASK_PREFIX not in headless and 'What it depends on' in headless and 'headless' in headless
    assert 'headless' not in interactive.lower()                       # asking is never said of a headless run
    assert ask.ASK_PREFIX not in ask.run_lines('interactive', replies=False)   # hic ask in a terminal: no reply path




# ---- the report served where its links resolve; each figure, table and result page once

def test_the_served_report_and_every_image_it_links_are_found(work, monkeypatch):
    import threading, urllib.request
    from hicrun import session_folder, ui
    record = session.start('Are loops weaker?', agent='claude')
    _call(work, 'm')
    result = next(work.glob('m/*/RESULT.md'))
    (result.parent / 'figures').mkdir()
    for name in ('decay_curve.png', 'other.png'):
        (result.parent / 'figures' / name).write_bytes(b'\x89PNG\r\n\x1a\n' + name.encode())
    session_folder.collect(work, record['id'], {'number': 1, 'path': result})      # as the call's end does
    session.answer('Weaker (call 1).\n\n![Decay (call 1).](figures/call-1-decay_curve.png)\n')   # makes the report
    server = {}

    class Server(ui.HTTPServer):
        def __init__(self, address, handler):
            super().__init__(('127.0.0.1', 0), handler)
            server['it'] = self
    monkeypatch.setattr(ui, 'HTTPServer', Server)
    thread = threading.Thread(target=ui.serve, args=(work, 0), daemon=True)
    thread.start()
    while 'it' not in server:
        assert thread.is_alive()
    base = f'http://127.0.0.1:{server["it"].server_port}/'
    page = urllib.request.urlopen(base + f'{record["id"]}').read().decode()
    href = re.search(r'href="([^"]*report\.html)"', page)[1]
    served = urllib.request.urlopen(base + href).read().decode()
    sources = re.findall(r'<img [^>]*src="([^"]+)"', served)
    assert len(sources) == 2                                    # the body's figure, and the fold's other one: each once
    for src in sources:
        assert urllib.request.urlopen(urllib.parse.urljoin(base + href, src)).status == 200
    link = re.search(r'href="([^"]*RESULT\.md)"', served)[1]
    assert link.startswith('../calls/') and urllib.request.urlopen(urllib.parse.urljoin(base + href, link)).status == 200
    server['it'].shutdown()
    import io, zipfile
    names = zipfile.ZipFile(io.BytesIO(session_folder.zip_bytes(work, record['id']))).namelist()
    assert sum(n.endswith('RESULT.md') for n in names) == 1             # the result page once, in calls/


def test_a_comparison_links_the_figure_its_measure_drew_instead_of_drawing_it_again(tmp_path, monkeypatch):
    import json, os
    from types import SimpleNamespace
    from hicrun import figures
    measured = tmp_path / 'measure'
    (measured / 'figures').mkdir(parents=True)
    (measured / 'figures' / 'decay_curve.png').write_bytes(b'png')
    (measured / 'figures' / 'figures.json').write_text(json.dumps([{'name': 'decay_curve', 'title': 'Decay',
                                                                     'file': 'decay_curve.png', 'jobs': ['/j/1']}]))
    job = figures.Job('a', '/j/1')
    monkeypatch.setattr(figures, 'result_jobs', lambda call: {'decay_curve': [job]})
    monkeypatch.setattr(figures, 'catalog', lambda assets=None: {'decay_curve': {'measure': 'decay_curve'}})
    monkeypatch.setattr(figures, 'plan', lambda *a: [({'name': 'decay_curve', 'title': 'Decay'}, [job], None)])
    monkeypatch.setattr(figures, 'render', lambda *a, **k: pytest.fail('drawn again'))
    call = SimpleNamespace(result_path=tmp_path / 'compare' / 'RESULT.md', measured_folder=measured,
                           number=5, work=tmp_path)
    entries = figures.draw_call(call)
    assert entries[0]['file'] == 'decay_curve.png'
    assert os.path.samefile(tmp_path / 'compare' / 'figures' / 'decay_curve.png', measured / 'figures' / 'decay_curve.png')
    # A different reference changes the ratios even with the same underlying tables.
    job.query = {'reference': 'KO'}
    monkeypatch.setattr(figures, 'render', lambda fig, jobs, path, **kw: {'reference': jobs[0].query['reference']})
    assert figures.draw_call(call) == [{'reference': 'KO'}]
