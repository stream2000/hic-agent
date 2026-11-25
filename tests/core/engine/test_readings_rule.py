"""The generic `readings` rule (planner/rules.py, DESIGN-READINGS §3) and what it puts on the plan: `how.readings` (one row per
asked measure and axis: the primary, who chose it, the companions with their cost and whether they are computed) and the
`reading` tag on a parameter's alternatives. The rule knows no measure: the first tests hand it synthetic axes. An axis nothing
pinned computes its `beside` companions by adding them to a list parameter (primary first, `changed_from` on the record); a
pinned axis never changes. The shipped measures, which declare only what the library computes today, plan exactly as before."""
import subprocess
import sys

import pytest
import yaml

from hicagent.planner import rules
from tests.helpers.engine import toy_workspace
from tests.helpers.library import copy_repository
from tests.helpers.library_tree import ROOT

SOURCE = {'library': 'a choice of the library'}
CHROMS = {'chroms': ['chrA']}      # the toy registry has no autosomes to default to


def option(name, sets=None, **fields):
    return {'name': name, 'says': name, 'sets': sets or {}, 'source': SOURCE, 'cost': 'none', **fields}


def grouping(own='beside', own_cost='moderate'):
    return {'measure': 'm', 'axis': 'e1_grouping', 'params': {'groupings': 'groupings'}, 'lists': {'groupings': True},
            'spec': {'kind': 'school', 'question_names': True, 'says': 'whose E1',
                     'options': [option('shared', {'groupings': 'shared'}, default=True),
                                 option('own', {'groupings': 'own'}, cost=own_cost, **({'computed': own} if own else {}))]}}


def window():
    return {'measure': 'm', 'axis': 'window', 'params': {'window': 'windows'}, 'lists': {'windows': True},
            'spec': {'kind': 'sensitivity', 'says': 'the insulation window',
                     'options': [option('w200k', {'window': 200000}, default=True),
                                 option('w500k', {'window': 500000}, cost='moderate', computed='beside')]}}


def pooling():
    return {'measure': 'm', 'axis': 'pooling', 'params': {}, 'lists': {},
            'spec': {'kind': 'school', 'says': 'how the pairs are weighted',
                     'options': [option('pooled', default=True), option('equal_weight')]}}


def track():
    return {'measure': 'm', 'axis': 'track', 'params': {'track': 'track'}, 'lists': {'track': False},
            'spec': {'kind': 'scenario', 'says': 'the track',
                     'options': [option('gc', {'track': 'gc'}, default=True),
                                 option('gene_density', {'track': 'gene_density'}, cost='cheap')]}}


def run(axes, values, origins=None, skip=None):
    record = {name: {'origin': origin} for name, origin in (origins or {}).items()}
    return rules.apply('readings', {}, axes=axes, values=values, record=record, skip=skip or {})


def only(found):
    assert len(found['rows']) == 1
    return found['rows'][0]


def test_an_axis_nothing_pinned_adds_its_beside_companion_to_the_list_parameter_primary_first():
    found = run([grouping()], {'groupings': ['shared']}, {'groupings': 'measure:m'})
    assert found['set'] == {'groupings': ['shared', 'own']}
    row = only(found)
    assert (row['primary'], row['chosen_by'], row['params'], row['question_names']) == ('shared', 'default', ['groupings'], True)
    assert row['companions'] == [{'name': 'own', 'cost': 'moderate', 'computed': True, 'computed_by': 'rule:readings'}]
    assert row['source'] == SOURCE


def test_an_axis_a_caller_template_or_preset_pinned_adds_no_companion_and_says_why_not():
    for origin, chosen in (('caller', 'caller'), ('template', 'verify'), ('preset:standing', 'verify')):
        found = run([grouping()], {'groupings': ['shared']}, {'groupings': origin})
        assert found['set'] == {}
        row = only(found)
        assert (row['primary'], row['chosen_by']) == ('shared', chosen)
        assert row['companions'][0]['computed'] is False and row['companions'][0]['why_not'] == f'pinned by {origin}'


def test_the_companion_a_caller_asked_for_in_the_list_is_recorded_as_computed():
    found = run([grouping()], {'groupings': ['own', 'shared']}, {'groupings': 'caller'})
    row = only(found)
    assert (row['primary'], row['chosen_by']) == ('own', 'caller')
    assert row['companions'] == [{'name': 'shared', 'cost': 'none', 'computed': True, 'computed_by': 'caller'}]
    assert found['set'] == {}


