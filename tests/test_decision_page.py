"""The decision page, rendered once in the core from records (hicrun.page: gates, readings, forks): the status line
with both counts, Problems with gates only (two lines each, self-contained), Choices in one line, Result tables (the
third column the basis or range, and a pointer to a fork that names the row), each fork under its section, one line of
More naming a steps.tsv that exists. The core opens no fork of its own: an open fork is written only when every reading
an asset declared as ways to read one thing has a conclusion and the conclusions differ, whatever the numbers; a
settled fork is one line, counted in the heading. REPORT.md holds every record in full; the run log line counts the open
forks and PROBLEMS.md gathers them. Measures, comparisons and queries share the page's sections and their order.
Synthetic rows and faked jobs only."""
import pytest

import hicrun
from hicrun import api, page, result as rs, runlog

from test_result_file import _fake, _fake_compare_job, _record, _registry

AXIS = {'kind': 'validity', 'when': 'off_axis > 0', 'object': 'regions', 'count': 'off_axis',
        'means': 'another vector follows genes better there; read both', 'action': 'axis=genes'}

RECORDS = (
    "    rd = [hic.reading('A stay A / B stay B', '95.0% of 8,847 / 97.2% of 16,244', section='switching', key='stay'),\n"
    "          hic.reading('switches, E1', '446 / 454', 'within one map', section='switching', key='e1',\n"
    "                      conclusion='A to B and B to A alike'),\n"
    "          hic.reading('switches, gene axis', '454 / 1549', section='switching', key='genes',\n"
    "                      conclusion='more B to A'),\n"
    "          hic.reading('strength, own classes', '-0.0125', 'p 0.91', section='segregation', key='own',\n"
    "                      conclusion='no change'),\n"
    "          hic.reading('strength, pooled classes', '+0.129', section='segregation', key='pooled',\n"
    "                      conclusion='no change')]\n"
    "    fk = [hic.fork('A/B axis', ['e1', 'genes'], 'the axis parameter: E1, or the vector that follows genes',\n"
    "                   key='axis'),\n"
    "          hic.fork('class set', ['own', 'pooled'], 'whose classes the strength is read on', key='set')]\n"
    "    g = [hic.gate('validity', 'axis', 'E1 r -0.004 between the maps on chrXmat; see the A/B axis fork',\n"
    "                  'the default axis fails there; more', 'read the A/B axis fork')]\n"
    "    return hic.QueryResult('q', folder, {'e1': e1}, gates=g, readings=rd, forks=fk, design='6 vs 6 units',\n"
    "                           subject='ko vs wt')\n")


def _query(tmp_path, monkeypatch, body, problems=(AXIS,), name='q'):
    ds = _registry(tmp_path)
    record = _record('e1', ['off_axis'], problems=list(problems))
    _fake(tmp_path, monkeypatch, {'e1': record}, lambda m, l: {'off_axis': 2 if l.startswith('ko') else 0})
    code = tmp_path / f'{name}.py'
    code.write_text('def run(hic, ds, params, folder):\n'
                    "    e1 = hic.measure('e1', ds)\n" + body)
    get = api.catalog.get
    monkeypatch.setattr(api.catalog, 'get', lambda n: ('query', {'name': n, 'code': f'{n}.py', 'parameters': {}})
                        if n == name else get(n))
    monkeypatch.setattr(api.catalog, 'query_code', lambda r: code)
    return api.query(name, ds)


def _two(conclusions, values=('+0.2', '-0.1'), status='open', **fork):
    """A query body: two readings of one thing with the conclusions given ('' for none), and a fork naming them."""
    a, b = conclusions
    return (f"    rd = [hic.reading('weighted', '{values[0]}', section='change', key='a', conclusion={a!r}),\n"
            f"          hic.reading('unweighted', '{values[1]}', section='change', key='b', conclusion={b!r})]\n"
            f"    fk = [hic.fork('weighting', ['a', 'b'], 'whether strong objects weigh more', status={status!r}, "
            f"**{fork!r})]\n"
            "    return hic.QueryResult('q', folder, {'e1': e1}, readings=rd, forks=fk)\n")


# ----------------------------------------------------------------------------------------- the page's form

