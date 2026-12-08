"""The call contract where the agent writes the call (interaction line 12-07, C): an argument error names the forms or
values the call takes and one valid call built from what was given; a definition page gives, under its inputs, the
Python forms each takes (read from the binder's own rules); `hic describe --api` prints the signatures, argument values
and result members generated from the code. And text printed once a output: a multi-page describe names a parameter
text a page above printed word for word; PROBLEMS.md gives a meaning shared by every call once, after their lines."""
import importlib

import pytest

from hicrun import api, cli, result

describe = importlib.import_module('hicrun.describe')     # the module (hicrun.describe is also the function)


def test_effect_kind_is_checked_at_the_call_with_its_values_and_an_example(tmp_path):
    with pytest.raises(api.MeasureError) as e:
        api._compare(str(tmp_path / 'v.tsv'), 'ds', value='center_oe', reference='WT', effect_kind='ratio')
    text = str(e.value)
    assert "effect_kind='ratio' is not one of ['difference', 'log2_ratio']" in text
    assert f"hic.compare({str(tmp_path / 'v.tsv')!r}, ds, value='center_oe', reference='WT', effect_kind='log2_ratio')" \
        in text


def test_input_forms_follow_the_binder():
    per_sample = {'per': 'sample', 'inputs': {'map': 'the map', 'track': 'an E1 track',
                                              'sets': 'named files {name: BED}', 'mask': 'optional, by content: a mask'},
                  'input_tables': {'track': 'halves'}, 'made_by': {'track': {'measure': 'compartment_eigenvector'}}}
    assert api.input_form(per_sample, 'map').startswith('no keyword: hicrun binds the maps of samples=')
    track = api.input_form(per_sample, 'track')
    assert track.startswith('a path (one file for every sample), {sample: path} (each sample\'s own file), or a result')
    assert 'read through its halves table' in track and 'left out, made by compartment_eigenvector' in track
    assert api.input_form(per_sample, 'sets').startswith('{name: table} (each entry a path')
    assert 'bound by its content' in api.input_form(per_sample, 'mask')
    group = {'per': 'group', 'inputs': {'x': 'a table', 'y': 'a table, or {name: table}', 'z': 'a list of peak files'}}
    assert '{name: table}' not in api.input_form(group, 'x') and '{name: table}' in api.input_form(group, 'y')
    assert 'a list of paths' in api.input_form(group, 'z')


def test_the_contract_page_is_generated_from_the_code(capsys):
    text = describe.api_text()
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
    assert 'source: as on a above (word for word)' in b and 'only b' in b and 'window = 1' in b
    assert 'units= and depth_draws=: as on a above' in b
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
    assert '   - call 4: No unit for EG1 (2 libraries). (full text: /w/c4/RESULT.md)' in text
    assert '   - call 5: No unit for MG1 (2 libraries). (full text: /w/c5/RESULT.md)' in text
    assert "   For each: If they are technical repeats, the p is too small. -> units='pooled' averages them" in text


def test_a_beside_row_names_the_units_it_reads_where_the_contrast_is_read_on_two(tmp_path):
    # Q11: 'ΔPDS5B vs WT' is tested within batch B2 (primary) and over all units (beside it); a beside reading's row
    # gave 'effect 0.35, p 0.2' with nothing saying which of the two its units are
    def row(contrast, scope, n, effect, p, primary=True, differs_by=''):
        return {'contrast': contrast, 'scope': scope, 'n_reference': n[0], 'n_condition': n[1], 'effect': effect,
                'p': p, 'p_floor': p, 'primary': str(primary), 'differs_by': differs_by, 'design': 'unpaired',
                'test': 'rank-sum', 'unit': 'library', 'values': ''}
    design = {'reference': 'WT', 'conditions': ['KO', 'B'], 'value': 'center_oe'}
    main = api.CompareResult(tmp_path, [row('KO vs WT', 'stratum B2', (3, 2), 0.17, 0.2),
                                        row('KO vs WT', 'all units (5 vs 2), batch not controlled', (5, 2), 0.07, 0.86,
                                            False, 'reference units (batch B2 only, or every batch)'),
                                        row('B vs WT', 'all strata (B1, B2)', (5, 2), -0.5, 0.17)], design)
    main.beside = {'apa': api.CompareResult(tmp_path, [row('KO vs WT', 'stratum B2', (3, 2), 0.35, 0.2),
                                                       row('B vs WT', 'all strata (B1, B2)', (5, 2), -0.4, 0.17)], design)}
    recs = {r['label']: r['value'] for r in api._compare_records(main, 'center_oe')[0] if r['section'] == 'beside'}
    assert recs['apa, KO vs WT'].startswith('stratum B2, n 3/2 units: effect 0.35')
    assert recs['apa, B vs WT'].startswith('effect -0.4')            # read on one set of units only: as before