def test_a_companion_the_default_already_holds_changes_nothing_and_is_recorded_as_computed_by_the_default():
    found = run([window()], {'windows': [200000, 500000]}, {'windows': 'measure:m'})
    assert found['set'] == {}
    assert only(found)['companions'] == [{'name': 'w500k', 'cost': 'moderate', 'computed': True, 'computed_by': 'default'}]


def test_a_reading_the_primary_step_writes_adds_nothing_and_is_recorded_as_computed():
    found = run([pooling()], {})
    row = only(found)
    assert (row['primary'], row['chosen_by'], row['params']) == ('pooled', 'default', [])
    assert row['companions'] == [{'name': 'equal_weight', 'cost': 'none', 'computed': True, 'computed_by': 'the primary step'}]
    assert found['set'] == {}


def test_a_listed_or_expensive_companion_is_not_added_and_says_so():
    listed = only(run([grouping(own=None)], {'groupings': ['shared']}, {'groupings': 'measure:m'}))
    assert listed['companions'] == [{'name': 'own', 'cost': 'moderate', 'computed': False, 'why_not': 'listed'}]
    dear = only(run([grouping(own='listed', own_cost='expensive')], {'groupings': ['shared']}, {'groupings': 'measure:m'}))
    assert dear['companions'][0]['why_not'] == 'expensive'
    string = only(run([track()], {'track': 'gc'}, {'track': 'measure:m'}))
    assert string['companions'][0]['why_not'] == 'listed'          # one value per run: only listed


def test_a_sweep_the_measure_does_not_read_here_is_not_extended():
    found = run([window()], {'windows': [200000]}, {'windows': 'measure:m'}, skip={'windows': 'applies_with'})
    assert found['set'] == {} and only(found)['companions'][0]['why_not'] == 'not applied here'


def test_no_origin_is_said_to_be_named_by_the_question_because_the_plan_record_has_no_question_origin():
    """Q05, Q06, Q01: a value the caller set in this call was printed "named by the question". The record's origins are caller,
    template, preset, rule and default; none says a question named anything, so no text may."""
    from hicagent import readings_text
    from hicagent.planner import rules
    for origin in ('caller', 'template', 'preset:standing', 'rule:resolution_merge', 'default', None, 'anything else'):
        for composed in (False, True):
            assert 'question' not in rules.chosen_by(origin, composed), (origin, composed)
    assert rules.chosen_by('caller') == 'caller' and readings_text._BY['caller'] == 'set in this call'
    assert not [k for k, v in readings_text._BY.items() if 'question' in k or 'named by the question' in v]


def test_a_caller_value_outside_the_declared_options_has_no_primary_and_keeps_the_companions_listed():
    found = run([window()], {'windows': [300000]}, {'windows': 'caller'})
    row = only(found)
    assert row['primary'] is None and row['value'] == [300000] and row['chosen_by'] == 'caller'
    assert [c['name'] for c in row['companions']] == ['w200k', 'w500k']
    assert found['set'] == {}


def test_a_context_rule_that_chose_the_value_is_named_and_its_companion_is_still_added():
    found = run([grouping()], {'groupings': ['shared']}, {'groupings': 'rule:resolution_merge'})
    assert only(found)['chosen_by'] == 'rule:resolution_merge'
    assert found['set'] == {'groupings': ['shared', 'own']}


def test_the_other_readings_of_an_axis_are_offered_as_tagged_alternatives_of_its_parameter():
    found = run([track()], {'track': 'gc'}, {'track': 'measure:m'})
    assert found['options'] == {'track': [{'value': 'gene_density', 'source': SOURCE, 'reading': {
        'measure': 'm', 'axis': 'track', 'name': 'gene_density', 'kind': 'scenario', 'cost': 'cheap', 'computed': False,
        'why_not': 'listed'}}]}


# ---- a companion on a grid of whole bins (the length's `multiple_of`): the same snap_to_bins rule decides it ----