def test_the_page_has_both_counts_gates_only_and_forks_under_their_section(tmp_path, monkeypatch):
    out = _query(tmp_path, monkeypatch, RECORDS)
    lines = out.text.splitlines()
    assert lines[0] == '# query q: 2 problems, 1 open fork (F1 in Result)'
    assert lines[1].startswith('ko vs wt. 1 step ok. Folder: ')
    # the query's own gate and its step's gate, merged; nothing else is a problem
    assert [(p['kind'], p['object']) for p in out.gates] == [('validity', 'axis'), ('validity', 'regions')]
    assert out.problems is out.gates and out.status == '2 problems, 1 open fork'
    probs = out.text.split('## Problems\n', 1)[1].split('\n\n', 1)[0].splitlines()
    assert probs[:2] == ['1. Validity (axis). E1 r -0.004 between the maps on chrXmat; see the A/B axis fork. The '
                         'default axis fails there; more.', '   -> read the A/B axis fork']
    assert not any(p.startswith('   From') for p in probs)      # the steps are in REPORT.md and steps.tsv
    result = out.text.split('## Result\n', 1)[1]
    assert result.startswith('Design: 6 vs 6 units\n\n### switching\n| reading | value | basis or range |')
    sw = result.split('### switching', 1)[1].split('### segregation', 1)[0]
    assert '| switches, E1 | 446 / 454 | within one map; F1 below |' in sw     # the basis, then the pointer
    assert ('F1 open: A/B axis: "switches, E1" A to B and B to A alike, "switches, gene axis" more B to A\n'
            '  choose by: the axis parameter: E1, or the vector that follows genes') in sw
    # the class set: both readings conclude the same, so no fork is written; the rows stand side by side
    seg = result.split('### segregation', 1)[1].split('## More', 1)[0]
    assert '| strength, own classes | -0.0125 | p 0.91 |' in seg and 'class set' not in out.text
    assert out.text.count(page.FORK_ACTION) == 1
    assert [f['id'] for f in out.forks] == ['F1']


def test_more_is_one_line_and_names_files_that_exist(tmp_path, monkeypatch):
    out = _query(tmp_path, monkeypatch, RECORDS)
    more = out.text.split('## More\n', 1)[1].splitlines()[0]
    assert more.startswith('REPORT.md (') and 'steps.tsv (1 step, each with its result file)' in more
    assert '## Files' not in out.text
    steps = (out.folder / 'steps.tsv').read_text().splitlines()
    assert steps[0] == 'step\tmeasure\tstatus\tproblems\tresult' and steps[1].startswith('e1\te1\t')
    assert steps[1].split('\t')[-1].endswith('RESULT.md')


def test_the_report_holds_every_record_in_full(tmp_path, monkeypatch):
    out = _query(tmp_path, monkeypatch, RECORDS)
    report = (out.folder / 'REPORT.md').read_text()
    assert 'The default axis fails there; more.' in report             # every sentence of what a gate means
    assert 'From step e1 (e1).' in report                              # where a step gate comes from
    assert '| step | measure | status | result file |' in report
    assert report.count('F1 open: A/B axis') == 1


def test_a_settled_fork_is_one_line_counted_in_the_heading_and_pointed_to_by_its_rows(tmp_path, monkeypatch):
    out = _query(tmp_path, monkeypatch, _two(('', ''), status='settled', chosen='weighted',
                                             why='one strong object holds 80% of the counts'), problems=())
    assert out.text.splitlines()[0] == '# query q: 0 problems, 1 settled'
    assert '| weighted | +0.2 | settled below |' in out.text and '| unweighted | -0.1 | settled below |' in out.text
    assert ('settled: weighting: weighted. one strong object holds 80% of the counts. (Readings: "weighted", '
            '"unweighted".)') in out.text
    assert page.FORK_ACTION not in out.text and [f['id'] for f in out.forks] == ['settled']


# --------------------------------------------------------------- the core opens no fork: only declared conclusions

@pytest.mark.parametrize('values', [('+0.2', '-0.1'), ('+0.2', '+0.3'), ('5 of 6 rows up', '1 of 6 rows up')])
def test_two_readings_with_no_declared_conclusion_open_no_fork_whatever_their_numbers(tmp_path, monkeypatch, values):
    out = _query(tmp_path, monkeypatch, _two(('', ''), values), problems=())
    assert out.status == 'ok' and out.forks == [] and 'open:' not in out.text
    assert f'| weighted | {values[0]} |' in out.text and f'| unweighted | {values[1]} |' in out.text


@pytest.mark.parametrize('said', [('up', ''), ('up', 'up')])
def test_a_fork_with_one_conclusion_missing_or_the_same_conclusions_is_not_on_the_page(tmp_path, monkeypatch, said):
    out = _query(tmp_path, monkeypatch, _two(said), problems=())
    assert out.status == 'ok' and out.forks == [] and page.FORK_ACTION not in out.text


def test_conclusions_that_differ_open_one_fork(tmp_path, monkeypatch):
    out = _query(tmp_path, monkeypatch, _two(('up', 'down')), problems=())
    assert out.status == '0 problems, 1 open fork' and [f['id'] for f in out.forks] == ['F1']
    assert 'F1 open: weighting: "weighted" up, "unweighted" down' in out.text
    assert '  choose by: whether strong objects weigh more' in out.text


