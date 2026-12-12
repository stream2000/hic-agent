"""The call contract where the agent writes the call: an argument error names the values the call takes and one valid
call built from what was given; a definition page gives, under its inputs, the Python forms each takes; `hic describe
--api` prints the signatures generated from the code. Text printed once an output: a multi-page describe does not print
a parameter text a page above printed; PROBLEMS.md gives a meaning shared by every call once."""
import importlib

import pytest

from hicrun import api, comparison, cli, result

describe = importlib.import_module('hicrun.describe')     # the module (hicrun.describe is also the function)


def test_effect_kind_is_checked_at_the_call_with_its_values_and_an_example(tmp_path):
    with pytest.raises(api.MeasureError) as e:
        comparison.evaluate(api.run_job, str(tmp_path / 'v.tsv'), 'ds', value='center_oe', reference='WT', effect_kind='ratio')
    text = str(e.value)
    assert 'log2_ratio' in text and 'difference' in text
    assert f"hic.compare({str(tmp_path / 'v.tsv')!r}, ds, value='center_oe', reference='WT', effect_kind=" in text


def test_input_forms_follow_the_binder():
    per_sample = {'per': 'sample', 'inputs': {'map': 'the map', 'track': 'an E1 track',
                                              'sets': 'named files {name: BED}', 'mask': 'optional, by content: a mask'},
                  'input_tables': {'track': 'halves'}, 'made_by': {'track': {'measure': 'compartment_eigenvector'}}}
    track = api.input_form(per_sample, 'track')
    assert '{sample: path}' in track and 'halves' in track and 'compartment_eigenvector' in track
    assert '{name: table}' in api.input_form(per_sample, 'sets')
    group = {'per': 'group', 'inputs': {'x': 'a table', 'y': 'a table, or {name: table}', 'z': 'a list of peak files'}}
    assert '{name: table}' not in api.input_form(group, 'x') and '{name: table}' in api.input_form(group, 'y')
    assert 'a list of paths' in api.input_form(group, 'z')


def test_the_contract_page_is_generated_from_the_code(capsys):
    text = describe.api_text()
    assert '.jobs field is a dict' in text and '.results dict maps step names' in text
    assert "hic.compare(values, ds, value=None" in text and "effect_kind: one of ['difference', 'log2_ratio']" in text
    assert 'hic.measure(name, ds=None, samples=None' in text and '_draw=' not in text
    assert '.samples(names=None, **where)' in text and '.stratum_field(samples)' in text       # Dataset methods
    assert '.table(table=None, label=None)' in text and 'fields: .name, .path, .record' in text
    assert cli.main(['describe', '--api']) == 0 and 'Call contract of' in capsys.readouterr().out


def test_a_parameter_text_printed_on_a_page_above_is_named_not_printed_again(monkeypatch):
    shared = {'default': 1, 'source': 'a long source text that two measures share word for word, long enough to name'}
    records = {n: {'name': n, 'title': n, 'says': n, 'recipe': f'{n}.py', 'per': 'sample', 'inputs': {'map': 'a map'},
                   'parameters': {'window': dict(shared), 'own': {'default': 2, 'source': f'only {n}'}}}
               for n in ('a', 'b')}
    monkeypatch.setattr(describe.catalog, 'get', lambda n: ('measure', {**records[n], '_path': f'{n}.yaml'}))
    monkeypatch.setattr(describe.catalog, 'recipe_path', lambda r: r['recipe'])
    monkeypatch.setattr(describe.catalog, 'measures', lambda: {})
    both = describe.describe('a', 'b', detail=True)
    a, b = both.split('[measure b]')
    assert shared['source'] in ' '.join(a.split()) and shared['source'] not in ' '.join(b.split())
    assert 'only b' in b and 'window = 1' in b
    alone = describe.describe('b', detail=True)          # one page: every text printed
    assert shared['source'] in ' '.join(alone.split()) and 'as on' not in alone


def test_problems_page_gives_a_meaning_every_call_shares_once():
    def p(text):
        return {'kind': 'design', 'object': 'units', 'measure': 'compare', 'text': text,
                'means': 'if they are technical repeats, the p is too small', 'action': "units='pooled' averages them"}
    calls = [{'call': 4, 'result': '/w/c4/RESULT.md', 'problems': [p('No unit for EG1 (2 libraries).')]},
             {'call': 5, 'result': '/w/c5/RESULT.md', 'problems': [p('No unit for MG1 (2 libraries).')]}]
    text = result.problems_page(calls)
    assert text.count('f they are technical repeats') == 1
    assert all(x in text for x in ('No unit for EG1', 'No unit for MG1', '/w/c4/RESULT.md', '/w/c5/RESULT.md'))


def test_query_exposes_each_result_with_its_folder_and_keeps_errors(tmp_path):
    step = api.MeasureResult('x', {}, {}, {}, {}, tmp_path / 'x')
    compare = api.CompareResult(tmp_path / 'c', [], {})
    out = api.QueryResult('q', tmp_path, {'x': step, 'comparisons': {'effect': compare, 'other': 'no pairs'}})
    assert {k: s.folder for k, s in out.results.items()} == {'x': step.folder, 'comparisons.effect': compare.folder}
    assert out.step_errors == {'comparisons.other': 'no pairs'}
