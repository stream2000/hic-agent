"""A query given as records (hicrun.page: gates, readings, forks) gets the decision page: a status line with both
counts, Problems with gates only (two lines each, self-contained), Choices in one line, Result tables with each open
fork under its section and numbered F1..Fk, an agree section, and one line of More naming a steps.tsv that exists.
REPORT.md holds every record in full and the step problems each fork reads. The run log line counts and names the
open forks, and PROBLEMS.md gathers them over the run's calls. Synthetic rows and faked jobs only."""
import pytest

from hicrun import api, page, result as rs, runlog

from test_result_file import _fake, _record, _registry

AXIS = {'kind': 'depends on choice', 'when': 'off_axis > 0', 'object': 'regions', 'count': 'off_axis',
        'means': 'another vector follows genes better there; read both', 'action': 'axis=genes'}
UNPHASED = {'kind': 'validity', 'when': 'unphased > 0', 'object': 'regions', 'count': 'unphased',
            'means': 'the sign there is arbitrary; leave it out', 'action': 'give an orientation track'}

RECORDS = (
    "    rd = [hic.reading('A stay A / B stay B', '95.0% of 8,847 / 97.2% of 16,244', section='switching'),\n"
    "          hic.reading('criterion', 'TNF 9.7% vs Unstim 8.9%', against='diff +0.003, p 0.34', section='switching'),\n"
    "          hic.reading('strength, own classes', '-0.0125', against='p 0.91', section='segregation')]\n"
    "    fk = [hic.fork('A/B axis', 'switch direction', [('E1', '446 / 454'), ('gene axis', '454 / 1549')],\n"
    "                   facts=['r of the two maps there 0.23-0.36 on the gene axis, 0.92 on E1'], section='switching',\n"
    "                   key='axis', reads=[('depends on choice', 'regions', 'e1')]),\n"
    "          hic.fork('class set', 'sign of strength', [('own', '-0.0125'), ('pooled', '+0.129')], status='agree',\n"
    "                   section='segregation', key='set')]\n"
    "    g = [hic.gate('validity', 'axis', 'E1 r -0.004 between the maps on chrXmat; see {F:axis}', 'the default axis "
    "fails there; more', 'read {F:axis}')]\n"
    "    return hic.QueryResult('q', folder, {'e1': e1}, gates=g, readings=rd, forks=fk, design='6 vs 6 units',\n"
    "                           subject='ko vs wt')\n")


def _query(tmp_path, monkeypatch, body, problems=(AXIS,), name='q'):
    ds = _registry(tmp_path)
    record = _record('e1', ['off_axis', 'unphased'], problems=list(problems))
    _fake(tmp_path, monkeypatch, {'e1': record}, lambda m, l: {'off_axis': 2 if l.startswith('ko') else 0,
                                                              'unphased': 1 if l == 'wt0' else 0})
    code = tmp_path / f'{name}.py'
    code.write_text('def run(hic, ds, params, folder):\n'
                    "    e1 = hic.measure('e1', ds)\n" + body)
    get = api.catalog.get
    monkeypatch.setattr(api.catalog, 'get', lambda n: ('query', {'name': n, 'code': f'{n}.py', 'parameters': {}})
                        if n == name else get(n))
    monkeypatch.setattr(api.catalog, 'query_code', lambda r: code)
    return api.query(name, ds)