def test_a_real_fork_with_no_sign_opens_from_its_declared_conclusions(tmp_path, monkeypatch):
    # presence, not a sign: loops called at the site under one caller and none under the other (Astra)
    out = _query(tmp_path, monkeypatch, _two(('a loop at the site', 'no loop at the site'), ('3 calls', '0 calls')),
                 problems=())
    assert out.status == '0 problems, 1 open fork'
    assert 'F1 open: weighting: "weighted" a loop at the site, "unweighted" no loop at the site' in out.text


def test_two_rows_of_opposite_sign_with_nothing_to_judge_a_direction_are_an_inline_fact_only(tmp_path, monkeypatch):
    # a measure: a beside reading declared with differs_by, both signed, one row of the other sign (Astra)
    ds = _registry(tmp_path, n=1)
    record = _record('m', ['md', 'alt'], readings={'change': True, 'main': {'column': 'md', 'answers': 'median'},
                                                   'beside': [{'column': 'alt', 'answers': 'weighted',
                                                               'differs_by': 'weighting'}]})
    _fake(tmp_path, monkeypatch, {'m': record}, lambda m, l: {'md': 0.01, 'alt': -0.01 if l == 'ko1' else 0.02})
    r = hicrun.measure('m', ds)
    # one map a condition: the design gate only (study_design.one_unit_problems), no fork
    assert [p['object'] for p in r.problems] == ['one unit a condition'] and 'open' not in r.text.split('## Result')[1]
    (row,) = [x for x in r.text.splitlines() if x.startswith('| alt (differs by weighting) |')]
    assert row.endswith('| opposite sign to md in 1 of 2 rows: condition=ko (sign_differs.tsv) |')
    # the run log has no fork either
    assert runlog.entries()[-1]['status'] == '1 problem'


def test_every_beside_row_of_the_same_sign_says_nothing_more(tmp_path, monkeypatch):
    ds = _registry(tmp_path, n=1)
    record = _record('m', ['md', 'alt'], readings={'change': True, 'main': {'column': 'md', 'answers': 'median'},
                                                   'beside': [{'column': 'alt', 'answers': 'weighted',
                                                               'differs_by': 'weighting'}]})
    _fake(tmp_path, monkeypatch, {'m': record}, lambda m, l: {'md': 0.01, 'alt': 0.02})
    r = hicrun.measure('m', ds)
    assert 'opposite' not in r.text and 'sign_differs.tsv' not in r.text


# ------------------------------------------------------------------------------------------------- records

def test_records_are_checked():
    with pytest.raises(ValueError, match='no hard kind'):
        page.gate('depends on choice', 'x', 'y')
    with pytest.raises(ValueError, match="one of \\('open', 'settled'\\)"):
        page.fork('x', ['a', 'b'], status='agree')
    with pytest.raises(ValueError, match='two or more readings'):
        page.fork('x', ['a'])
    with pytest.raises(ValueError, match=r'\(chosen=\) and why'):
        page.fork('x', ['a'], status='settled', chosen='a')
    with pytest.raises(ValueError, match='share the key'):
        page.check_keys([page.reading('a', '1', section='s')], [page.fork('a', ['s:a', 's:a'], key='s:a')])
    with pytest.raises(ValueError, match='does not give'):
        page.check_keys([page.reading('a', '1', section='s')], [page.fork('a', ['s:a', 's:b'])])
    with pytest.raises(ValueError, match='is not one of'):
        rs.problem('depends on choice', 'x', 'y')                    # the kind is gone with the engine's forks


def test_the_run_log_counts_and_names_open_forks_and_problems_md_gathers_them(tmp_path, monkeypatch):
    monkeypatch.setenv('HICRUN_WORK', str(tmp_path / 'work'))
    from hicrun import config
    config.config.cache_clear()
    try:
        out = _query(tmp_path, monkeypatch, RECORDS, problems=())
        line = (tmp_path / 'work' / 'RUNLOG.md').read_text().splitlines()[-1]
        assert ': 1 problem, 1 open fork (validity: axis; open forks: F1 A/B axis) — ' in line
        e = runlog.entries(tmp_path / 'work')[-1]
        assert e['status'] == '1 problem, 1 open fork' and 'open forks: F1 A/B axis' in e['problems']
        problems = (tmp_path / 'work' / 'PROBLEMS.md').read_text()
        assert '## Open forks of this run (1)' in problems
        assert '- A/B axis (q; call 1)' in problems
        assert '   call 1 F1: switches, E1 A to B and B to A alike; switches, gene axis more B to A' in problems
        assert out.entry == 1
    finally:
        config.config.cache_clear()


