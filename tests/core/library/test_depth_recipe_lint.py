"""Class lint (4b lane A, class "a step and its equal-depth copy compute the same reading with different methods"; N4 narrowed it).

A parameter that names a recipe reading the native Juicer file (`compartment_method=custardpy_juicer`: CustardPy's PC1 on a .hic or
dense matrix) cannot be kept on the equal-depth branch: the draws are coolers, so the copy runs the other recipe (cooltools, the best
of three eigenvectors against the first PC as it is) and differs from its main step by design, strongly. Such a measure says so as a
limit, under the value that causes it, so a difference between the full-depth and the equal-depth reading of the same E1 is not read
as a depth effect. Since N4 the default is cooltools for every input format (a .hic goes through the converted cooler), so the limit
holds only where the call names the native recipe; the lint still requires it there.

The lint: every measure that is depth_sensitive and exposes such a parameter (one of whose `alternatives` is a native-file method
of an operator, read from the operator's own `matrix_formats`, not from a name) in a per-sample step has a `limits` entry whose
`when` names the parameter and whose text says what the equal-depth copy uses. A step behind a `when` on a list parameter the
measure does not expose is not reached by that measure and is skipped.
"""
import functools

import yaml

from tests.helpers.library_tree import REPO

CORE = REPO / 'sets' / 'core'
NATIVE_FORMATS = {'juicer_hic', 'juicer_dense'}


@functools.cache
def native_methods():
    """The methods of the shipped operators that read a native Juicer file (their `matrix_formats` name one): a draw cannot be read by them."""
    from tests.helpers.library import shipped
    return {name for operator in shipped().operators.values() for name, method in (operator.methods or {}).items()
            if NATIVE_FORMATS & set(method.spec.get('matrix_formats') or [])}


def refs(value):
    if isinstance(value, str):
        return {value[1:]} if value.startswith('$') else set()
    if isinstance(value, dict):
        return set().union(*(refs(v) for v in value.values())) if value else set()
    if isinstance(value, list):
        return set().union(*(refs(v) for v in value)) if value else set()
    return set()


@functools.cache
def fragments():
    return {f['name']: f for f in (yaml.safe_load(p.read_text()) for p in sorted((CORE / 'fragments').glob('*/fragment.yaml')))}


def exposed(measure):
    names = set(measure.get('parameters') or {})
    for axis in (measure.get('readings') or {}).values():
        for option in axis.get('options') or []:
            names |= set(option.get('sets') or {})
    return names


@functools.cache
def members():
    """[(measure, parameter, step id)]: a depth-sensitive measure reading a native-recipe parameter in a per-sample step."""
    found = []
    for path in sorted((CORE / 'measures').glob('*.yaml')):
        measure = yaml.safe_load(path.read_text())
        if not isinstance(measure, dict) or not measure.get('depth_sensitive'):
            continue
        following = {n for n, spec in (measure.get('parameters') or {}).items()
                     if isinstance(spec, dict) and native_methods() & {a.get('value') for a in spec.get('alternatives') or []
                                                                       if isinstance(a, dict) and isinstance(a.get('value'), str)}}
        if not following:
            continue
        names = {measure.get('fragment')} | {s.get('fragment') for s in measure.get('secondary_outputs') or [] if isinstance(s, dict)}
        for name in sorted(n for n in names if n in fragments()):
            for step in fragments()[name].get('steps') or []:
                if not isinstance(step, dict) or not step.get('for_each'):
                    continue
                if 'saddle_groupings' in refs(step.get('when')) and 'saddle_groupings' not in exposed(measure):
                    continue                  # the own-E1 step: reached only by a measure that exposes the grouping
                for parameter in sorted(following & refs(step.get('params'))):
                    found.append((measure['measure'], parameter, step['id']))
    return found, {m['measure']: m for m in (yaml.safe_load(p.read_text()) for p in sorted((CORE / 'measures').glob('*.yaml')))
                   if isinstance(m, dict) and m.get('measure')}


def test_the_lint_finds_the_measures_it_should():
    found, _ = members()
    assert 'custardpy_juicer' in native_methods()
    assert {m for m, _, _ in found} >= {'compartment_strength', 'compartment_switching', 'pc1_correlation'}


def test_a_measure_whose_per_sample_recipe_changes_on_the_equal_depth_branch_says_so_as_a_limit():
    found, measures = members()
    missing = []
    for name, parameter, step in found:
        said = [x for x in measures[name].get('limits') or []
                if isinstance(x.get('when'), dict) and parameter in x['when'] and 'equal depth' in x.get('text', '')]
        if not said:
            missing.append(f'{name}: {step} reads {parameter}')
    assert not missing, ('the equal-depth copy of a per-sample step reads a different recipe than its main step; the measure says so '
                         'in a limit with `when: {<parameter>: <value>}` and the words "equal depth": ' + '; '.join(missing))
