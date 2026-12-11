"""A session's page as a person reads it (hicrun.ui.reading, hicrun.ui.blocks): the agent's answer laid out by
question and joined to the run's records, and the check `hic session answer` makes before it records an answer.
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


def test_a_failed_call_folds_into_the_call_that_ran_it_again_and_out_of_the_counts(work):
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


def test_the_answer_is_laid_out_and_each_cited_call_opens_its_record_in_place(work):
    (work.parent / 'fig.png').write_bytes(b'\x89PNG\r\n\x1a\n' + b'\0' * 8 + (400).to_bytes(4, 'big') + (300).to_bytes(4, 'big'))
    record = _answered(work, ANSWER, [dict(name='m', status='failed', problems=[FAILED]),
                                      dict(name='m', status='1 problem', problems=[LEFT]),
                                      dict(name='ref', status='1 problem', problems=[DESIGN]),
                                      dict(name='unused')])
    site = work.parent / 'site'
    site.mkdir()
    build(History(work), site, datasets={}, catalog_groups=[])
    page = (site / f'session-{record["id"]}.html').read_text()
    text = re.sub(r'<[^>]+>', ' ', page.split('id="rest"')[0])          # the agent's part
    assert '<h1' in page and 'Loops after knockdown' in page                     # the agent's title
    assert '<div class="conclusion"><p>Loops are weaker in B' in page            # the conclusion opens the section
    assert '<a class="m" href="#rec-2"' in page and '(call 2)' not in text       # a citation is a marker
    assert page.count('id="rec-2"') == 1 and page.count('id="rec-3"') == 1        # each record once, under its section
    assert 'Earlier try' in page and 'id="rec-1"' not in page                     # the failure is on its retry's record
    assert re.search(r'Computed on.*?a, b \(d, hg38\).*?chr1 <span class="agent">\(set by the agent\)', page, re.S)
    assert 'Holds for call 3:' in page and page.count('one unit a condition (2 of 2 conditions).') == 1   # the caveat said once
    assert '~9,630' in page and '9.63e+03' not in page
    assert 'Not used by any answer: 1 call' in page and 'id="rec-4"' in page       # what nothing cites, at the end
    assert '<img loading="lazy" src="' in page and 'Pile-ups, A beside B' in page   # the project's figure, shown
    assert '<span class="meaning">strength: the centre</span>' in page      # what the main reading's column means


def test_a_record_says_what_its_main_reading_means_from_the_asset_set():
    call = {'kind': 'measure', 'name': 'insulation_track'}
    assert blocks.column_meaning(call, 'log2_insulation_score').startswith('cooltools log2 insulation score')
    assert blocks.column_meaning(call, 'boundary_strength') == 'prominence of a local minimum'
    assert blocks.column_meaning({'kind': 'measure', 'name': 'none'}, 'x', 'its own words') == 'its own words'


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


# ---- patrol 6: one numbered list of figures, a session's own problems and history, <br> in a cell, the zip's tables

def test_the_answer_s_figures_come_first_in_the_one_numbered_list(work):
    from hicrun import session_folder
    record = _answered(work, 'Done.', [dict(name='m')])
    folder = work / 'sessions' / record['id']
    (folder / 'figures').mkdir()
    for name in ('a.png', 'b.png'):
        (folder / 'figures' / name).write_bytes(b'\x89PNG')
    (work.parent / 'own.png').write_bytes(b'\x89PNG')
    (folder / 'answer.md').write_text('1. figures/b.png\n\n![Mine](own.png)\n')
    assert [p.name for _, p in session_folder.figures(folder)] == ['b.png', 'own.png', 'a.png']
    assert session_folder.figures(folder)[1][0] == 'Mine'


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


def test_the_zip_takes_the_tables_the_answer_and_its_cited_calls_name(work):
    from hicrun import export
    job = work / 'jobs' / 'e1_concordance' / 'group-0123456789abcdef' / 'out'
    job.mkdir(parents=True)
    (job / 'by_chrom.tsv').write_text('chrom\tr\nchr1\t0.97\n')
    (work.parent / 'mine.tsv').write_text('x\n1\n')
    record = _answered(work, 'Per chromosome (call 1); my table: mine.tsv',
                       [dict(name='m', result=f'## Result\nrows\n\n## More\nby_chrom.tsv ({job / "by_chrom.tsv"})\n')])
    session = History(work).sessions[0]
    named = dict(export.cited_tables(work, session))
    assert set(named) == {'call-1-e1_concordance-group-by_chrom.tsv', 'answer-mine.tsv'}


# ---- interactive or headless: one choice at submit, the prompt's few lines and the page's layout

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


def test_a_headless_session_puts_the_analysis_process_first_and_folds_its_figures(work):
    import json
    (work.parent / 'fig.png').write_bytes(b'\x89PNG')
    text = ('## Loops\nWeaker in B.\n\n![Pile-up (call 1).](fig.png)\n\n### How the analysis went\n'
            '1. Loop strength at the control loops (call 1), because the loops were called on controls.\n\n'
            '### What it depends on\n- Assumed the replicates are biological: nobody could answer.\n')
    record = _answered(work, text, [dict(name='m', status='1 problem', problems=[LEFT])])
    path = work / 'sessions' / record['id'] / 'session.json'
    saved = json.loads(path.read_text())
    saved['run'] = 'headless'
    path.write_text(json.dumps(saved))
    site = work.parent / 'site'
    site.mkdir()
    build(History(work), site, datasets={}, catalog_groups=[])
    page = (site / f'session-{record["id"]}.html').read_text()
    order = [page.index(s) for s in ('class="conclusion"', 'class="process"', 'class="callsteps"', 'class="depends"',
                                     'class="figfold"')]
    assert order == sorted(order) and 'class="reading' not in page
    assert 'keep in mind</span>: Loops left out' in page and 'headless run' in page
