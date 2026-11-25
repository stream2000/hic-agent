"""A measure that has an equal-depth reading declares itself depth-sensitive, so the depth rule suggests the draws for a plan
that has no other depth-sensitive measure (EC-ly0: insulation_differential beside TADCompare got no boundary_depth_seeds
suggestion; its own text said "computed at full depth only" against its depth_dependence and its equal-depth card line)."""
import json
import re

import yaml

from hicagent import depth_rule
from tests.core.engine.test_readings_rule import CHROMS
from tests.helpers.engine import toy_workspace
from tests.helpers.library_tree import REPO

PARAMS = {**CHROMS, 'bin_size': 50000}
SEED_SWITCH = 'boundary_depth_seeds'


def _measures():
    for path in sorted((REPO / 'sets').glob('*/measures/*.yaml')):
        yield path, yaml.safe_load(path.read_text())


def test_a_measure_with_a_depth_dependence_or_text_on_its_equal_depth_draws_declares_depth_sensitive():
    """The summary's depth_dependence compares the full-depth count with the equal-depth draws, and a limit that says "when the
    equal-depth draws exist" speaks of draws the measure has: either needs depth_sensitive.sensitive: true (the rule that suggests
    the draws reads only that). A depth-sensitive measure does not also say it is computed at full depth only."""
    wrong = []
    for path, m in _measures():
        sensitive = bool((m.get('depth_sensitive') or {}).get('sensitive'))
        rows = ((m.get('summary') or {}).get('rows') or [])
        text = json.dumps({k: v for k, v in m.items() if k not in ('depth_sensitive', 'summary')})
        depends = any(isinstance(r, dict) and 'depth_dependence' in r for r in rows)
        speaks = bool(re.search(r'when the equal-depth draws exist|the equal-depth draws exist', text))
        if (depends or speaks) and not sensitive:
            wrong.append(f'{path.name}: declares depth_dependence or speaks of its equal-depth draws but is not depth_sensitive')
        if sensitive and re.search(r'[Cc]omputed at full depth only', text):
            wrong.append(f'{path.name}: depth_sensitive, yet says it is computed at full depth only')
        if depends and m.get('verdict') == 'none' and not (m.get('depth_sensitive') or {}).get('compares_depths'):
            wrong.append(f'{path.name}: no verdict and a depth_dependence: declare depth_sensitive.compares_depths: true')
        if sensitive:
            d = m['depth_sensitive']
            if not (d.get('basis') and d.get('source')):
                wrong.append(f'{path.name}: depth_sensitive needs its basis and its source')
    assert not wrong, '\n'.join(wrong)


def _plan(ws, measures):
    result = ws.compose(measures, plan_only=True, params=PARAMS)
    assert result['status'] == 'completed', result.get('errors') or result.get('needs')
    return result


def test_a_plan_whose_only_boundary_measures_are_insulation_differential_and_tadcompare_suggests_the_boundary_draws(tmp_path, monkeypatch):
    ws = toy_workspace(tmp_path)
    depths = dict.fromkeys(['C1', 'C2', 'T1', 'T2'], 100)
    monkeypatch.setattr(depth_rule, 'cis_contacts', lambda dataset, store, samples, bin_size, chroms, bases: {s: depths[s] for s in samples})
    depths.update(T1=300, T2=300)                                     # the treated maps are three times deeper
    for measures in (['insulation_differential'], ['tadcompare_boundary_classes', 'insulation_differential']):
        plan = _plan(ws, measures)
        hints = [row for row in plan['how']['hints'] if row['switch'] == SEED_SWITCH]
        assert len(hints) == 1, (measures, [row['switch'] for row in plan['how']['hints']])
        assert plan['depth_plan'][SEED_SWITCH]['measures']['insulation_differential']['sensitive'], measures
        assert 'insulation_differential' in json.dumps(hints[0]) + json.dumps(plan['depth_plan'][SEED_SWITCH]['measures'])
        opted_in = _plan(ws, measures) if False else ws.compose(measures, plan_only=True, params={**PARAMS, SEED_SWITCH: hints[0]['value']})
        assert opted_in['status'] == 'completed'
        assert opted_in['depth_reads']['insulation_differential']['branch'] == 'depth'


