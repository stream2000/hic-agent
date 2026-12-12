"""A query's records (hicrun.page: gates, readings, forks) and what the runtime makes of them: its gates merged with
its steps' (less those its own design replaces), the records checked, and no fork of the core's own: an open fork only
when the readings an asset declared as ways to read one thing have conclusions and they differ, whatever the numbers.
steps.tsv and REPORT.md hold every step and record; the run log counts the open forks and PROBLEMS.md gathers them.
Synthetic rows and faked jobs only."""
import pytest

from hicrun import api, queries, page, result as rs, runlog

from test_result_file import _fake, _record, _registry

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

def test_a_query_gives_its_gates_merged_with_its_steps_and_one_fork_for_conclusions_that_differ(tmp_path, monkeypatch):
    out = _query(tmp_path, monkeypatch, RECORDS)
    # the query's own gate and its step's gate; nothing else is a problem
    assert [(p['kind'], p['object']) for p in out.gates] == [('validity', 'axis'), ('validity', 'regions')]
    assert out.problems is out.gates and out.status == '2 problems, 1 open fork'
    # the A/B axis: two conclusions that differ, one open fork; the class set: the same conclusion, no fork
    assert [f['id'] for f in out.forks] == ['F1'] and 'class set' not in out.text
    assert out.text.count(page.FORK_ACTION) == 1
    # steps.tsv names each step and its result file; REPORT.md holds every record in full
    steps = [line.split('\t') for line in (out.folder / 'steps.tsv').read_text().splitlines()]
    assert steps[0] == ['step', 'measure', 'status', 'problems', 'result'] and steps[1][:2] == ['e1', 'e1']
    assert steps[1][-1].endswith('RESULT.md')
    report = (out.folder / 'REPORT.md').read_text()
    assert 'The default axis fails there; more.' in report and 'step e1' in report


def test_queries_can_reuse_declarations_without_changing_earlier_pages(tmp_path):
    a = page.reading('A', '1', key='a', section='first', conclusion='up')
    b = page.reading('B', '-1', key='b', section='first', conclusion='down')
    c = page.reading('C', '-2', key='c', section='last', conclusion='down')
    fork = page.fork('A or C', ['a', 'c'])
    (tmp_path / 'one').mkdir()
    first = api.QueryResult('one', tmp_path / 'one', readings=[a, c], forks=[fork])
    api._page_findings(first, [])
    second = api.QueryResult('two', tmp_path, readings=[a, b, c], forks=[fork, page.fork('A or B', ['a', 'b'])])
    api._page_findings(second, [])
    assert first.forks[0]['id'] == 'F1' and first.readings[0]['pointer'] == 'F1 below'
    assert second.forks[0]['id'] == 'F2' and second.readings[0]['pointer'] == 'F1 below, F2 below'
    assert 'F2 below' in second.text and 'F2 below' in second.report() and 'F2 below' not in first.report()
    assert 'id' not in fork and 'pointer' not in a


def test_a_settled_fork_is_counted_and_asks_for_nothing(tmp_path, monkeypatch):
    out = _query(tmp_path, monkeypatch, _two(('', ''), status='settled', chosen='weighted',
                                             why='one strong object holds 80% of the counts'), problems=())
    assert out.status == '0 problems, 1 settled' and [f['id'] for f in out.forks] == ['settled']
    assert page.FORK_ACTION not in out.text and 'one strong object holds 80% of the counts' in out.text


# --------------------------------------------------------------- the core opens no fork: only declared conclusions

@pytest.mark.parametrize('said, values, forks', [
    (('', ''), ('+0.2', '-0.1'), []),                       # no declared conclusion, whatever the numbers
    (('', ''), ('5 of 6 rows up', '1 of 6 rows up'), []),
    (('up', ''), ('+0.2', '-0.1'), []),                     # one conclusion missing
    (('up', 'up'), ('+0.2', '-0.1'), []),                   # the same conclusion
    (('up', 'down'), ('+0.2', '-0.1'), ['F1']),             # conclusions that differ
    (('a loop at the site', 'no loop at the site'), ('3 calls', '0 calls'), ['F1'])])   # presence, not a sign
def test_a_fork_opens_only_when_the_declared_conclusions_differ(tmp_path, monkeypatch, said, values, forks):
    out = _query(tmp_path, monkeypatch, _two(said, values), problems=())
    assert [f['id'] for f in out.forks] == forks
    assert (page.FORK_ACTION in out.text) == bool(forks)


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
    out = _query(tmp_path, monkeypatch, RECORDS, problems=())
    e = runlog.entries()[-1]
    assert e['status'] == '1 problem, 1 open fork' and 'open forks: F1 A/B axis' in e['problems'] and out.entry == 1
    problems = runlog.problems_path().read_text()
    assert 'A/B axis' in problems and 'more B to A' in problems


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


def test_a_value_is_read_against_its_declared_column_and_an_empty_one_gives_its_reason():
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
    assert '0.47' in value and 'one wt call set' in value and not third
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
    assert queries._replaced({'kind': 'design', 'object': 'one unit a condition', 'items': ['TNF', 'Unstim']},
                         [{'kind': 'design', 'object': 'one unit a condition', 'items': ['Unstim', 'TNF']}])
    assert not queries._replaced({'kind': 'design', 'object': 'one unit a condition', 'items': ['other']},
                             [{'kind': 'design', 'object': 'one unit a condition', 'items': ['Unstim', 'TNF']}])
