"""A parameter a measure declares as a runtime slot is a parameter its pipeline accepts.

Milestone K9 (2026-11-20): composing the compartment contact classes with the domain measures refused
`registered_boundary_source` ("not a parameter of this pipeline") although adjacent_domain_contacts and domain_score
declare it as a runtime slot, because their family fragment did not pass it on. The compose generator is the same one
the engine uses for the declared parameters of a composed call, so the check needs no data: for each strict measure of
every shipped set (core alone, and core plus the lab set, whose measures compose with core's), composed alone, with every other measure of its family, and in the milestone's mixed group, every
runtime slot the measure declares (selection parameters and dotted operator keys left out, as the schema does) must be
in the parameters the composed pipeline declares, under the key itself, its list form or its family's scale name.
"""
import importlib.util
from types import SimpleNamespace

import pytest

from hicagent import measure_schema as ms
from hicagent.planner.compose.consts import NO_FAMILY
from tests.helpers.library_tree import library_tree

SETS = {'core': (), 'core+lab': ('lab',)}     # every shipped set: core alone must stand by itself, the lab set adds its own measures


@pytest.fixture(scope='module', params=sorted(SETS))
def tree(request):
    return library_tree(SETS[request.param])


@pytest.fixture(scope='module')
def render(tree):
    from hicagent.library import load
    from hicagent.planner.compose import Composer
    return Composer(load(tree))


@pytest.fixture(scope='module')
def registry(render):
    return render.registry()


@pytest.fixture(scope='module')
def concepts(tree):
    return ms._concepts(tree)


def runtime_slots(tree, registry, concepts, name):
    """{declared key: the template parameter names it stands for} of a strict measure's runtime slots."""
    measure = registry[name]
    out = {}
    for key, entry in (ms.declared(measure) or {}).items():
        if '.' in key or entry.get('level', ms.SLOT) != ms.SLOT or ms.is_selection(key, concepts):
            continue
        # the names the engine accepts for it: the template name, the scale name, and each with its group's prefix (a measure that
        # reads a reference from another family runs beside it, and the clash renames the two bin sizes <family>_bin_size)
        out[key] = ms.parameter_names(tree, measure, key, concepts)
    return out


# A slot declared only so the family has a resolution scale while no step of its pipeline reads it (4b SUBC: the class intervals are
# read at their own coordinates). The composed query lists only what a step reads, so a call that names bin_size is refused as
# "not a parameter of this pipeline"; dropping the declaration (and the family's `bin_size: follows` and scale) stops the measure from
# composing by name, so it stays, allowlisted. Open for the SUBC owner: a way for a family to carry a resolution no step reads.
UNUSED_SLOTS = {('subcompartment_profile', 'bin_size'): 'the class intervals are read as they are; no step reads the resolution'}


def not_accepted(tree, render, registry, concepts, group):
    """[(measure, declared key)] whose runtime slot the composed pipeline of the group does not declare."""
    out = render.compose({'name': 'slots-check', 'question': 'slots-check', 'measures': group})
    assert not out.get('problems'), out.get('problems')
    declared = set(out['query'].get('parameters') or {}) | set(out['query'].get('parameter_aliases') or {})
    return [(m, key) for m in group for key, names in runtime_slots(tree, registry, concepts, m).items()
            if not declared & set(names) and (m, key) not in UNUSED_SLOTS]


def strict_measures(render, registry):
    """The strict measures a call can name; one without a family (same_depth: the equal-depth definition the families
    read) is not composable by name."""
    return sorted(n for n, m in registry.items() if ms.declared(m) is not None and render._family_of_measure(n, registry) != NO_FAMILY)


def test_every_strict_measure_composed_alone_accepts_its_runtime_slots(tree, render, registry, concepts):
    missing = []
    for name in strict_measures(render, registry):
        missing += not_accepted(tree, render, registry, concepts, [name])
    assert not missing, f'runtime slots a composed pipeline refuses: {missing}'


