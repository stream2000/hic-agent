"""C-WS-3 (sides): two-sided templates take their sides from the registry's grouping. The call's own sides or groups replace the
registry's; with no role the lab standard applies (classes recognised in any spelling, never guessed; a registry without a
grouping is classed by its samples' registered perturbation targets, and its own grouping wins where they disagree); the default
similarity set and PC1 maps are one map per target. Records are read as data (compiler.registered_sides), not as page text."""
from pathlib import Path
from types import SimpleNamespace

import yaml

from hicagent import targets
from hicagent.compiler import lab_standard, registered_sides
from hicagent.dataset import Dataset
from hicagent.library.sets import entities
from tests.helpers.engine import toy_workspace


from tests.helpers.library import SET as ASSETS  # the library tree: core + lab + the test set


def write_dataset(tmp_path, samples, **defaults):
    (tmp_path / 'd.yaml').write_text(yaml.safe_dump({'assembly': 'hg38', 'samples': samples, 'defaults': defaults}, sort_keys=False))
    return Dataset('d', tmp_path)


def dataset(tmp_path):
    samples = {name: {'condition': name, 'replicate': None, 'map_kind': kind, 'table': {'group': group}, 'files': {}}
               for name, kind, group in [('R', 'merged', 'ref'), ('T1', 'single', 'case'), ('T2', 'single', 'case'), ('TM', 'merged', 'case'),
                                         ('C1', 'single', 'rest'), ('C2', 'single', 'rest'), ('X', 'single', 'other')]}
    return write_dataset(tmp_path, samples)


def sides(ds, standard=None, **supplied):
    errors, needs, generated = [], [], set()
    record = registered_sides(ds, supplied, errors, needs, generated, standard)
    return record, supplied, errors, needs, generated


def standard_of_query():
    return lab_standard(SimpleNamespace(root=ASSETS), yaml.safe_load((ASSETS / 'queries/reference-drf-segments/query.yaml').read_text()))


def standard_sides(ds, **supplied):
    return sides(ds, standard_of_query(), **supplied)


def lab_dataset(tmp_path, groups=None, conditions=None, extra=()):
    """The lab's classes spelled as a registry may spell them; R is the registered merged map of the reference condition."""
    groups = groups or {k: k for k in ('reference', 'cohesin_and_loaders', 'others', 'cohesin_unloaders', 'not_classified')}
    rows = [('R', 'merged', groups['reference']), ('T1', 'single', groups['cohesin_and_loaders']), ('T2', 'single', groups['cohesin_and_loaders']),
            ('TM', 'merged', groups['cohesin_and_loaders']), ('C1', 'single', groups['others']), ('C2', 'single', groups['others']),
            ('CM', 'merged', groups['others']), ('U1', 'single', groups['cohesin_unloaders']), ('X1', 'single', groups['not_classified']), *extra]
    samples = {name: {'condition': (conditions or {}).get(name, name), 'replicate': None, 'map_kind': kind, 'table': {'group': group}, 'files': {}}
               for name, kind, group in rows}
    return write_dataset(tmp_path, samples, reference_condition='R')


ROWS = [  # name, kind, declared group, registered perturbation_target
    ('R', 'merged', 'reference', ['none']),
    ('K1', 'single', 'cohesin_and_loaders', ['RAD21']), ('KM', 'merged', 'cohesin_and_loaders', ['RAD21']),
    ('L1', 'single', 'cohesin_and_loaders', ['NIPBL']), ('LM', 'merged', 'cohesin_and_loaders', ['NIPBL']),
    ('D1', 'single', 'cohesin_and_loaders', ['NIPBL', 'RAD21']),     # a double knockdown: a target of its own
    ('L2', 'single', 'others', ['NIPBL']),                           # declared others, its target is a loader
    ('M1', 'single', 'not_classified', ['MAU2']),                    # declared no lab class, its target is a loader
    ('W1', 'single', 'cohesin_unloaders', ['WAPL']), ('P1', 'single', 'cohesin_unloaders', ['PDS5A']),
    ('P2', 'single', 'cohesin_unloaders', ['PDS5B']), ('PD', 'single', 'cohesin_unloaders', ['PDS5A', 'PDS5B']),
    ('C1', 'single', 'others', ['none']), ('C2', 'single', 'others', ['none']),
    ('CT', 'single', 'others', ['CTCF']), ('J1', 'single', 'others', ['BET']), ('J0', 'single', 'others', ['none'])]


