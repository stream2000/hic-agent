"""E1-class lint (static): a parameter whose default is null, that has no dataset rule (`dataset_key` / `default_from`), must
not reach an operator parameter, or an include's parameter, whose type excludes null. E1 was one such: integration-family's
`reference_condition` (default null) feeding expression-change-by-switch's `reference_condition: {type: condition}`, so a
dataset with a control still ran into "wrong parameter type" when the name was renamed beside another family.

Every hit is printed. The hits of the core set at the time of writing are listed in HITS and the test is strict-xfail: a hit
nobody decided on, or one that is fixed, changes the result."""
from pathlib import Path

import pytest
import yaml

from tests.helpers.library_tree import REPO

CORE = REPO / 'sets' / 'core'


def _load(path):
    return yaml.safe_load(Path(path).read_text()) or {}


def _kinds(spec):
    kind = spec.get('type') if isinstance(spec, dict) else None
    return kind if isinstance(kind, list) else [kind]


def excludes_null(spec):
    """Whether a parameter spec's type cannot take null (a declared type without `null`)."""
    kinds = _kinds(spec)
    return kinds != [None] and 'null' not in kinds and 'any' not in kinds


def null_default_without_rule(spec):
    return (isinstance(spec, dict) and 'default' in spec and spec['default'] is None
            and 'dataset_key' not in spec and 'default_from' not in spec)


def operators(root):
    out = {}
    for path in sorted((root / 'operators').glob('*.yaml')):
        for name, spec in (_load(path).get('operators') or {}).items():
            out[name] = spec.get('params') or {}
    return out


def fragments(root):
    return {path.parent.name: _load(path) for path in sorted((root / 'fragments').glob('*/fragment.yaml'))}


def walk(steps):
    for step in steps or []:
        yield step
        yield from walk(step.get('steps'))


def reaches(name, param, frags, ops, seen=()):
    """The places a fragment's parameter is passed on whole (`k: $param`) to a parameter whose type excludes null:
    ['operator.param', 'fragment.param'], following the parameter through the includes that take null."""
    out = []
    if (name, param) in seen:
        return out
    for step in walk((frags.get(name) or {}).get('steps')):
        for key, value in (step.get('params') or {}).items():
            if value != '$' + param:
                continue
            if step.get('operator'):
                spec = (ops.get(step['operator']) or {}).get(key)
                if spec is not None and excludes_null(spec):
                    out.append(f"{step['operator']}.{key}")
            elif isinstance(step.get('include'), str) and step['include'] in frags:
                child = step['include']
                spec = (frags[child].get('parameters') or {}).get(key)
                if spec is None:
                    continue
                if excludes_null(spec):
                    out.append(f'{child}.{key}')
                else:
                    out += reaches(child, key, frags, ops, (*seen, (name, param)))
    return out


def hits(root=CORE):
    """[(where, parameter, what it reaches)] over every fragment and every measure of the set."""
    frags, ops = fragments(root), operators(root)
    found = []
    for name, fragment in frags.items():
        for param, spec in (fragment.get('parameters') or {}).items():
            if null_default_without_rule(spec):
                found += [(f'fragment {name}', param, sink) for sink in reaches(name, param, frags, ops)]
    for path in sorted((root / 'measures').glob('*.yaml')):
        measure = _load(path)
        fragment = measure.get('fragment')
        for param, spec in (measure.get('parameters') or {}).items():
            if null_default_without_rule(spec) and fragment in frags:
                found += [(f"measure {measure.get('measure', path.stem)}", param, sink)
                          for sink in reaches(fragment, param, frags, ops)]
    return sorted(set(found))


def test_the_lint_finds_a_null_default_that_reaches_a_non_null_parameter(tmp_path):
    root = tmp_path
    (root / 'operators').mkdir()
    (root / 'operators' / 'o.yaml').write_text(yaml.safe_dump({'operators': {'op': {'params': {'cond': {'type': 'condition'}}}}}))
    (root / 'measures').mkdir()
    for name, text in {'inner': {'parameters': {'cond': {'type': 'condition'}}, 'steps': [{'id': 'a', 'operator': 'op', 'params': {'cond': '$cond'}}]},
                       'outer': {'parameters': {'cond': {'type': ['condition', 'null'], 'default': None},
                                                'keyed': {'type': ['condition', 'null'], 'default': None, 'dataset_key': 'control'}},
                                 'steps': [{'include': 'inner', 'as': 'i', 'params': {'cond': '$cond'}},
                                           {'include': 'inner', 'as': 'j', 'params': {'cond': '$keyed'}}]}}.items():
        (root / 'fragments' / name).mkdir(parents=True)
        (root / 'fragments' / name / 'fragment.yaml').write_text(yaml.safe_dump(text))
    assert hits(root) == [('fragment outer', 'cond', 'inner.cond')]      # the keyed one is read from the dataset


# What the core set has today (the lead decides; none is fixed here). Printed by the test. Both are the one parameter: the family's
# optional control, which reads the dataset's declared control by its own name (reference_condition) but has no dataset_key
# (a rename beside another family gets one in planner/compose/combine.py, E1), so the lint, which asks for the key, sees a null
# reaching a `condition` parameter of the include and of the DESeq2 operator.
HITS = [('fragment integration-family', 'reference_condition', 'count_matrix_deseq2.reference_condition'),
        ('fragment integration-family', 'reference_condition', 'expression-change-by-switch.reference_condition')]


@pytest.mark.xfail(strict=True, reason='integration-family reference_condition (null default, read by name) reaches two non-null '
                                       'parameters; HITS lists them, the lead decides')
def test_no_null_default_without_a_dataset_rule_reaches_a_parameter_that_excludes_null():
    found = hits()
    for where, param, sink in found:
        print(f'null default without a dataset rule: {where}: {param} reaches {sink}')
    assert found == HITS or not found      # a hit the list does not have is also a failure of the xfail's strictness below
    assert not found
