"""Class test (LD2, Q13 EC-b6): a fact an operator reads with `obj.facts['x']` is set by every producer that can feed that input.

The engine copies a sample's facts (sample, condition, replicate) onto an output from its parent object (hicagent.executor
_prepare), and the parent is the one input object of the step or the object a for_each walks. A step that reads two inputs and
walks none (eigs_cis on one matrix beside a gene annotation, the pooled control's reference_track.call) has no parent, so
its output has only what its operator sets itself, and the next step's `obj.facts['condition']` is a KeyError. The reader is
not changed to `.get`, which would hide the gap: the producer that can have no parent sets the fact.

For every operator slot whose code reads one of those facts with [] (the slot is followed through `inputs['slot']`,
`one(inputs, 'slot')`, loops, unpackings and comprehensions over it), each operator that makes an object of the slot's type
(a declared output) must either set the fact in a facts dict of its own code, or have a parent in every step that calls it:
exactly one input slot of count at most one, or a for_each in each step of a fragment, measure or query that names it."""
import ast
import inspect
from pathlib import Path

import pytest
import yaml

from tests.helpers.library import SET, shipped

PARENT_FACTS = ('sample', 'condition', 'replicate')    # hicagent.executor._prepare copies these from the parent object
# The types of one sample's objects, which the compartment family reads fact by fact. A metric table is not one: its readers
# take the rows of a table that many producers make, and a type-wide check over it would pair every reader with every producer.
SAMPLE_TYPES = ('pc1_track', 'matrix')


def types_of(declared):
    declared = declared.get('type') if isinstance(declared, dict) else declared
    return [declared] if isinstance(declared, str) else list(declared or [])


def slot_name(node, aliases):
    """The input slot an expression stands for: inputs['s'], inputs.get('s'), one(inputs, 's'), a name followed from one of them,
    or a subscript, call or comprehension over those."""
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == 'inputs':
        key = node.slice
        return key.value if isinstance(key, ast.Constant) and isinstance(key.value, str) else None
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == 'inputs' and func.attr == 'get':
            return node.args[0].value if node.args and isinstance(node.args[0], ast.Constant) else None
        if isinstance(func, ast.Name) and func.id == 'one' and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
            return node.args[1].value
    if isinstance(node, ast.Name):
        return aliases.get(node.id)
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.expr_context, ast.comprehension)):
            continue
        found = slot_name(child, aliases)
        if found:
            return found
    return None


def targets(node):
    if isinstance(node, ast.Name):
        yield node.id
    elif isinstance(node, (ast.Tuple, ast.List)):
        for each in node.elts:
            yield from targets(each)
    elif isinstance(node, ast.Starred):
        yield from targets(node.value)


def reads_of(source):
    """{slot: {fact keys read with [] from objects of the slot}} in one operator module."""
    tree = ast.parse(source)
    aliases = {}
    for _ in range(4):                                  # names derived from names: a few passes settle them
        for node in ast.walk(tree):
            pairs = []
            if isinstance(node, ast.Assign):
                pairs = [(t, node.value) for t in node.targets]
            elif isinstance(node, (ast.For, ast.comprehension)):
                pairs = [(node.target, node.iter)]
            elif isinstance(node, ast.NamedExpr):
                pairs = [(node.target, node.value)]
            for target, value in pairs:
                slot = slot_name(value, aliases)
                if slot:
                    for name in targets(target):
                        aliases.setdefault(name, slot)
    found = {}
    for node in ast.walk(tree):
        if (isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load) and isinstance(node.value, ast.Attribute)
                and node.value.attr == 'facts' and isinstance(node.slice, ast.Constant) and node.slice.value in PARENT_FACTS):
            slot = slot_name(node.value.value, aliases)
            if slot:
                found.setdefault(slot, set()).add(node.slice.value)
    return found


def facts_names(name):
    return name == 'facts' or name.endswith('_facts')