def targeted_dataset(tmp_path, declared=True, rows=None):
    samples = {name: {'condition': name, 'replicate': None, 'map_kind': kind, 'perturbation_target': target,
                      **({'table': {'group': group}} if declared else {}), 'files': {}} for name, kind, group, target in (rows or ROWS)}
    return write_dataset(tmp_path, samples, reference_condition='R')


def test_the_calls_own_sides_replace_the_registrys_and_wrong_ways_of_giving_them_are_errors(tmp_path):
    ds = dataset(tmp_path)
    record, supplied, errors, needs, _ = sides(ds, treated_groups=['case'], comparison_groups=['rest'])
    assert not errors and not needs and supplied['groups'] == {'rest': ['C1', 'C2'], 'case': ['T1', 'T2', 'TM']}
    assert supplied['reference_condition'] == 'rest'
    assert 'interval_samples' not in supplied      # one route (NL-3c 2): the script's groups are the sides, there is no unit list
    assert record['merged_maps'] == ['TM'] and record['neither'] == {'ref': 1, 'other': 1}      # a registered merged map is a unit
    _, supplied, _, needs, _ = sides(ds)                                                      # no side named: both are asked for
    assert [n['param'] for n in needs] == ['treated_groups', 'comparison_groups'] and sorted(needs[0]['options']) == ['case', 'other', 'ref', 'rest']
    assert 'groups' not in supplied
    record, _, errors, needs, _ = sides(ds, groups={'ctl': ['C1', 'C2'], 'kd': ['T1', 'T2']})
    assert not errors and not needs and record['source'] == 'caller' and record['left_out'] == {'case': ['TM']}
    assert sides(ds, treated_groups=['nope'], comparison_groups=['rest'])[2][0]['what'] == 'unknown group'
    assert sides(ds, treated_groups=['case'], comparison_groups=['rest'], groups={'a': ['C1']})[2][0]['what'] == 'sides given twice'
    assert sides(ds, treated_groups=['case'])[2][0]['what'] == 'the other side is missing'


def test_a_call_with_no_role_gets_the_lab_standard_and_a_call_that_sets_a_role_replaces_it_and_the_record_says_what_the_standard_was(tmp_path):
    record, supplied, errors, needs, generated = standard_sides(lab_dataset(tmp_path))
    assert not errors and not needs and record['standard']['applied'] and record['standard']['changes'] == []
    # NL-3c flip: the comparison side is every group the treated side does not name, controls and unloaders included
    assert (supplied['treated_groups'], supplied['comparison_groups']) == (['cohesin_and_loaders'], ['others', 'cohesin_unloaders', 'not_classified'])
    assert supplied['groups'] == {'others+cohesin_unloaders+not_classified': ['C1', 'C2', 'CM', 'U1', 'X1'], 'cohesin_and_loaders': ['T1', 'T2', 'TM']}
    assert sum(supplied['groups'].values(), []) == ['C1', 'C2', 'CM', 'U1', 'X1', 'T1', 'T2', 'TM']   # merged maps count; the reference map is on neither side
    assert supplied['reference_samples'] == ['R'] and 'reference_samples' in generated
    assert 'segment_calling' not in record['standard']      # one route (NL-3c 2): nothing to say of how segments are called
    record, supplied, errors, needs, _ = standard_sides(
        lab_dataset(tmp_path), treated_groups=['cohesin_and_loaders'], comparison_groups=['others'],
        reference_samples=['C1'])
    assert not errors and not needs and not record['standard']['applied'] and supplied['reference_samples'] == ['C1']   # the call's value stays
    changes = {c['role']: c for c in record['standard']['changes']}
    assert set(changes) == {'DRF reference map'}          # the sides equal the standard's
    record, *_ = standard_sides(lab_dataset(tmp_path), groups={'ctl': ['C1', 'C2'], 'kd': ['T1', 'T2']}, reference_condition='ctl')
    changes = {c['role']: c for c in record['standard']['changes']}
    assert changes['treated side']['standard'] == ['T1', 'T2', 'TM'] and changes['treated side']['call'] == ['T1', 'T2'] and changes['comparison side']['call'] == ['C1', 'C2']


