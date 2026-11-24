"""Class lint (4b lane A, class "a step read by its bare id carries all its outputs"): in every fragment of the shipped core set,
`from: <step>` with no output suffix, naming a step whose operator has more than one output, binds every one of those outputs to
the slot. A slot that takes one type then refuses the plan ("input types do not match"), or, when two outputs share a type,
silently reads both. The way to bind one output is `from: <step>.<output>`.

The lint walks every step's `in:` and the `outputs:` of every fragment. A bare `from:` that names a step of the same fragment is an error when that
step's operator declares two or more outputs, unless the binding says `all: true` and the slot declares every output type (the whole
set is meant).
"""
import functools

import yaml

from tests.helpers.library import shipped
from tests.helpers.library_tree import REPO

CORE = REPO / 'sets' / 'core'


def slot_types(slot):
    kind = slot.get('type') if isinstance(slot, dict) else slot
    return set(kind) if isinstance(kind, list) else {kind}


def bindings(value):
    """Every `from:` string of one slot binding, with the binding dict it sits in."""
    if isinstance(value, str):
        yield value, {}
    elif isinstance(value, dict):
        if isinstance(value.get('from'), str):
            yield value['from'], value
    elif isinstance(value, list):
        for item in value:
            yield from bindings(item)


def bare_bindings_of(fragment, library):
    """[(step id, slot, referenced step, output names)] of one fragment (a loaded dict): every bare reference to a multi-output step."""
    found = []
    steps = fragment.get('steps') or []
    # a name that is also an input of the fragment is that input (loop-anchor-motifs, peak-overlap): not a step read
    operators = {s['id']: s.get('operator') for s in steps
                 if isinstance(s, dict) and 'id' in s and s['id'] not in (fragment.get('inputs') or {})}
    for step in steps:
        if not isinstance(step, dict) or not isinstance(step.get('in'), dict) or step.get('operator') not in library.operators:
            continue
        for slot, value in step['in'].items():
            for ref, binding in bindings(value):
                operator = operators.get(ref)
                if operator is None or operator not in library.operators:
                    continue
                outputs = library.operators[operator].spec.get('outputs') or {}
                if len(outputs) < 2:
                    continue
                wanted = slot_types((library.operators[step['operator']].spec.get('inputs') or {}).get(slot) or {})
                if binding.get('all') and {o['type'] for o in outputs.values()} <= wanted:
                    continue
                found.append((step['id'], slot, ref, sorted(outputs)))
    # the fragment's own outputs: `outputs: {tracks: {type: pc1_track, from: pc1}}` hands the including fragment every output
    # of pc1 under one typed name (the Q13 depth branch: switching.compare.in.tracks got [metric_table, pc1_track])
    for name, spec in (fragment.get('outputs') or {}).items():
        if not isinstance(spec, dict) or not isinstance(spec.get('from'), str):
            continue
        operator = operators.get(spec['from'])
        if operator is None or operator not in library.operators:
            continue
        outputs = library.operators[operator].spec.get('outputs') or {}
        if len(outputs) >= 2 and not (spec.get('all') and {o['type'] for o in outputs.values()} <= slot_types(spec)):
            found.append(('outputs', name, spec['from'], sorted(outputs)))
    return found


@functools.cache
def bare_multi_output_bindings():
    """[(fragment, step id, slot, referenced step, output names)] over every fragment of the shipped core set."""
    library = shipped()
    return [(path.parent.name, *one) for path in sorted((CORE / 'fragments').glob('*/fragment.yaml'))
            for one in bare_bindings_of(yaml.safe_load(path.read_text()), library)]


def test_the_lint_finds_the_binding_that_refused_the_q13_own_e1_plan():
    """The own-E1 saddle read `from: own_e1, match: sample`: compartment_call has two outputs (track and eigvals), the saddle's
    reference_track takes one pc1_track, and on a plan with a .hic and equal-depth draws the plan was refused ("input types do not
    match"). A toy plan on cooler samples never refused it, so the plan could not guard the binding; the lint does."""
    library = shipped()
    fragment = yaml.safe_load((CORE / 'fragments/compartment-strength/fragment.yaml').read_text())
    assert bare_bindings_of(fragment, library) == []                                   # as shipped: `from: own_e1.track`
    steps = {s['id']: s for s in fragment['steps']}
    assert steps['saddle_own']['in']['reference_track'] == {'from': 'own_e1.track', 'match': 'sample'}
    steps['saddle_own']['in']['reference_track'] = {'from': 'own_e1', 'match': 'sample'}   # the binding before the fix
    assert bare_bindings_of(fragment, library) == [('saddle_own', 'reference_track', 'own_e1', ['eigvals', 'track'])]


def test_no_fragment_reads_a_multi_output_step_by_its_bare_id():
    found = bare_multi_output_bindings()
    assert not found, ('a bare `from: <step>` binds every output of a step with several; write `from: <step>.<output>`: '
                       + '; '.join(f'{frag}:{step}.in.{slot} <- {ref} {outs}' for frag, step, slot, ref, outs in found))