def test_measure_compare_and_query_pages_share_their_sections_and_order(tmp_path, monkeypatch):
    out = _query(tmp_path, monkeypatch, RECORDS)
    m = out.results['e1']
    _fake_compare_job(tmp_path, monkeypatch)
    c = hicrun.compare(m, _registry(tmp_path), value='off_axis', reference='wt')
    for text in (m.text, c.text, out.text):
        heads = [x for x in text.splitlines() if x.startswith('## ')]
        order = ['## Problems', '## Choices', '## Result', '## More']
        assert heads == [h for h in order if h in heads] and '## Result' in heads and '## More' in heads


def test_id_columns_keep_fact_columns_out_of_the_row_names():
    record = {'summary': {'table': 'by_sample', 'columns': ['r', 'regions_named']},
              'outputs': {'by_sample': {'file': 'by_sample.tsv', 'id_columns': ['sample']}}}
    rows = [{'sample': 'a', 'condition': 'ko', 'r': '0.9', 'regions_named': 'chr1_p E2; chr3_q E3'}]
    got = rs.reading_rows(record, {'column': 'r'}, rows, [])
    assert [x[:2] for x in got] == [((('condition', 'ko'), ('sample', 'a')), '0.9')]
    record['outputs']['by_sample'].pop('id_columns')
    assert rs.reading_rows(record, {'column': 'r'}, rows, [])[0][0] == (
        ('condition', 'ko'), ('regions_named', 'chr1_p E2; chr3_q E3'), ('sample', 'a'))
    with pytest.raises(rs.AssetError, match='id_columns'):
        rs.check_record({'_path': 'x.yaml', 'outputs': {'t': {'file': 't.tsv', 'id_columns': 'sample'}}})


def test_a_value_is_printed_with_what_it_is_read_against_in_its_own_sentence():
    # a floor where nothing changed beside its number on the same row, not in the third column
    record = {'summary': {'table': 's', 'columns': ['f', 'f_same', 'set_condition', 'f_same_why_empty']},
              'outputs': {'s': {'file': 's.tsv', 'id_columns': ['sample', 'condition']}},
              'readings': {'main': {'column': 'f', 'answers': 'a share',
                                    'against': {'column': 'f_same', 'label': '{set_condition} among themselves'}}}}
    rs.check_record(record)
    rows = [{'sample': 'k1', 'condition': 'ko', 'f': '0.52', 'f_same': '0.47', 'set_condition': 'wt'},
            {'sample': 'k2', 'condition': 'ko', 'f': '0.51', 'f_same': '', 'set_condition': 'wt',
             'f_same_why_empty': 'one wt call set'}]
    value, third = rs.reading_value(rs.readings(record, rows, [])[0])
    assert 'k1 0.52 vs wt among themselves 0.47' in value and 'k2 0.51 vs wt among themselves: one wt call set' in value
    assert not third
    one, _ = rs.reading_value(rs.readings(record, rows[:1], [])[0])
    assert one == '0.52 vs wt among themselves 0.47'
    with pytest.raises(rs.AssetError, match='against'):
        rs.check_record({**record, 'readings': {'main': {'column': 'f', 'against': 'f_same'}}})


def test_a_step_gate_the_query_design_replaces_is_not_carried_to_its_page(tmp_path, monkeypatch):
    """A query that runs a step on a part of its design (TADCompare on one map pair: 'one unit a condition') declares
    the step gates its own design replaces; the runtime leaves those off the page, and a gate naming other items stays."""
    body = RECORDS.replace("subject='ko vs wt')", "subject='ko vs wt', replaces=REPLACES)")
    out = _query(tmp_path, monkeypatch, "    REPLACES = [{'kind': 'validity', 'object': 'regions'}]\n" + body)
    assert [(p['kind'], p['object']) for p in out.gates] == [('validity', 'axis')]
    assert 'regions' not in (out.folder / 'REPORT.md').read_text().split('## Problems', 1)[-1].split('##', 1)[0]
    (tmp_path / 'b').mkdir()
    out = _query(tmp_path / 'b', monkeypatch, "    REPLACES = [{'kind': 'validity', 'object': 'regions', 'items': ['x']}]\n"
                 + body, name='q2')
    assert [(p['kind'], p['object']) for p in out.gates] == [('validity', 'axis'), ('validity', 'regions')]
    assert api._replaced({'kind': 'design', 'object': 'one unit a condition', 'items': ['TNF', 'Unstim']},
                         [{'kind': 'design', 'object': 'one unit a condition', 'items': ['Unstim', 'TNF']}])
    assert not api._replaced({'kind': 'design', 'object': 'one unit a condition', 'items': ['other']},
                             [{'kind': 'design', 'object': 'one unit a condition', 'items': ['Unstim', 'TNF']}])