def test_the_lab_classes_are_recognised_in_any_spelling_and_a_registry_that_does_not_name_them_is_asked_not_guessed(tmp_path):
    spelled = lab_dataset(tmp_path, groups={'reference': 'Control', 'cohesin_and_loaders': 'Cohesin-and-Loaders', 'others': 'Others (including control)',
                                           'cohesin_unloaders': 'unloaders', 'not_classified': 'n/a'})
    record, supplied, errors, needs, _ = standard_sides(spelled)
    assert not errors and not needs and record['standard']['applied']
    assert (supplied['treated_groups'], supplied['comparison_groups']) == (['Cohesin-and-Loaders'], ['Others (including control)', 'unloaders', 'n/a'])
    other = tmp_path / 'other'
    other.mkdir()
    unknown = lab_dataset(other, groups={'reference': 'ref', 'cohesin_and_loaders': 'case', 'others': 'rest', 'cohesin_unloaders': 'x', 'not_classified': 'y'})
    record, supplied, errors, needs, _ = standard_sides(unknown)
    assert [n['param'] for n in needs] == ['treated_groups', 'comparison_groups'] and not errors
    assert not {'groups', 'reference_samples'} & set(supplied) and 'standard' not in record
    third = tmp_path / 'third'
    third.mkdir()                                                                              # only one of the lab's classes named: asked too
    one = lab_dataset(third, groups={'reference': 'ref', 'cohesin_and_loaders': 'cohesin_and_loaders', 'others': 'rest', 'cohesin_unloaders': 'x', 'not_classified': 'y'})
    assert [n['param'] for n in standard_sides(one)[3]] == ['treated_groups', 'comparison_groups']
    fourth = tmp_path / 'fourth'
    fourth.mkdir()                                                                             # the class column is found among several
    ds = lab_dataset(fourth)
    raw = yaml.safe_load((fourth / 'd.yaml').read_text())
    for name, row in raw['samples'].items():
        row['table']['batch'] = 'b1' if name in ('T1', 'C1', 'R') else 'b2'
    (fourth / 'd.yaml').write_text(yaml.safe_dump(raw, sort_keys=False))
    record, supplied, errors, needs, _ = standard_sides(Dataset('d', fourth))
    assert not errors and not needs and record['column'] == 'group' and supplied['treated_groups'] == ['cohesin_and_loaders']
    fifth = tmp_path / 'fifth'
    fifth.mkdir()                                                                              # not exactly one merged control: the reference map is asked for
    ds = lab_dataset(fifth, conditions={'R': 'ctl', 'CM': 'ctl'}, extra=[('CM2', 'merged', 'others')])
    raw = yaml.safe_load((fifth / 'd.yaml').read_text())
    raw['defaults']['reference_condition'] = 'ctl'
    (fifth / 'd.yaml').write_text(yaml.safe_dump(raw, sort_keys=False))
    record, supplied, errors, _, _ = standard_sides(Dataset('d', fifth))
    assert not errors and supplied['treated_groups'] and 'reference_samples' not in supplied and not record['standard']['reference']


