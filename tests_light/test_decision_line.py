"""Where an agent chooses a method (hic find, hic catalog <family>), each measure or query that declares forks gets
one line naming its forks from what it already declares: the parameters marked `decision:` (or `auto:`) with their
choices (one the question sets: what the decision is about, never "= None"), and what its beside readings differ by (a
query's from `readings_by_aspect`) with what the other reading answers, no column names; each fork once. No asset
field of its own; it ends by pointing to hic describe; cut at a fork when long; absent when no fork is declared. A comparison
with no test (n <= 2 units on a side) says where each condition unit's value lies against the reference units' range."""
import json

import pytest
import yaml

from hicrun import catalog, config, result as rs

MEASURE = {'name': 'eig', 'title': 'Eigenvector', 'says': 'compartment eigenvector', 'recipe': 'e.py',
           'family': 'comp', 'aspect': 'call', 'question': 'Where A and B are.',
           'parameters': {'axis': {'default': 'E1', 'choices': ['E1', 'genes', 'gc'], 'decision': 'which vector'},
                          'resolution': {'default': 5000, 'source': 's'},
                          'compare_to': {'default': None, 'decision': 'which background'}},
           'summary': {'table': 'summary', 'columns': ['A_fraction', 'gap']},
           'outputs': {'contrast': {'file': 'contrast.tsv'}},
           'readings': {'main': {'column': 'E1'},
                        'beside': [{'column': 'A_fraction'},
                                   {'column': 'gap', 'differs_by': 'axis (E1 or genes)'},
                                   {'column': 'change', 'table': 'contrast', 'where': {'reading': 'center'},
                                    'differs_by': 'background (none)'}]}}
PLAIN = {'name': 'plain', 'title': 'Plain', 'says': 'compartment plain', 'recipe': 'p.py', 'family': 'comp',
         'aspect': 'call', 'question': 'Plain.', 'parameters': {'resolution': {'default': 5000}}}
QUERY = {'name': 'cmp', 'title': 'Compartments compared', 'says': 'compartment comparison', 'code': 'q.py',
         'family': 'comp', 'aspect': ['call'], 'question': 'End to end.',
         'readings_by_aspect': {
             'concordance': {'main': {'step': 'c', 'column': 'A_retained'},
                             'beside': [{'step': 'c2', 'column': 'A_to_B', 'also': ['B_to_A'], 'differs_by': 'axis (E1 or genes)'}]},
             'strength': {'main': {'step': 'values', 'column': 's'},
                          'beside': [{'step': 'g', 'column': 'strength', 'differs_by': 'axis (E1 or genes)'},
                                     {'step': 'values', 'column': 'pooled', 'differs_by': 'class set'}]}}}
CACHES = (config.config, catalog.measures, catalog.queries, catalog.methods, catalog.families)


@pytest.fixture
def assets(tmp_path, monkeypatch):
    root = tmp_path / 'set'
    for kind, records in (('measures', [MEASURE, PLAIN]), ('queries', [QUERY])):
        (root / kind).mkdir(parents=True)
        for r in records:
            (root / kind / f'{r["name"]}.yaml').write_text(yaml.safe_dump(r))
    (root / 'families.yaml').write_text(yaml.safe_dump(
        {'comp': {'title': 'Compartments', 'aspects': {'call': 'Where are A and B?'}}}))
    monkeypatch.setenv('HICRUN_ASSETS', str(root))
    for f in CACHES:
        f.cache_clear()
    yield root
    for f in CACHES:
        f.cache_clear()


def test_the_line_names_the_forks_not_the_columns():
    line = catalog.decision_line(MEASURE)
    assert line == ('forks: axis = E1 (or genes, gc); compare_to (you set it): which background; background: none '
                    '— hic describe eig gives each reading')
    assert 'None' not in line and line.count('axis') == 1      # the reading forked by axis is the axis fork
    assert 'resolution' not in line and 'A_fraction' not in line and 'gap' not in line   # no differs_by: no fork
    assert catalog.decision_line(PLAIN) == ''
    assert catalog.decision_line(dict(PLAIN, readings={'main': {'column': 'x'}, 'beside': [{'column': 'y'}]})) == ''


def test_a_query_line_comes_from_its_readings_by_aspect_and_merges_phrases_of_one_head():
    assert catalog.decision_line(QUERY) == ('forks: axis: E1 or genes; class set '
                                            '— hic describe cmp gives each reading')
    bg = dict(PLAIN, readings={'main': {'column': 'c'}, 'beside': [
        {'column': 'c', 'differs_by': 'background (a set)', 'answers': 'the change against a named set; rows by set'},
        {'column': 'd', 'differs_by': 'background (shifts)', 'answers': 'the change beyond shifted sites'}]})
    assert catalog.decision_line(bg).startswith('forks: background: the change against a named set / +1 more —')


def test_a_reading_that_forks_a_decision_parameter_is_written_once_under_it():
    one = dict(PLAIN, parameters={'window': {'default': None, 'decision': 'Whether likeness is read along the '
                                                                          'chromosomes. More words.'},
                                  'classes': {'default': 'sign', 'choices': ['sign', 'consensus'], 'decision': 'x'}},
               readings={'main': {'column': 'r'}, 'beside': [
                   {'column': 'r_by_window', 'differs_by': 'whole chromosome or windows (window)', 'answers': 'r per window'},
                   {'column': 'md_consensus', 'differs_by': 'class rule', 'answers': 'the same on consensus classes'},
                   {'column': 'amp', 'differs_by': 'reading (amplitude over the window)', 'answers': 'the amplitude'}]})
    assert catalog.decision_line(one) == (
        'forks: window (you set it): Whether likeness is read along the chromosomes; classes = sign (or consensus); '
        'reading: the amplitude — hic describe plain gives each reading')


def test_a_long_line_is_cut_at_a_fork_and_still_points_to_describe():
    many = dict(MEASURE, readings={'main': {'column': 'E1'},
                                   'beside': [{'column': 'c', 'differs_by': f'choice number {i} ' * 3} for i in range(30)]})
    line = catalog.decision_line(many)
    assert '; ... — hic describe eig gives each reading' in line
    assert 'choice number 0' in line and 'choice number 29' not in line


def test_find_and_catalog_print_the_line_under_each_asset_that_declares_forks(assets):
    found = catalog.find_text('compartment eigenvector comparison plain')
    assert '    forks: axis = E1 (or genes, gc)' in found
    assert '    forks: axis: E1 or genes; class set' in found
    block = found.split('[measure] plain')[1].split('\n\n')[0]
    assert 'forks:' not in block
    full = catalog.catalog_text('comp')
    assert '     forks: axis = E1' in full and '  forks: axis: E1 or genes' in full


def _row(p, ref, cond):
    return {'contrast': 'ko vs wt', 'p': p, 'values': json.dumps({'reference': ref, 'condition': cond})}


def test_a_comparison_without_a_test_places_each_value_against_the_reference_range():
    assert rs.reference_range_text(_row('', [0.641, 0.788], [0.759, 0.9]), 'wt') == (
        'values: reference wt 0.641, 0.788 (range 0.641 to 0.788); ko 0.759 inside it, 0.9 above it')
    assert rs.reference_range_text(_row('', [1.0], [0.5, 1.0]), 'wt') == (
        'values: reference wt 1 (one unit: no range); ko 0.5 below it, 1 equal to it')
    assert rs.reference_range_text(_row('0.04', [1.0, 2.0], [3.0, 4.0]), 'wt') == ''
    assert rs.reference_range_text({'contrast': 'ko vs wt', 'p': ''}, 'wt') == ''
