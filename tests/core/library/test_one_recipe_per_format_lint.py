"""Class lint (4b lane N4, class "the method depends on the input format"): no recipe parameter of the library takes its default
from the matrix format of the samples.

The shipped compartment recipe once chose its method by the format the selected samples were read from: cooltools on a cooler,
CustardPy's PC1-only on a .hic (`compartment_method`, rule `dataset.matrix_format_choice`; for the pooled control, rule
`reference_e1_method`). The same biology then went through two recipes by the file it happened to be registered in (Q13's own
reading: 0.77 on the .hic main branch against 3.40 on the equal-depth cooler draws). A `.hic` now goes through the converted cooler
with its stored vector, so one recipe serves every format and the method's default is a plain value.

The lint walks every parameter spec of every measure, fragment and query of the core and lab sets. A parameter whose default
follows the matrix format (`default_from` naming a rule that reads the format of the samples' matrices) is a violation when what it
maps to is a method of an operator (a recipe). The one other user of the rule picks a weight column (`subcompartment_weight`:
Rao 2014's genome-wide KR on a .hic, the ICE weight on a cooler), a normalization of one reading and not a recipe; it is the
listed non-member below.
"""
import functools

import yaml

from tests.helpers.engine import shipped_rules
from tests.helpers.library import shipped
from tests.helpers.library_tree import REPO

SETS = [REPO / 'sets' / name for name in ('core', 'lab')]
# parameters that follow the matrix format and are not a recipe: name -> why
NOT_A_RECIPE = {
    'subcompartment_weight': 'a weight column (Rao 2014 Extended Procedures II.b.4/V.a.2: genome-wide KR of the .hic, the ICE weight of a cooler), one normalization of one reading',
}


@functools.cache
def format_rules():
    """The rules whose answer reads the format of the selected samples' matrices (their declared facts or inputs)."""
    found = set()
    for name, rule in shipped_rules().items():
        reads = rule.get('reads') or {}
        if 'matrix.format_at_bin_size' in (reads.get('facts') or []) or 'reference_matrix_formats' in (reads.get('inputs') or []):
            found.add(name)
    return found


@functools.cache
def method_names():
    return {name for operator in shipped().operators.values() for name in (operator.methods or {})}


def mapped_values(origin):
    """The values a `<rule>:<bin parameter>:<format>=<value>,...` origin maps the formats to."""
    parts = origin.split(':', 2)
    return {pair.split('=', 1)[1] for pair in (parts[2] if len(parts) > 2 else '').split(',') if '=' in pair}


def violation(name, spec):
    """Why this parameter spec is a recipe that follows the format of the matrices, or None."""
    origin = spec.get('default_from') if isinstance(spec, dict) else None
    if not isinstance(origin, str) or name in NOT_A_RECIPE:
        return None
    rule = origin.split(':', 1)[0]
    if rule not in format_rules():
        return None
    values = mapped_values(origin)
    if rule == 'dataset.matrix_format_choice' and not values & method_names():
        return None                       # chooses something that is not a method (a weight column, a normalization)
    return f'{name}: default_from {origin!r} follows the matrix format ({rule})'


def parameter_specs():
    for root in SETS:
        for kind in ('measures', 'fragments', 'queries'):
            pattern = f'{kind}/*.yaml' if kind == 'measures' else f'{kind}/*/*.yaml'
            for path in sorted(root.glob(pattern)):
                data = yaml.safe_load(path.read_text())
                if not isinstance(data, dict):
                    continue
                for name, spec in (data.get('parameters') or {}).items():
                    yield path.relative_to(REPO), name, spec


def test_the_lint_walks_the_compartment_parameters_and_the_one_other_user_of_the_rule():
    names = {name for _, name, _ in parameter_specs()}
    assert {'compartment_method', 'reference_e1_method', 'subcompartment_weight'} <= names
    assert 'dataset.matrix_format_choice' in format_rules()
    assert {'cooltools', 'custardpy_juicer'} <= method_names()
    # the listed non-member really follows the format, or it would not need a listing
    specs = [s for _, n, s in parameter_specs() if n == 'subcompartment_weight' and 'default_from' in s]
    assert specs and all(s['default_from'].startswith('dataset.matrix_format_choice:') for s in specs)
    assert not any(mapped_values(s['default_from']) & method_names() for s in specs)


def test_no_recipe_parameter_takes_its_default_from_the_matrix_format():
    found = [f'{path}: {why}' for path, name, spec in parameter_specs() if (why := violation(name, spec))]
    assert not found, ('a recipe whose method follows the input format runs two recipes on one biology; read a .hic through the '
                       'converted cooler and give the method a plain default: ' + '; '.join(found))


def test_the_lint_fails_on_the_binding_it_replaced():
    before = {'type': 'string', 'default_from': 'dataset.matrix_format_choice:bin_size:mcool=cooltools,juicer_dense=custardpy_juicer,'
                                                'hic=custardpy_juicer,mixed=cooltools'}
    assert violation('compartment_method', before)
    assert violation('compartment_method', {'type': 'string', 'default': 'cooltools'}) is None
    assert violation('subcompartment_weight', {'default_from': 'dataset.matrix_format_choice:bin_size:mcool=weight,hic=juicer_gw_kr_mult'}) is None
    # an unlisted parameter that maps formats to weight columns is not a recipe either
    assert violation('weight_of_something', {'default_from': 'dataset.matrix_format_choice:bin_size:mcool=weight,hic=juicer_kr_mult'}) is None


def test_the_reference_e1_rule_is_gone_and_a_dead_rule_input_with_it():
    assert 'reference_e1_method' not in shipped_rules()
    assert not [n for n, r in shipped_rules().items() if 'reference_matrix_formats' in ((r.get('reads') or {}).get('inputs') or [])]