def at(size, *lengths):
    """A stand-in for the plan's `fit`: the nearest whole bins of `size` for the parameters that must be (a tie takes the lower)."""
    def fit(param, value):
        if param not in lengths or value > 0 and not value % size:
            return None
        low = int(value // size) * size
        return {'value': max(size, low if value - low <= low + size - value else low + size), 'bin_size': size}
    return fit


def fitted(axes, values, size, origins=None):
    record = {name: {'origin': origin} for name, origin in (origins or {'windows': 'measure:m'}).items()}
    return rules.apply('readings', {}, axes=axes, values=values, record=record, skip={}, fit=at(size, 'windows'))


def test_a_companion_off_the_grid_is_added_as_the_whole_bins_it_snaps_to_and_the_tag_says_so():
    # 40 kb bins: 500 kb is 12.5 bins, a tie, so the companion is computed at 480 kb; the list is already [200000, 480000] after the
    # default's own snap, so nothing is added and the row names the value that was computed, not the declared one
    held = fitted([window()], {'windows': [200000, 480000]}, 40000)
    assert held['set'] == {}
    assert only(held)['companions'] == [{'name': 'w500k', 'cost': 'moderate', 'computed': True, 'computed_by': 'default',
                                         'snapped_to': 480000, 'bin_size': 40000}]
    # a list that lacks it gets the snapped value, never the declared 500000
    added = fitted([window()], {'windows': [200000]}, 40000)
    assert added['set'] == {'windows': [200000, 480000]}
    tag = only(added)['companions'][0]
    assert (tag['computed'], tag['computed_by'], tag['snapped_to'], tag['bin_size']) == (True, 'rule:readings', 480000, 40000)
    # the alternative the parameter offers is the value used
    assert [o['value'] for o in added['options']['windows']] == [480000]


def test_a_companion_on_a_200_kb_grid_is_computed_at_400_kb():
    found = fitted([window()], {'windows': [200000]}, 200000)
    assert found['set'] == {'windows': [200000, 400000]}
    assert only(found)['companions'][0]['snapped_to'] == 400000
    assert fitted([window()], {'windows': [200000, 400000]}, 200000)['set'] == {}


def test_a_companion_that_snaps_onto_the_primary_is_not_computed_twice_and_says_so():
    # 1 Mb bins: a window below one bin is one bin, so both readings are the same 1 Mb window
    found = fitted([window()], {'windows': [1000000]}, 1000000)
    assert found['set'] == {}
    row = only(found)
    assert row['primary'] == 'w200k'
    assert row['companions'] == [{'name': 'w500k', 'cost': 'moderate', 'computed': False, 'snapped_to': 1000000,
                                  'bin_size': 1000000, 'why_not': 'snaps onto the primary at this bin'}]


def test_a_whole_companion_and_a_pinned_list_are_untouched_by_the_grid():
    whole = fitted([window()], {'windows': [200000]}, 100000)
    assert whole['set'] == {'windows': [200000, 500000]} and 'snapped_to' not in only(whole)['companions'][0]
    pinned = fitted([window()], {'windows': [200000, 480000]}, 40000, {'windows': 'caller'})
    assert pinned['set'] == {} and only(pinned)['companions'][0] == {
        'name': 'w500k', 'cost': 'moderate', 'computed': False, 'why_not': 'pinned by caller'}


# ---- on a plan ----

def readings_of(plan):
    return {(row['measure'], row['axis']): row for row in plan['how'].get('readings') or []}


def rows_of(plan):
    return {row['name']: row for row in plan['how']['params']}


def test_a_plan_of_the_shipped_measures_says_which_reading_it_rests_on_and_changes_no_value(tmp_path):
    ws = toy_workspace(tmp_path)
    plan = ws.compose(['compartment_strength', 'boundary_count_change'], plan_only=True, params=CHROMS)
    rows = readings_of(plan)
    e1 = rows['compartment_strength', 'e1_grouping']
    assert (e1['primary'], e1['chosen_by'], e1['kind'], e1['question_names']) == ('shared', 'default', 'school', True)
    # the own-E1 reading is declared beside: a call that names neither school computes it (A1, two-school rows L03 / L36)
    # own (Schwarzer 2017) and sign (the paper's class rule, Gu 2026) are both computed beside the pooled-control primary
    assert e1['companions'] == [{'name': 'own', 'cost': 'moderate', 'computed': True, 'computed_by': 'rule:readings'},
                                {'name': 'sign', 'cost': 'moderate', 'computed': True, 'computed_by': 'rule:readings'}]
    assert rows_of(plan)['saddle_groupings']['value'] == ['shared', 'own', 'sign']
    track = rows['compartment_strength', 'orientation_track']
    assert (track['primary'], track['chosen_by'], track['kind']) == ('gc', 'default', 'scenario')
    sweep = rows['boundary_count_change', 'window']
    assert sweep['primary'] == 'w200k' and sweep['companions'][0]['computed'] is True
    assert sweep['companions'][0]['computed_by'] == 'default'
    params = rows_of(plan)
    assert params['windows']['value'] == [200000, 500000] and 'changed_from' not in params['windows']
    # the other reading of a parameter is an alternative of its row, tagged with the axis it belongs to
    alternatives = {a['value']: a for a in params['orientation_track']['alternatives']}
    assert alternatives['gene_density']['reading'] == {
        'measure': 'compartment_strength', 'axis': 'orientation_track', 'name': 'gene_density', 'kind': 'scenario',
        'cost': 'cheap', 'computed': False, 'why_not': 'listed'}


def test_a_caller_who_names_the_reading_is_recorded_as_having_chosen_it(tmp_path):
    ws = toy_workspace(tmp_path)
    plan = ws.compose(['compartment_strength'], plan_only=True, params={**CHROMS, 'saddle_groupings': ['own']})
    row = readings_of(plan)['compartment_strength', 'e1_grouping']
    assert (row['primary'], row['chosen_by']) == ('own', 'caller')
    assert rows_of(plan)['saddle_groupings']['value'] == ['own']


def stripped(repo):
    """The shipped library with no `readings:` at all (and the summary rows with no `reading:` tag, which names a declared option)."""
    for path in sorted((repo / 'sets').glob('*/measures/*.yaml')):
        text = path.read_text()
        measure = yaml.safe_load(text)
        if 'readings' in measure:
            measure.pop('readings')
            summary = measure.get('summary') or {}
            for row in [*(summary.get('rows') or []), *(summary.get('nulls') or [])]:
                row.pop('reading', None)
            path.write_text(yaml.safe_dump(measure, sort_keys=False))
    # the templates generated from the registry carry the summary rows: rendered again, as the library check requires
    done = subprocess.run([sys.executable, str(ROOT / 'scripts/assets/render.py'), '--repository', str(repo)],
                          capture_output=True, text=True, cwd=ROOT)
    assert done.returncode == 0, done.stdout + done.stderr


def without_summaries(repo):
    """The library with no `summary:` either (a summary step carries the readings its rows are tagged with, so it moves with the
    axes by design: this test is about the plan of the measures themselves), the generated templates written again."""
    import subprocess
    import sys
    from tests.helpers.library_tree import ROOT
    for path in sorted((repo / 'sets').glob('*/measures/*.yaml')):
        measure = yaml.safe_load(path.read_text())
        if measure.pop('summary', None) is not None:
            path.write_text(yaml.safe_dump(measure, sort_keys=False, width=10 ** 6))
    done = subprocess.run([sys.executable, str(ROOT / 'scripts/assets/render.py'), '--repository', str(repo)],
                          capture_output=True, text=True, cwd=ROOT)
    assert done.returncode == 0, done.stdout + done.stderr


def digest(plan):
    """What a plan holds that a reuse key is made of, and what it says it rests on: the compiled steps (operator, parameters,
    inputs), the parameters with their values, the recipes. Not the plan id or the query version, which hash the library's
    text and move with any edit of it."""
    how, query = plan['how'], plan['query']
    return untagged({'status': plan['status'], 'steps': how['steps'], 'recipes': how.get('measure_recipes'),
            'compiled': {k: v for k, v in query.items() if k not in ('version', 'name', 'limits')},
            'params': sorted((r['name'], str(r.get('value')), r.get('from')) for r in how['params'])})


def untagged(node):
    """The same record with the `reading:` tag of each summary row left out: a row says which option it belongs to, and with no
    `readings:` there is no option to name (the rows themselves, and so the summary step's other parameters, stay.)"""
    if isinstance(node, dict):
        return {k: untagged(v) for k, v in node.items() if not (k == 'reading' and 'table' in node)}
    if isinstance(node, (list, tuple)):
        return [untagged(v) for v in node]
    return node


@pytest.fixture(scope='module')
def axes_pair(tmp_path_factory):
    """The two libraries and their toy workspaces, built once for the module (a copy of the repository, a render and a registry each):
    the shipped library, and the same library with no `readings:` and no `summary:`. The cases below only compose on them."""
    pair = {}
    for name, strip in (('with', False), ('without', True)):
        root = tmp_path_factory.mktemp(name)
        repo = copy_repository(root / 'assets')
        if strip:
            stripped(repo)
        without_summaries(repo)
        pair[name] = (root, toy_workspace(root, assets_dir=repo))
    return pair


# boundary_consensus_retention computes its Dixon DI-HMM companion beside by default, so its plan has more steps than a library
# with no axes by design (tests/core/engine/test_boundary_caller_reading.py); boundary_retention stands for the window sweep here.
# compartment_strength is not in the list: its own-E1 companion is added by the readings rule, so its plan differs by design
# (test_an_axis_whose_companion_is_declared_beside_computes_it_unless_the_call_pinned_the_axis covers it).
# The second field: the toy workspace gives the plan steps (the other two sets ask for an input the toy registry does not hold, so
# their plan is `needs_input` with no steps; they still have to be equal). Plans with steps, not only questions, are compared.
@pytest.mark.parametrize('asked, has_steps', [(['loop_strength'], False), (['boundary_count_change'], True),
                                              (['boundary_retention'], True), (['site_pair_contacts'], False)],
                         ids=lambda value: value[0] if isinstance(value, list) else str(value))
def test_the_same_plans_with_and_without_the_declared_axes_have_the_same_steps_parameters_and_reuse_keys(axes_pair, asked, has_steps,
                                                                                                         monkeypatch):
    digests = {}
    for name, (root, ws) in axes_pair.items():
        monkeypatch.chdir(root)      # open_workspace left the working directory at the root of the last pair built
        digests[name] = digest(ws.compose(asked, plan_only=True, params={**CHROMS, 'bin_size': 50000}))
    assert digests['with'] == digests['without']
    if has_steps:
        assert digests['with']['status'] == 'completed' and digests['with']['steps']['total']


def test_an_axis_whose_companion_is_declared_beside_computes_it_unless_the_call_pinned_the_axis(tmp_path):
    repo = copy_repository(tmp_path / 'assets')
    path = repo / 'sets/core/measures/compartment_strength.yaml'
    measure = yaml.safe_load(path.read_text())
    assert measure['readings']['e1_grouping']['options'][1]['computed'] == 'beside'      # the shipped declaration (A1)
    ws = toy_workspace(tmp_path, assets_dir=repo)

    free = ws.compose(['compartment_strength'], plan_only=True, params=CHROMS)
    row = rows_of(free)['saddle_groupings']
    assert row['value'] == ['shared', 'own', 'sign'] and row['origin'] == 'rule:readings'      # own (Schwarzer) and sign (Gu) beside
    assert (row['changed_from']['value'], row['changed_from']['by']) == (['shared'], 'rule:readings')
    e1 = readings_of(free)['compartment_strength', 'e1_grouping']
    # own (Schwarzer 2017) and sign (the paper's class rule, Gu 2026) are both computed beside the pooled-control primary
    assert e1['companions'] == [{'name': 'own', 'cost': 'moderate', 'computed': True, 'computed_by': 'rule:readings'},
                                {'name': 'sign', 'cost': 'moderate', 'computed': True, 'computed_by': 'rule:readings'}]

    pinned = ws.compose(['compartment_strength'], plan_only=True, params={**CHROMS, 'saddle_groupings': ['shared']})
    assert rows_of(pinned)['saddle_groupings']['value'] == ['shared']
    assert readings_of(pinned)['compartment_strength', 'e1_grouping']['companions'][0]['why_not'] == 'pinned by caller'
    assert free['how']['steps']['total'] > pinned['how']['steps']['total']      # the own-E1 steps are planned only when added


def test_the_shipped_own_e1_reading_is_planned_beside_when_unpinned_and_not_when_pinned_and_pc1_stays_the_primary(tmp_path):
    ws = toy_workspace(tmp_path)
    free = ws.compose(['compartment_strength'], plan_only=True, params=CHROMS)
    row = readings_of(free)['compartment_strength', 'e1_grouping']
    assert (row['primary'], row['chosen_by']) == ('shared', 'default')              # the primary is unchanged
    assert [c['name'] for c in row['companions'] if c['computed']] == ['own', 'sign']
    shared = ws.compose(['compartment_strength'], plan_only=True, params={**CHROMS, 'saddle_groupings': ['shared']})
    row = readings_of(shared)['compartment_strength', 'e1_grouping']
    assert row['companions'][0]['computed'] is False and row['companions'][0]['why_not'] == 'pinned by caller'
    assert rows_of(shared)['saddle_groupings']['value'] == ['shared']
    own = ws.compose(['compartment_strength'], plan_only=True, params={**CHROMS, 'saddle_groupings': ['own']})
    assert rows_of(own)['saddle_groupings']['value'] == ['own']                       # a pinned school adds no companion


def test_the_own_e1_summary_row_is_tagged_with_its_reading_and_the_shared_label_says_what_it_measures():
    spec = yaml.safe_load((ROOT / 'assets/sets/core/measures/compartment_strength.yaml').read_text())
    rows = spec['summary']['rows']
    # the own reading has its genome-wide row and, beside it, its per-region rows (the primary's twin, lane A)
    own = {r['table']: r for r in rows if r.get('reading') == 'e1_grouping:own'}
    assert set(own) == {'saddle_own_e1/strength.tsv', 'saddle_own_e1/region_strength.tsv'}
    assert own['saddle_own_e1/strength.tsv']['contrast'] == 'compartment_strength_own_e1'
    options = {o['name']: o for o in spec['readings']['e1_grouping']['options']}
    assert options['own']['computed'] == 'beside'
    assert 'pattern retention against the control' in options['shared']['says']
    assert 'pattern retention against the control' in rows[0]['label']


def more_resolutions(raw):
    """Plans read the registry, not the files: say every sample has the 40 kb and 200 kb tables a bare boundary call meets."""
    for sample in raw['samples'].values():
        table = sample['files']['mcool']['resolutions']
        table.update({size: table[50000] for size in (40000, 200000)})


@pytest.fixture
def equal_depth(monkeypatch):
    """The depth rule reads the cooler of each sample at the call's bin size; the fixtures have 50 and 100 kb only, so every
    sample is given the same depth (the windows, not the depth plan, are what these plans are about)."""
    from hicagent import depth_rule

    def flat(dataset, store, samples, bin_size, chroms, bases):
        bases.update(dict.fromkeys(samples, depth_rule.RAW_CIS))
        return dict.fromkeys(samples, 1000)
    monkeypatch.setattr(depth_rule, 'cis_contacts', flat)


def boundary_windows(tmp_path, size, **params):
    tmp_path.mkdir(parents=True, exist_ok=True)
    ws = toy_workspace(tmp_path, more_resolutions)
    plan = ws.compose(['boundary_count_change'], plan_only=True, params={**CHROMS, 'bin_size': size, **params})
    assert plan['status'] == 'completed', plan.get('errors')
    return plan


def test_a_bare_boundary_call_at_40_kb_and_200_kb_plans_whole_bins_only_and_names_the_snapped_companion(tmp_path, equal_depth):
    from hicagent.mcp_server import plan_page
    for size, windows, said in ((40000, [200000, 480000], 'w500k: 480 kb at 40 kb bins (snapped to a multiple of the bin)'),
                                (200000, [200000, 400000], 'w500k: 400 kb at 200 kb bins (snapped to a multiple of the bin)'),
                                (100000, [200000, 500000], 'w500k: computed beside')):
        plan = boundary_windows(tmp_path / str(size), size)
        values = rows_of(plan)['windows']['value']
        assert values == windows and all(not v % size for v in values)
        companion = readings_of(plan)['boundary_count_change', 'window']['companions'][0]
        assert companion['computed'] is True
        assert said in plan_page(plan)


def test_a_boundary_call_that_gives_its_own_window_keeps_it_and_is_refused_when_it_is_off_the_grid(tmp_path, equal_depth):
    plan = boundary_windows(tmp_path / 'a', 40000, window=[200000, 480000])
    assert rows_of(plan)['windows']['value'] == [200000, 480000]
    assert readings_of(plan)['boundary_count_change', 'window']['companions'][0]['why_not'] == 'pinned by caller'
    (tmp_path / 'b').mkdir()
    ws = toy_workspace(tmp_path / 'b', more_resolutions)
    refused = ws.compose(['boundary_count_change'], plan_only=True, params={**CHROMS, 'bin_size': 40000, 'window': [200000, 500000]})
    assert refused['status'] != 'completed'