def test_a_registry_without_a_grouping_is_classed_by_its_targets_and_its_own_grouping_wins_where_they_disagree(tmp_path):
    record, supplied, errors, needs, _ = standard_sides(targeted_dataset(tmp_path, declared=False))
    assert not errors and not needs and record['derived'] and record['standard']['applied']
    assert supplied['groups']['cohesin_and_loaders'] == ['K1', 'KM', 'L1', 'LM', 'D1', 'L2', 'M1']        # the class of all of a sample's targets
    assert supplied['groups']['others'] == ['C1', 'C2', 'CT', 'J1', 'J0'] and supplied['reference_samples'] == ['R'] and 'R' not in sum(supplied['groups'].values(), [])   # no registered column: the one comparison class, as before
    assert 'W1' not in sum(supplied['groups'].values(), []) and record['standard']['neither'] == {'reference': 1, 'cohesin_unloaders': 4}
    named = [*ROWS, ('Rad21KD_9', 'single', 'others', ['WAPL']), ('CTCFKD_9', 'single', 'others', ['RAD21'])]   # by target, never by name
    other = tmp_path / 'named'
    other.mkdir()
    _, supplied, *_ = standard_sides(targeted_dataset(other, declared=False, rows=named))
    assert 'Rad21KD_9' not in sum(supplied['groups'].values(), []) and 'CTCFKD_9' in supplied['groups']['cohesin_and_loaders']
    bare = [(n, k, g, None if n == 'C2' else t) for n, k, g, t in ROWS]                        # no registered target: no class, asked
    two = tmp_path / 'bare'
    two.mkdir()
    _, supplied, _, needs, _ = standard_sides(targeted_dataset(two, declared=False, rows=bare))
    assert 'groups' not in supplied and [n['param'] for n in needs] == ['treated_groups', 'comparison_groups']
    for name, rows in (('x1', [*ROWS, ('X1', 'single', 'others', ['ZNF999'])]), ('x2', [*ROWS, ('X2', 'single', 'others', ['RAD21', 'WAPL'])])):
        here = tmp_path / name
        here.mkdir()
        record, supplied, errors, needs, _ = standard_sides(targeted_dataset(here, declared=False, rows=rows))   # unknown / mixed-class target: asked
        assert not errors and 'groups' not in supplied and 'standard' not in record and [n['param'] for n in needs] == ['treated_groups', 'comparison_groups']
    grouped = tmp_path / 'grouped'
    grouped.mkdir()
    record, supplied, errors, needs, _ = standard_sides(targeted_dataset(grouped))
    assert not errors and not needs and not record.get('derived')
    on_sides = sum(supplied['groups'].values(), [])   # a declared column (NL-3c): every group the treated side does not name is the comparison side
    assert 'L2' in on_sides and 'M1' in on_sides and 'R' not in on_sides
    rows = {r['sample']: r for r in record['standard']['disagreements']}
    assert set(rows) == {'L2', 'M1'} and (rows['L2']['declared_class'], rows['L2']['vocabulary_class']) == ('others', 'cohesin and loaders')
    assert rows['M1']['declared_class'] is None and rows['M1']['targets'] == ['MAU2']