def sets_of(source):
    """The keys the code puts in a dict it names `facts` (or `*_facts`): a dict display or dict(...) assigned to it (a `**`
    entry of one too), an item assigned, an update, a `facts=` argument; and the keys it reads from it with [] (a producer that
    takes `facts['condition']` of the facts a helper made for it relies on them being there)."""
    tree = ast.parse(source)
    keys = set()

    def of(value):
        if isinstance(value, ast.Dict):
            for key, each in zip(value.keys, value.values):
                if key is None:
                    of(each)
                elif isinstance(key, ast.Constant) and isinstance(key.value, str):
                    keys.add(key.value)
        elif isinstance(value, ast.IfExp):
            of(value.body)
            of(value.orelse)
        elif isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == 'dict':
            for keyword in value.keywords:
                if keyword.arg:
                    keys.add(keyword.arg)
                else:
                    of(keyword.value)

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and facts_names(target.id):
                    of(node.value)
                if (isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name) and facts_names(target.value.id)
                        and isinstance(target.slice, ast.Constant)):
                    keys.add(target.slice.value)
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
            if isinstance(node.value, ast.Name) and facts_names(node.value.id) and isinstance(node.slice, ast.Constant):
                keys.add(node.slice.value)
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr == 'update' and isinstance(func.value, ast.Name) and facts_names(func.value.id):
                keys.update(k.arg for k in node.keywords if k.arg)
                for argument in node.args:
                    of(argument)
            keys.update(k.arg for k in node.keywords if k.arg == 'facts')
    return keys


def steps_in(node, found):
    if isinstance(node, dict):
        if isinstance(node.get('operator'), str) and 'id' in node:
            found.append(node)
        for value in node.values():
            steps_in(value, found)
    elif isinstance(node, list):
        for value in node:
            steps_in(value, found)


def calls():
    """{operator: [step dicts of the fragments, measures and queries that call it]}"""
    out = {}
    for pattern in ('fragments/*/fragment.yaml', 'measures/*.yaml', 'queries/*.yaml', 'queries/*/*.yaml'):
        for path in sorted(Path(SET).glob(pattern)):
            steps = []
            steps_in(yaml.safe_load(path.read_text()), steps)
            for step in steps:
                out.setdefault(step['operator'], []).append(step)
    return out


def has_a_parent(name, spec, used):
    slots = spec.get('inputs') or {}
    if len(slots) == 1:
        count = (next(iter(slots.values())) or {}).get('count')
        if (count.get('max') if isinstance(count, dict) else count) == 1:
            return True
    return bool(used.get(name)) and all(step.get('for_each') for step in used[name])


def findings():
    library, used = shipped(), calls()
    produced = {}
    for name, op in library.operators.items():
        for output in (op.spec.get('outputs') or {}).values():
            for kind in types_of(output):
                produced.setdefault(kind, set()).add(name)
    source = {name: Path(inspect.getsourcefile(op.run)).read_text() for name, op in library.operators.items()
              if getattr(op, 'run', None) and inspect.getsourcefile(op.run)}
    out = []
    for consumer, op in sorted(library.operators.items()):
        if consumer not in source:
            continue
        for slot, keys in reads_of(source[consumer]).items():
            for kind in [k for k in types_of((op.spec.get('inputs') or {}).get(slot)) if k in SAMPLE_TYPES]:
                for producer in sorted(produced.get(kind, ())):
                    if producer not in source or has_a_parent(producer, library.operators[producer].spec, used):
                        continue
                    for key in sorted(keys - sets_of(source[producer])):
                        out.append((producer, kind, key, consumer, slot))
    return sorted(set(out))


def test_a_producer_without_a_parent_object_sets_every_parent_fact_a_reader_takes_with_brackets():
    found = findings()
    assert not found, ('producer (no parent object in some step), type, fact it does not set, reader operator, reader slot:\n'
                       + '\n'.join(map(str, found)))


def test_the_check_sees_the_defect_it_was_made_for():
    """The analysis finds the read of compartment_orientation and the lack in a producer that sets no condition."""
    reads = reads_of(Path(inspect.getsourcefile(shipped().operators['compartment_orientation'].run)).read_text())
    assert reads['tracks'] >= {'sample', 'condition'}
    assert 'condition' not in sets_of('facts = dict(sample=obj.facts["sample"], members=1)\nout = dict(condition=1)')
    assert sets_of('facts = dict(sample=1)\nfacts["condition"] = 2\nfacts.update(replicate=3)') == {'sample', 'condition', 'replicate'}
    parent = {'id': 'x', 'operator': 'p', 'for_each': 'm'}
    assert has_a_parent('p', {'inputs': {'a': {}, 'b': {}}}, {'p': [parent]})
    assert not has_a_parent('p', {'inputs': {'a': {}, 'b': {}}}, {'p': [parent, {'id': 'y', 'operator': 'p'}]})
