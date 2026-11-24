"""Method choices on a compiled plan and on the cards a run reads from its delivery."""
import pytest

from hicagent.library import module_at
from hicagent.mcp_server import plan_page
from tests.helpers.engine import toy_workspace
from tests.helpers.external_sets import declaration
from tests.helpers.library_tree import REPO


def _plan(ws, measure, **params):
    receipt = ws.compose([measure], plan_only=True, params=params)
    assert receipt['status'] == 'completed', receipt.get('errors')
    return plan_page(receipt)


def _card(root, name, items=(), *, method_params=None, chosen=None, **params):
    cards = module_at(REPO / 'sets/core/tools/cards.py')
    render = cards._catalog()
    return cards.card(render.registry()[name], {}, items, root, params, set(), render, [],
                      depth='full depth only', method_params=method_params, chosen=chosen)


@pytest.mark.parametrize(('orientation', 'classes', 'pooled'), [
    pytest.param(['enabled'], [], True, id='orientation-on-pooled'),
    pytest.param(['enabled'], ['convergent'], False, id='class-selected'),
    pytest.param([], [], False, id='orientation-off'),
])
def test_site_pair_plan_and_card_explain_when_contacts_are_pooled(tmp_path, orientation, classes, pooled):
    ws = toy_workspace(tmp_path)
    sites = tmp_path / 'sites.bed'
    sites.write_text('chrA\t2000000\t2000100\nchrA\t2500000\t2500100\n')
    peaks = declaration(sites, type_='peak_set', adapter='peak_bed', assembly='synth1')
    peaks['declare']['condition'] = 'Control'
    motifs = tmp_path / 'motifs.bed'
    motifs.write_text('chrom\tstart\tend\tscore\tstrand\nchrA\t2000000\t2000010\t1\t+\n')
    motif_set = declaration(motifs, type_='motif_set', adapter='motif_bed', assembly='synth1')
    motif_set['options']['header'] = True
    # registered anchors: the toy maps are 50 kb only, where pooled cooltools dots is refused at compile time
    loops = tmp_path / 'anchors.bedpe'
    loops.write_text('chrA\t2000000\t2010000\tchrA\t2500000\t2510000\n')
    external = {'sites': peaks, 'motifs': motif_set}
    if orientation:
        external['anchors'] = declaration(loops, assembly='synth1')
    name = 'site_pair_contacts'
    asked = [name, 'anchor_motif_orientation'] if orientation else [name]
    plan = ws.compose(asked, plan_only=True, external_sets=external, params={
        'site_pair_sets': ['sites'], 'peak_sets': ['sites'], 'motif_sets': ['motifs'],
        'site_pair_motif_classes': classes,
        **({'anchor_sets': ['anchors']} if orientation else {}),
    })
    assert plan['status'] == 'completed', plan['errors']
    pileup, = [line for line in plan['plan'] if '.site_pairs.' in line and ' = loop_pileup' in line]
    assert ('.classified.' in pileup) == bool(classes)
    resolved = {row['name']: row for row in plan['how']['params'] if not row.get('unused') and row.get('applies', True)}
    card = _card(tmp_path, name, method_params=resolved)
    page = plan_page(plan)
    choices = next(c['item_choices'] for c in module_at(REPO / 'sets/core/tools/render.py').load_vocabulary()['concepts']
                   if c['name'] == 'site_pair_motif_class')
    for lines in ([pileup], page.splitlines(), card['brief'], card['full']):
        hints = [line for line in lines if 'pooled over all orientation classes' in line]
        assert bool(hints) == pooled
        if pooled:
            hint, = hints
            assert f'site_pair_motif_classes=["{choices[0]}"]' in hint
            assert ', '.join(choices) in hint


def test_boundary_threshold_lists_otsu_without_computing_it(tmp_path):
    ws = toy_workspace(tmp_path)
    name = 'boundary_retention'
    plan_line = next(line for line in _plan(ws, name).splitlines() if line.startswith(f'- {name} · threshold:'))
    assert all(text in plan_line for text in ('Li (cooltools', 'Otsu (cooltools', 'give threshold=Otsu'))
    card = _card(tmp_path, name, threshold='Li')
    for section in ('brief', 'full'):
        line = next(line for line in card[section] if line.startswith('threshold:'))
        assert plan_line.removeprefix(f'- {name} · ') in line
        assert 'with Otsu: (not computed in this run)' in line


def test_compartment_resolution_lists_standard_layers_on_plan_and_card(tmp_path):
    ws = toy_workspace(tmp_path)
    name = 'compartment_sign'
    default = ws.compose([name], plan_only=True)
    finer = ws.compose([name], params={'bin_size': 50000}, plan_only=True)
    for plan, resolution in ((default, 100000), (finer, 50000)):
        assert plan['status'] == 'completed', plan.get('errors')
        assert next(p['value'] for p in plan['how']['params'] if p['name'] == 'bin_size') == resolution
        choice = next(line for line in plan['method_choices'] if line.startswith(f'- {name} · bin_size:'))
        assert 'give bin_size=25000' in choice
    override = next(line for line in finer['method_choices'] if line.startswith(f'- {name} · bin_size:'))
    assert 'used: 50000; default 100000' in override
    resolved = {p['name']: p for p in finer['how']['params']}
    card = _card(tmp_path, name, method_params=resolved)
    assert any('used: 50000; default 100000' in line for line in card['full'] if line.startswith('bin_size:'))