def test_the_default_similarity_set_is_one_map_per_target_and_is_withheld_when_a_target_has_several_maps(tmp_path):
    record, supplied, *_ = standard_sides(targeted_dataset(tmp_path))
    assert supplied['similarity_labels'] == {'RAD21': 'KM', 'NIPBL': 'LM', 'NIPBL+RAD21': 'D1', 'MAU2': 'M1', 'WAPL': 'W1',
                                             'PDS5A': 'P1', 'PDS5B': 'P2', 'PDS5A+PDS5B': 'PD', 'CTCF': 'CT', 'BET': 'J1'}   # merged map where one exists
    assert supplied['similarity_samples'] == list(supplied['similarity_labels'].values())
    derived = tmp_path / 'derived'
    derived.mkdir()
    assert standard_sides(targeted_dataset(derived, declared=False))[1]['similarity_samples'] == supplied['similarity_samples']   # declared or derived
    standard = standard_of_query()                                                              # held against the authors' set of Fig. 7e
    assert len(standard['spec']['similarity_reference']['samples']) == 10
    standard['spec'] = {**standard['spec'], 'similarity_reference': {'source': 'the authors', 'samples': ['KM', 'LM', 'M1', 'W1', 'P1', 'P2', 'PD', 'CT', 'J1']}}
    record = sides(targeted_dataset(tmp_path), standard)[0]
    assert record['standard']['similarity_vs_authors'] == {'extra': {'NIPBL+RAD21': 'D1'}, 'missing': [], 'same': [m for m in supplied['similarity_samples'] if m != 'D1']}
    for name, extra in (('several', ('P3', 'single', 'cohesin_unloaders', ['PDS5A'])), ('two-merged', ('KM2', 'merged', 'cohesin_and_loaders', ['RAD21']))):
        here = tmp_path / name
        here.mkdir()
        record, supplied, *_ = standard_sides(targeted_dataset(here, rows=[*ROWS, extra]))
        assert 'similarity_samples' not in supplied and record['standard']['similarity'] is None       # not decided between, said
    (tmp_path / 'lab').mkdir()
    assert 'similarity_samples' not in standard_sides(lab_dataset(tmp_path / 'lab'))[1]                                              # no registered target: no default set


def test_the_default_pc1_maps_are_one_treated_map_per_target_and_a_call_that_sets_sides_or_tracks_is_not_given_them(tmp_path):
    _, supplied, _, _, generated = standard_sides(targeted_dataset(tmp_path))
    assert supplied['pc1_samples'] == ['KM', 'LM', 'D1'] and 'pc1_samples' in generated      # the merged map where one exists; the reference has its own step
    _, called, *_ = standard_sides(targeted_dataset(tmp_path), treated_groups=['cohesin_and_loaders'], comparison_groups=['others'])
    assert 'pc1_samples' not in called
    record, called, *_ = standard_sides(targeted_dataset(tmp_path), pc1_samples=['K1', 'KM', 'LM'])
    assert called['pc1_samples'] == ['K1', 'KM', 'LM'] and [c['role'] for c in record['standard']['changes']] == ['PC1 maps (besides the reference)']
    errors, needs, supplied = [], [], {}
    registered_sides(targeted_dataset(tmp_path), supplied, errors, needs, set(), standard_of_query(), provided_tracks=True)
    assert 'pc1_samples' not in supplied                                                      # tracks the call gives replace the step
    extra = [*ROWS, ('K2', 'single', 'cohesin_and_loaders', ['RAD21']), ('KN', 'merged', 'cohesin_and_loaders', ['RAD21'])]
    here = tmp_path / 'many'
    here.mkdir()
    assert standard_sides(targeted_dataset(here, rows=extra))[1]['pc1_samples'] == ['K1', 'KM', 'K2', 'KN', 'LM', 'D1']   # two merged maps: all kept
    there = tmp_path / 'lab'
    there.mkdir()
    assert 'pc1_samples' not in standard_sides(lab_dataset(there))[1]                          # no target: every sample of the compared conditions