def families(render, registry):
    out = {}
    for name in registry:
        out.setdefault(render._family_of_measure(name, registry), []).append(name)
    return {f: sorted(names) for f, names in out.items() if f != NO_FAMILY}


def test_every_family_composed_whole_accepts_the_runtime_slots_of_its_strict_measures(tree, render, registry, concepts):
    missing = []
    for family, names in families(render, registry).items():
        if any(ms.declared(registry[n]) is not None for n in names):
            missing += [(family, *m) for m in not_accepted(tree, render, registry, concepts, names)]
    assert not missing, f'runtime slots a composed family pipeline refuses: {missing}'


def test_the_milestone_group_of_contact_classes_and_domain_measures_accepts_the_registered_boundary_source(tree, render, registry, concepts):
    group = ['compartment_contact_classes', 'adjacent_domain_contacts', 'domain_strength', 'domain_score']
    assert not not_accepted(tree, render, registry, concepts, group)
    parameters = render.compose({'name': 'k9', 'question': 'k9', 'measures': group})['query']['parameters']
    assert {'registered_boundary_source', 'registered_sample_boundaries'} <= set(parameters)


def test_map_equal_depth_is_a_list_switch_like_the_other_switches(render):
    """R2 (milestone 2026-11-20): map_equal_depth was a bool, so the switch form ['enabled'] every other switch takes was refused."""
    for measures in (['contact_map'], ['contact_map_ratio'], ['contact_correlation_map']):
        parameter = render.compose({'name': 'r2', 'question': 'r2', 'measures': measures})['query']['parameters']['map_equal_depth']
        assert parameter['type'] == 'list[string]' and parameter['default'] == ['enabled'], measures


# ---- the scale a measure's bin_size stands for (measure_schema.scale_of) ----

FULL = library_tree(('lab',))


def strict_with_bin_size():
    registry = ms.registry(FULL)
    return sorted(n for n, m in registry.items() if 'bin_size' in (ms.declared(m) or {}))


def test_scale_of_resolves_the_scale_of_every_strict_measure_that_declares_a_bin_size():
    """A measure that sits beside a family (insulation_recovery) or feeds one (reference_loops, reference_pc1) names the
    family's scale in the template as the measure's own bin_size does: the level of the measure's bin_size has to reach it."""
    registry = ms.registry(FULL)
    missing = [n for n in strict_with_bin_size() if not ms.scale_of(FULL, registry[n])]
    assert not missing, f'no scale found for the bin_size of {missing}'


@pytest.mark.parametrize('measure,template_scale,query', [
    ('insulation_recovery', 'boundary_bin_size', 'structure-change-recovery'),     # beside the boundary family
    ('reference_pc1', 'compartment_bin_size', 'structure-change-recovery'),         # feeds the compartment family
    ('reference_loops', 'loop_bin_size', 'structure-change-recovery'),              # feeds the loop family
])
def test_a_locked_bin_size_of_a_beside_or_feeding_measure_reaches_the_template_scale(monkeypatch, measure, template_scale, query):
    """A wrong level must not be reachable: were the bin size of these measures locked, the template's own scale name
    (boundary_bin_size ...) would be locked too, not settable by a call."""
    import copy
    import yaml
    registry = copy.deepcopy(ms.registry(FULL))
    registry[measure]['parameters']['bin_size']['level'] = 'locked'
    monkeypatch.setattr(ms, 'registry', lambda root: registry)
    q = yaml.safe_load((FULL / 'queries' / query / 'query.yaml').read_text())
    assert measure in {e['measure'] for e in q['measures']} | set(q.get('measure_outputs') or {}), (measure, query)
    levels = ms.parameter_levels(SimpleNamespace(root=FULL), q)
    assert levels[template_scale][0] == 'locked', {k: v[0] for k, v in levels.items() if 'bin_size' in k}
