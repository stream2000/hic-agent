"""F1 item 2 (Q12 If r1, r2): composing one part never clears or changes another part's settings. The RNA integration added to a
Hi-C plan gave each family its own reference_condition (boundary_, integration_ ...) and none under the plain name, the `design`
rule read the plain name, found no reference and made no comparison: the pairing the caller declared (paired_controls) came out
as comparison_design {comparisons: []} (unpaired tests). The rule now reads the family names when the plain one is not bound.

Class check: every parameter the caller set on one part keeps its value and its `caller` origin when a part of another family is
added, for every part of the pair; and the comparison design of the added plan equals that of the plan without the part."""
import json
from pathlib import Path

import pytest

from hicagent.dataset import Dataset  # noqa: F401  (the registry the rule reads is the toy workspace's)
from hicagent.planner import rules
from tests.helpers.engine import shipped_rules, toy_workspace

CHROMS = {'chroms': ['chrA'], 'boundary_chroms': ['chrA']}
PAIRED = {'T1': ['C1'], 'T2': ['C2']}
CALLER = {'paired_controls': PAIRED, 'comparison_test': 'rank_sum_samples', 'bin_size': 50000}
PARTS = ['boundary_insulation_change', 'decay_ratio', 'expression_change_by_compartment_switch']


@pytest.fixture(scope='module')
def ws(tmp_path_factory):
    return toy_workspace(tmp_path_factory.mktemp('keeps'))


def params_of(plan):
    return {p['name']: p for p in plan['how']['params']}


def compose(ws, parts):
    plan = ws.compose(parts, plan_only=True, params={**CHROMS, **CALLER})
    assert plan.get('how'), plan.get('errors')
    return plan


def design_of(plan):
    return params_of(plan)['comparison_design']['value']


def test_the_design_rule_reads_the_family_reference_when_the_plain_name_is_not_bound(ws):
    from types import SimpleNamespace
    library = SimpleNamespace(rules=shipped_rules())
    base = {'conditions': ['Treatment'], 'paired_controls': PAIRED}
    plain = rules.apply_design(library, ws.dataset, {**base, 'reference_condition': 'Control'})
    renamed = rules.apply_design(library, ws.dataset, {**base, 'boundary_reference_condition': 'Control',
                                                       'integration_reference_condition': 'Control'})
    assert plain['comparisons'][0]['design'] == 'paired' and renamed == plain
    assert rules.apply_design(library, ws.dataset, base) == {'comparisons': []}          # no reference named at all: nothing to compare


def test_adding_the_rna_integration_keeps_the_pairing_of_the_hic_part(ws):
    alone = design_of(compose(ws, ['boundary_insulation_change']))
    both = design_of(compose(ws, ['boundary_insulation_change', 'expression_change_by_compartment_switch']))
    assert alone['comparisons'][0]['design'] == 'paired' and both == alone


def held(plans, name):
    """The caller's rows of `name` in a plan: the plain name, or the per-family names a composition gives a parameter the families share
    (bin_size is boundary_bin_size, decay_bin_size ...); the composition renames, it must not lose or change the value."""
    return {n: p for n, p in plans.items() if (n == name or n.endswith('_' + name)) and p.get('from') == 'caller'}


@pytest.mark.parametrize('kept', PARTS)
def test_a_parameter_the_caller_set_survives_adding_a_part_of_another_family(ws, kept):
    """Class: every parameter with origin `caller` in the plan of one part, for each part, keeps its value and its origin in the plan
    with a part of another family added (under its own name or the per-family names of a shared one)."""
    alone = {n: p for n, p in params_of(compose(ws, [kept])).items() if p.get('from') == 'caller'}
    assert alone and ('paired_controls' in alone or kept == 'expression_change_by_compartment_switch')    # the RNA part alone reads no pairing
    for added in PARTS:
        if added == kept:
            continue
        both = params_of(compose(ws, [kept, added]))
        for name, row in alone.items():
            now = held(both, name)
            assert now, (kept, added, name)
            assert all(json.dumps(p['value'], sort_keys=True) == json.dumps(row['value'], sort_keys=True) for p in now.values()), (kept, added, name)