def test_a_plan_of_boundary_consensus_retention_alone_suggests_the_boundary_draws(tmp_path, monkeypatch):
    """EC-ly2 Q06: boundary_consensus_retention composed alone got no boundary_depth_seeds suggestion, its consensus sets being
    made of called boundaries. Cross-condition depth ratio (3) above the replicate ratio (1)."""
    ws = toy_workspace(tmp_path)
    depths = dict.fromkeys(['C1', 'C2', 'T1', 'T2'], 100)
    monkeypatch.setattr(depth_rule, 'cis_contacts', lambda dataset, store, samples, bin_size, chroms, bases: {s: depths[s] for s in samples})
    depths.update(T1=300, T2=300)
    plan = _plan(ws, ['boundary_consensus_retention'])
    hints = [row for row in plan['how']['hints'] if row['switch'] == SEED_SWITCH]
    assert len(hints) == 1, [row['switch'] for row in plan['how']['hints']]
    assert plan['depth_plan'][SEED_SWITCH]['measures']['boundary_consensus_retention']['sensitive']


# the operators that call features on each map; a measure made of them reads calls whose number follows depth
CALLERS = {'call_boundaries', 'call_domains', 'call_loops', 'dihmm_domains', 'arrowhead_domains', 'hiccups_loops', 'tadcompare_boundaries',
           'reference-boundary-calls', 'reference-loops'}
# measures that call or read calls and are not declared depth-sensitive on purpose: name -> why
NOT_DECLARED = {
    'loop_count_change': 'the count is defined at equal depth (equal_depth_definition): a measure computed at equal depth by definition is not also in the comparison rule',
    'reference_loops': 'one set of loop positions called on the pooled control map, the positions at which other measures read every sample: a reference set, no per-map count to compare',
    'dihmm_domains': 'a descriptive count of domains per sample from the count_features family, which has no same-depth branch (no depth_seeds parameter, so a depth_sensitive declaration breaks its wiring); its number follows the depth of the map',
    'arrowhead_domain_count': 'a descriptive count of Arrowhead domains per sample from the count_features family, which has no same-depth branch (no depth_seeds parameter, so a depth_sensitive declaration breaks its wiring); its number follows the depth of the map',
    'loop_anchor_networks': 'reads the reference loop set (graph of anchors); no per-map call',
    'tadcompare_boundary_classes': 'TADCompare scores the pair of merged maps and classes its own boundaries; its depth effect is not measured in the library (the equal-depth branch exists for insulation_differential only)',
    'boundary_peak_fraction': 'splits the control boundaries by whether each treated replicate calls them; it reads the calls of the boundary family at full depth and has no equal-depth reading of its own',
    'boundary_transition_relation': 'full depth only by its own definition (the two families downsample each on its own scale)',
    'compartment_boundary_sharpness': 'reads the reference loop set to find compartment boundaries; no per-map call count',
    'domain_per_domain_change': 'fixed domains from the pooled reference, contact O/E per domain: no per-map call number (same reasoning as domain_score, declared not sensitive)',
    'loop_anchor_peak_fraction': 'one control replicate against one treated replicate: shares of loops by peak overlap at full depth, no equal-depth reading',
    'registered_loop_count': 'counts the annotations registered with the dataset, nothing is called',
    'registered_tad_count': 'counts the annotations registered with the dataset, nothing is called',
    'loop_strength_by_anchor_peaks': 'strength on fixed loops grouped by peak overlap; no per-map call',
}


def test_a_measure_made_of_called_features_declares_depth_sensitive_or_is_listed_with_its_reason():
    """EC-ly2 Q06: boundary_consensus_retention, dihmm_domains, arrowhead_domain_count and loop_count_change read the calls of
    a caller on each map and said nothing about depth. A measure whose depends names a calling operator declares depth_sensitive
    (true or false, each with its basis and source) or is in NOT_DECLARED with the reason."""
    wrong = []
    for path, m in _measures():
        calls = CALLERS & set(m.get('depends') or [])
        if not calls or m.get('depth_sensitive'):
            continue
        if path.stem not in NOT_DECLARED:
            wrong.append(f'{path.name}: reads calls ({", ".join(sorted(calls))}) and declares no depth_sensitive; declare it or list it in NOT_DECLARED with a reason')
    names = {p.stem for p, _ in _measures()}
    wrong += [f'NOT_DECLARED lists {n}, which is not a measure' for n in NOT_DECLARED if n not in names]
    wrong += [f'NOT_DECLARED lists {n}, which declares depth_sensitive already' for p, m in _measures()
              for n in [p.stem] if n in NOT_DECLARED and m.get('depth_sensitive')]
    assert not wrong, '\n'.join(wrong)