def test_boundary_call_changes_its_recipe_and_explains_the_used_threshold(tmp_path):
    ws = toy_workspace(tmp_path)
    name = 'boundary_retention'
    params = {'windows': [200000], 'match_tolerance_bins': 1}
    reason = 'Compare the standard Otsu boundary calls.'
    threshold_calls = ({}, {'threshold': 'Otsu'}, {'threshold': {'value': 'Otsu', 'reason': reason}}, {'threshold': 0.5})
    plans = [ws.compose([name], params={**params, **call}, plan_only=True) for call in threshold_calls]
    for plan in plans:
        assert plan['status'] == 'completed', plan.get('errors')
    recipes = [next(r for r in plan['how']['measure_recipes'] if r['measure'] == name) for plan in plans]
    original = name + '[boundary_source=called,match_tolerance_bins=1,window=200000]'
    otsu = original.replace('window=', 'threshold="Otsu",window=')
    numeric = original.replace('window=', 'threshold=0.5,window=')
    assert [r['id'] for r in recipes] == [original, otsu, otsu, numeric]
    assert [r['changed'] for r in recipes] == [[], ['threshold'], ['threshold'], ['threshold']]

    for plan, (value, standard, explanation) in zip(plans[1:], [('Otsu', True, 'no reason given'),
                                                                  ('Otsu', True, reason),
                                                                  (0.5, False, 'non-standard')]):
        rows = {row['name']: row for row in plan['how']['params']}
        threshold = rows['threshold']
        assert threshold['default'] == 'Li' and threshold['value'] == value and threshold['standard'] is standard
        assert threshold['level'] == 'profile_overridable' and threshold['from'] == 'caller'
        assert threshold.get('reason') == (reason if explanation == reason else None)
        card = _card(tmp_path, name, threshold=value, method_params=rows)
        for lines in (plan_page(plan).splitlines(), card['brief'], card['full']):
            line = next(line for line in lines if 'threshold: default Li' in line)
            assert f'this run {value}' in line and explanation in line
            # the switch hint offers the way back to the default, not the value already used
            assert 'give threshold=Li' in line and 'give threshold=Otsu' not in line
            if standard:
                assert "this run Otsu (cooltools 0.7.0, insulation threshold='Otsu')" in line
        if standard:
            assert threshold['source']['where'] == "insulation threshold='Otsu'"
        else:
            assert 'source' not in threshold and 'reason' not in threshold


def test_eigenvalue_card_lists_e1_without_an_orientation_delivery(tmp_path):
    card = _card(tmp_path, 'compartment_eigenvalues', compartment_axis='gc')
    axis = next(line for line in card['full'] if line.startswith('compartment_axis:'))
    assert 'with E1: (not computed in this run)' in axis


def test_no_section_for_a_measure_without_alternatives(tmp_path):
    ws = toy_workspace(tmp_path)
    name = 'cis_trans_probability'   # no parameter of it lists alternatives
    assert 'Method choices' not in _plan(ws, name)
    card = _card(tmp_path, name)
    cards = module_at(REPO / 'sets/core/tools/cards.py')
    render = cards._catalog()
    measure = render.registry()[name]
    # Setting a nonempty choice on otherwise identical input adds a line to each presentation of the card.
    measure['parameters']['cis_trans_probability.cis_distance_bin_width']['alternatives'] = [
        {'value': 'other', 'source': {'tool': 'cooltools', 'version': '0.7.0'}}]
    with_choice = cards.card(measure, {}, [], tmp_path, {}, set(), render, [], depth='full depth only')
    for section in ('brief', 'full'):
        assert [line for line in with_choice[section] if not line.startswith('cis_trans_probability.cis_distance_bin_width:')] == card[section]
        assert any(line.startswith('cis_trans_probability.cis_distance_bin_width:') and 'fixed in this measure' in line
                   for line in with_choice[section])


def test_consensus_plan_reuses_calling_tracks_with_random_baseline_off(tmp_path):
    ws = toy_workspace(tmp_path)
    receipt = ws.compose(['boundary_consensus_retention'], params={'windows': [200000]}, plan_only=True)
    assert receipt['status'] == 'completed', receipt.get('errors')
    steps = ws.store.read_receipt(receipt['run_id'])['expanded']
    consensus = next(step for step in steps if step['operator'] == 'boundary_consensus')
    calls = next(step for step in steps if step['operator'] == 'call_boundaries')
    assert consensus['in']['tracks'] == calls['in']['track']


def test_track_only_threshold_is_not_reported_as_a_library_deviation():
    from hicagent.result_rows import library_settings
    from tests.helpers.library import shipped

    spec = shipped().operators['insulation'].methods['cooltools'].spec
    steps = [{'id': 'track', 'operator': 'insulation', 'spec': spec}]
    jobs = [{'id': 'track', 'status': 'completed', 'settings': {'cooltools.insulation threshold': 0.0}}]
    assert not library_settings(steps, jobs)


def test_compartment_card_e1_wording_uses_the_resolved_orientation_track(tmp_path):
    for name in ('compartment_switching', 'pc1_correlation', 'compartment_sign'):
        for track, expected in [('gene_density', 'E1 phased by gene density'), ('gc', 'E1 phased by GC')]:
            card = _card(tmp_path, name, orientation_track=track)
            for section in ('brief', 'full'):
                line = next(line for line in card[section] if line.startswith('E1 used:'))
                assert expected in line
        card = _card(tmp_path, name)
        assert 'phased by' not in next(line for line in card['full'] if line.startswith('E1 used:'))