def test_every_vocabulary_target_is_in_one_class_with_its_source_and_the_query_compiles_to_the_lab_standard(tmp_path):
    classes = list(entities(ASSETS, 'vocabulary/group_classes').values())
    seen = {}
    for c in classes:
        assert c.get('targets') and all(e['source'] and e['names'] for e in c['targets']), c['name']
        for e in c['targets']:
            for n in e['names']:
                assert n.upper() not in seen, f'{n} is in {seen.get(n.upper())} and {c["name"]}'
                seen[n.upper()] = c['name']
    known = standard_of_query()['targets']
    assert known['NIPBL']['name'] == 'cohesin and loaders' and known['PDS5B']['name'] == 'cohesin unloaders'
    assert targets.classify(['none'], known)[0] == 'others' and targets.classify(['BRD4'], known)[0] == 'others'
    assert targets.classify(['NOPE'], known)[0] is None and targets.classify(None, known)[0] is None

    def groups(raw):                                                                           # the toy registry's samples carry the lab's classes
        for name, sample in raw['samples'].items():
            sample['table'] = {'group': 'others' if sample['condition'] == 'Control' else 'cohesin_and_loaders'}
    ws = toy_workspace(tmp_path, groups)
    params = {'measures': ['reference_drf_script_segments']}
    asked = ws.run(query='reference-drf-segments', params=params, plan_only=True)           # the toy registry has no merged control map: asked for
    assert [n['param'] for n in asked['needs']] == ['reference_samples']
    params['reference_samples'] = ['C1']
    plan = ws.run(query='reference-drf-segments', params=params, plan_only=True)
    assert not plan.get('needs') and not plan.get('errors'), plan.get('errors')
    got = {p['name']: p['value'] for p in plan['how']['params']}
    assert 'segment_calling' not in got and got['treated_groups'] == ['cohesin_and_loaders'] and got['comparison_groups']
    assert {c['role'] for c in plan['how']['sides']['standard']['changes']} == set()
    changed = ws.run(query='reference-drf-segments', plan_only=True, params={**params, 'treated_groups': ['cohesin_and_loaders'],
                                                                              'comparison_groups': ['others']})
    assert changed['how']['sides']['standard']['applied'] is False


def test_the_reference_map_is_on_neither_side_whichever_way_the_sides_are_given_and_a_call_that_names_it_on_a_side_is_refused(tmp_path):
    # the registry does not mark R as a merged map, so the target-derived grouping puts it with the other controls
    rows = [('R', 'single', 'reference', ['none']) if r[0] == 'R' else r for r in ROWS]
    ds = targeted_dataset(tmp_path, declared=False, rows=rows)
    record, supplied, errors, needs, generated = standard_sides(ds, reference_samples=['R'], treated_groups=['cohesin_and_loaders'],
                                                                comparison_groups=['cohesin_unloaders', 'others'])
    assert not errors and not needs and record['reference_apart'] == {'R': 'others'}
    assert all('R' not in members for members in supplied['groups'].values()) and 'R' not in sum(supplied['groups'].values(), [])
    assert 'C1' in supplied['groups']['cohesin_unloaders+others'] and 'W1' in sum(supplied['groups'].values(), [])   # nothing else left out
    # a declared grouping that lists the reference in a group: the same
    grouped = tmp_path / 'grouped'
    grouped.mkdir()
    record, supplied, errors, *_ = standard_sides(lab_dataset(grouped, groups={'reference': 'others', **{k: k for k in (
        'cohesin_and_loaders', 'others', 'cohesin_unloaders', 'not_classified')}}))
    assert not errors and record['reference_apart'] == {'R': 'others'}
    assert all('R' not in members for members in supplied['groups'].values())
    # named on a side by the call: refused, not dropped
    _, _, errors, *_ = standard_sides(ds, reference_samples=['R'], groups={'case': ['K1', 'KM'], 'rest': ['R', 'C1', 'C2']})
    assert [(e['where'], e['got']) for e in errors] == [('params.groups.rest', 'R')]


def test_a_plan_that_names_a_reference_map_of_a_compared_condition_reads_every_other_map_against_it(tmp_path):
    params = {'measures': ['reference_drf_script_segments'], 'reference_samples': ['C1']}
    ws = toy_workspace(tmp_path)                                   # no grouping: the sides are the conditions
    plan = ws.run(query='reference-drf-segments', params=params, plan_only=True)
    assert not plan.get('errors') and not plan.get('needs'), plan.get('errors') or plan.get('needs')
    assert plan['how']['samples']['reference_matrix'] == ['C1'] and plan['how']['sides']['reference_apart'] == {'C1': 'Control'}
    assert sorted(plan['how']['samples']['matrices']) == ['C2', 'T1', 'T2']