def test_the_page_has_both_counts_gates_only_and_forks_under_their_section(tmp_path, monkeypatch):
    out = _query(tmp_path, monkeypatch, RECORDS, problems=(AXIS, UNPHASED))
    lines = out.text.splitlines()
    assert lines[0] == '# query q: 2 problems, 1 open fork (F1 in Result)'
    assert lines[1].startswith('ko vs wt. 1 step ok. Folder: ')
    # the step's validity is a gate; its 'depends on choice' is read by the axis fork, so it leaves Problems
    assert [(p['kind'], p['object']) for p in out.gates] == [('validity', 'axis'), ('validity', 'regions')]
    assert out.problems is out.gates and out.status == '2 problems, 1 open fork'
    probs = out.text.split('## Problems\n', 1)[1].split('\n\n', 1)[0].splitlines()
    assert probs[0] == ('1. Validity (axis). E1 r -0.004 between the maps on chrXmat; see F1. The default axis fails '
                        'there.')
    assert probs[1] == '   -> read F1'
    assert not any(p.startswith('   From') for p in probs)      # the steps are in REPORT.md and steps.tsv
    result = out.text.split('## Result\n', 1)[1]
    assert result.startswith('Design: 6 vs 6 units\n\n### switching\n| reading | value | against the samples')
    sw = result.split('### switching', 1)[1].split('### segregation', 1)[0]
    assert '| criterion | TNF 9.7% vs Unstim 8.9% | diff +0.003, p 0.34 |' in sw
    assert 'F1 open: A/B axis -> switch direction\n  |- E1:        446 / 454\n  `- gene axis: 454 / 1549' in sw
    assert '  facts: r of the two maps there 0.23-0.36 on the gene axis, 0.92 on E1' in sw
    seg = result.split('### segregation', 1)[1]
    assert '| reading | value | against the samples\' own variation |' in seg
    assert '### agree' in seg and '- class set (sign of strength): own -0.0125; pooled +0.129' in seg
    assert out.text.count(page.FORK_ACTION) == 1
    assert [f['id'] for f in out.forks] == ['F1', 'agree']


def test_more_is_one_line_and_names_files_that_exist(tmp_path, monkeypatch):
    out = _query(tmp_path, monkeypatch, RECORDS)
    more = out.text.split('## More\n', 1)[1].splitlines()[0]
    assert more.startswith('REPORT.md (') and 'steps.tsv (1 step, each with its result file)' in more
    assert '## Files' not in out.text
    steps = (out.folder / 'steps.tsv').read_text().splitlines()
    assert steps[0] == 'step\tmeasure\tstatus\tproblems\tresult' and steps[1].startswith('e1\te1\t')
    assert steps[1].split('\t')[-1].endswith('RESULT.md')


def test_the_report_holds_every_record_in_full_and_the_step_problems_a_fork_reads(tmp_path, monkeypatch):
    out = _query(tmp_path, monkeypatch, RECORDS, problems=(AXIS, UNPHASED))
    report = (out.folder / 'REPORT.md').read_text()
    assert 'The default axis fails there; more.' in report             # every sentence of what a gate means
    assert 'From step e1 (e1).' in report                              # where a step gate comes from
    assert ('reads the step problem depends on choice, regions, 2 of 4 samples (e1; step e1 (e1))') in report
    assert '| step | measure | status | result file |' in report
    assert report.count('F1 open: A/B axis') == 1


def test_an_unread_choice_of_a_step_is_an_open_fork_not_a_problem(tmp_path, monkeypatch):
    out = _query(tmp_path, monkeypatch,
                 "    rd = [hic.reading('strength', '-0.01', section='segregation')]\n"
                 "    return hic.QueryResult('q', folder, {'e1': e1}, readings=rd)\n")
    assert out.gates == [] and out.status == '0 problems, 1 open fork'
    assert '## Problems' not in out.text
    assert '### forks the steps found\n\nF1 open: regions (e1, 2 of 4 samples) -> another vector follows genes' \
        in out.text
    assert '  choose by: axis=genes' in out.text


def test_a_gate_that_makes_a_step_choice_moot_reads_it_and_no_fork_opens(tmp_path, monkeypatch):
    out = _query(tmp_path, monkeypatch,
                 "    g = [hic.gate('validity', 'lost', 'the pattern is lost', 'no switch is read', 'read fixed classes',\n"
                 "                  reads=[('depends on choice', 'regions', 'e1')])]\n"
                 "    return hic.QueryResult('q', folder, {'e1': e1}, gates=g, readings=[])\n")
    assert out.status == '1 problem, 0 open forks' and out.forks == []
    report = (out.folder / 'REPORT.md').read_text()
    assert 'Makes moot the step problem depends on choice, regions, 2 of 4 samples (e1; step e1 (e1))' in report
    with pytest.raises(ValueError, match='depends on choice'):
        page.gate('validity', 'x', 'y', reads=[('validity', 'regions', 'e1')])


