"""Two class lints over every measure of the shipped core set (4b lane A, classes of A1 and A2).

Two schools (A1; also lane C): a measure whose `source` names a second school computes one reading and cites another. Signals:
(a) `source.differs` (the paper's pipeline differs from what is computed), (b) `source.tool` names tools of two toolchains
(cooltools-family and Juicer-family, coolpup, HOMER, HiCExplorer: the same reading computed one way or the other). The measure then
declares a `readings` axis of kind school for the other school, or carries `one_school:` with the reason it computes one (the data's format
chooses the recipe, the other school is another measure, the difference is stated in `bias`). Measures of the compartment and loop
families all satisfy this; the other families are listed in OPEN_SCHOOL and the list only shrinks.

Scaling (A2): a measure whose unit is a contact value (balanced or raw contacts, not a ratio to an expected, a fraction or a
count of features) compares values across conditions that differ in depth and in total contacts. It declares a scaling reading
(a `readings` axis with a scaled option, or a unit that is per million / scaled to a total) or `one_scale:` with the reason. The
loop-anchor family satisfies it (contact_scale); the others are in OPEN_SCALE and the list only shrinks.
"""
import re

import yaml

from tests.helpers.library_tree import REPO

CORE = REPO / 'sets' / 'core'
FAMILY = {'cooltools': 'cooltools', 'custardpy': 'juicer', 'juicer': 'juicer', 'hiccups': 'juicer', 'arrowhead': 'juicer',
          'coolpup': 'coolpup', 'homer': 'homer', 'hicexplorer': 'hicexplorer', 'genova': 'genova'}


def measures():
    out = {}
    for path in sorted((CORE / 'measures').glob('*.yaml')):
        data = yaml.safe_load(path.read_text())
        if isinstance(data, dict) and data.get('kind') == 'measure':
            out[data['measure']] = data
    return out


def school_signals(measure):
    source = measure.get('source')
    if not isinstance(source, dict):
        return []
    out = ['source.differs'] if source.get('differs') else []
    text = str(source.get('tool', '')).lower()
    families = {family for name, family in FAMILY.items() if name in text}
    if len(families) >= 2:
        out.append('tools:' + '+'.join(sorted(families)))
    return out


def declares_other_school(measure):
    axes = (measure.get('readings') or {}).values()
    return any(axis.get('kind') == 'school' for axis in axes) or bool(measure.get('one_school'))


COMPARTMENT_OR_LOOP = re.compile(r'^(compartment|e1_|pc1_|expression_|signal_by_compartment|reference_pc1|loop_|reference_loops|registered_loop)')

# measures outside the compartment and loop families that name a second school and declare nothing (4b lane A, listed, not fixed; boundary_per_boundary_change left the list when lane C declared its threshold_rule axis)
OPEN_SCHOOL = {
    'contact_map_ratio', 'domain_rescaled_pileup', 'interval_class_contacts', 'map_resolution',
    'site_insulation', 'site_stripe_profile', 'virtual_4c_profile',
}


def test_a_measure_that_names_a_second_school_declares_an_axis_or_says_why_it_computes_one():
    open_ = {name for name, m in measures().items() if school_signals(m) and not declares_other_school(m)}
    in_scope = {n for n in open_ if COMPARTMENT_OR_LOOP.match(n)}
    assert not in_scope, f'compartment and loop measures that name a second school with no readings axis and no one_school reason: {sorted(in_scope)}'
    assert open_ - OPEN_SCHOOL == set(), f'new measures naming a second school with no axis and no one_school: {sorted(open_ - OPEN_SCHOOL)}'
    assert OPEN_SCHOOL - open_ == set(), f'listed but now declared (remove from OPEN_SCHOOL): {sorted(OPEN_SCHOOL - open_)}'


def test_one_school_is_a_stated_reason():
    for name, m in measures().items():
        if 'one_school' in m:
            assert isinstance(m['one_school'], str) and len(m['one_school'].split()) >= 12, f'{name}: one_school says why, in a sentence'


CONTACT_VALUE = re.compile(r'^\s*(contacts|raw contacts|balanced mean contact)\b', re.I)
SCALED = re.compile(r'per million|scaled|normali[sz]ed to', re.I)


def contact_value_without_scaling(measure):
    unit = ' '.join(str(measure.get('unit', '')).split())
    if not CONTACT_VALUE.match(unit) and 'balanced mean contact' not in unit:
        return False
    axes = measure.get('readings') or {}
    scaled_axis = any(re.search('scale', name) for name in axes)
    return not (SCALED.search(unit) or scaled_axis or measure.get('one_scale'))


OPEN_SCALE = {'cis_trans_probability', 'contact_map', 'decay_curve', 'virtual_4c_profile'}   # cis_trans_probability: raw contacts per bp^2, a density, not a scaling


def test_a_contact_value_unit_compared_across_conditions_declares_a_scaling_reading_or_says_why_not():
    open_ = {name for name, m in measures().items() if contact_value_without_scaling(m)}
    assert open_ - OPEN_SCALE == set(), f'new measures reporting a contact value with no scaling reading: {sorted(open_ - OPEN_SCALE)}'
    assert OPEN_SCALE - open_ == set(), f'listed but now declared (remove from OPEN_SCALE): {sorted(OPEN_SCALE - open_)}'
    for name, m in measures().items():
        if 'one_scale' in m:
            assert isinstance(m['one_scale'], str) and len(m['one_scale'].split()) >= 12, f'{name}: one_scale says why, in a sentence'