def test_an_agree_fork_is_one_line_and_never_counted(tmp_path, monkeypatch):
    out = _query(tmp_path, monkeypatch,
                 "    fk = [hic.fork('own vs held-out corners', '', [('own', '-2.91'), ('held-out', '-2.01')],\n"
                 "                   status='agree', key='h', reads=[('depends on choice', 'regions', 'e1')])]\n"
                 "    return hic.QueryResult('q', folder, {'e1': e1}, readings=[], forks=fk)\n")
    assert out.text.splitlines()[0] == '# query q: ok' and out.status == 'ok'
    assert '- own vs held-out corners: own -2.91; held-out -2.01' in out.text
    assert page.FORK_ACTION not in out.text


def test_records_are_checked():
    with pytest.raises(ValueError, match='no hard kind'):
        page.gate('depends on choice', 'x', 'y')
    with pytest.raises(ValueError, match="one of \\('open', 'settled', 'agree'\\)"):
        page.fork('x', 'y', [('a', '1'), ('b', '2')], status='maybe')
    with pytest.raises(ValueError, match='reads holds'):
        page.fork('x', 'y', [], reads=[('validity', 'regions', 'e1')])
    with pytest.raises(ValueError, match='share the key'):
        page.check_keys([page.reading('a', '1', section='s')], [page.fork('a', '', [], section='s', key='s:a')])


def test_the_run_log_counts_and_names_open_forks_and_problems_md_gathers_them(tmp_path, monkeypatch):
    monkeypatch.setenv('HICRUN_WORK', str(tmp_path / 'work'))
    from hicrun import config
    config.config.cache_clear()
    try:
        out = _query(tmp_path, monkeypatch, RECORDS)
        line = (tmp_path / 'work' / 'RUNLOG.md').read_text().splitlines()[-1]
        assert ': 1 problem, 1 open fork (validity: axis; open forks: F1 A/B axis) — ' in line
        e = runlog.entries(tmp_path / 'work')[-1]
        assert e['status'] == '1 problem, 1 open fork' and 'open forks: F1 A/B axis' in e['problems']
        problems = (tmp_path / 'work' / 'PROBLEMS.md').read_text()
        assert '## Open forks of this run (1)' in problems
        assert '- A/B axis -> switch direction (q; call 1)' in problems
        assert '   call 1 F1: E1 446 / 454; gene axis 454 / 1549' in problems
        assert out.entry == 1
    finally:
        config.config.cache_clear()


def test_an_answer_block_query_keeps_its_answer_and_reads_a_step_fork_as_an_open_fork(tmp_path, monkeypatch):
    # an answer-block query is read as the measures and the record pages are: its steps' 'depends on choice' is an
    # open fork under the answer, not a problem; the run log counts both
    out = _query(tmp_path, monkeypatch,
                 "    return hic.QueryResult('q', folder, {'e1': e1}, answer='Part one.')\n")
    assert out.text.splitlines()[0] == '# query q: 0 problems, 1 open fork'
    assert '## Files' in out.text and 'Part one.' in out.text and '## Problems' not in out.text
    assert out.problems == [] and [f['id'] for f in out.forks] == ['F1'] and 'regions' in out.forks[0]['by']
    assert out.text.index('Part one.') < out.text.index('F1 open: regions') < out.text.index(page.FORK_ACTION)


def test_id_columns_keep_fact_columns_out_of_the_row_names():
    record = {'summary': {'table': 'by_sample', 'columns': ['r', 'regions_named']},
              'outputs': {'by_sample': {'file': 'by_sample.tsv', 'id_columns': ['sample']}}}
    rows = [{'sample': 'a', 'condition': 'ko', 'r': '0.9', 'regions_named': 'chr1_p E2; chr3_q E3'}]
    got = rs.reading_rows(record, {'column': 'r'}, rows, [])
    assert got == [((('condition', 'ko'), ('sample', 'a')), '0.9')]
    record['outputs']['by_sample'].pop('id_columns')
    assert rs.reading_rows(record, {'column': 'r'}, rows, [])[0][0] == (
        ('condition', 'ko'), ('regions_named', 'chr1_p E2; chr3_q E3'), ('sample', 'a'))
    with pytest.raises(rs.AssetError, match='id_columns'):
        rs.check_record({'_path': 'x.yaml', 'outputs': {'t': {'file': 't.tsv', 'id_columns': 'sample'}}})
