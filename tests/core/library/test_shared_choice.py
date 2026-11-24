"""D109: a runtime slot shared by a fragment group whose measures declare different defaults (compartment_axis: the
compartment strength product takes E1, the other compartment measures e1_unless_off_axis; E4 retired the segment_calling slot this test
first read, so the mechanism is read on this one). Named alone, a
measure gets its own value with a note the delivery carries; named with a measure on another value the call is refused
with both values unless it gives the slot; a value the request gives is left alone; the receipt row names the measures
that declare the value taken."""
from hicagent.planner.compose import Composer
from hicagent.measure_schema import annotate_params, registry
from tests.helpers.engine import toy_workspace
from tests.helpers.library import shipped

SCRIPT, NATIVE = 'compartment_strength_product', 'compartment_sign'   # E1 / e1_unless_off_axis
SLOT, SCRIPT_VALUE, NATIVE_VALUE = 'compartment_axis', 'E1', 'e1_unless_off_axis'


def compose(measures, **request):
    return Composer(shipped()).compose({'name': 'x-shared', 'question': 'shared', 'measures': measures, **request})


def test_a_measure_named_alone_takes_its_own_value_of_the_shared_slot_with_a_note():
    out = compose([SCRIPT])
    assert not out['problems'], out['problems']
    assert out['query']['parameters'][SLOT]['default'] == SCRIPT_VALUE
    [note] = [n for n in out['switched_on'] if n['switch'] == SLOT]
    assert note['measures'] == [SCRIPT] and f'{SLOT}={SCRIPT_VALUE}' in note['note']


def test_a_measure_on_the_family_default_gets_no_override_and_no_note():
    out = compose([NATIVE])
    assert not out['problems'], out['problems']
    assert out['query']['parameters'][SLOT]['default'] == NATIVE_VALUE
    assert not [n for n in out['switched_on'] if n['switch'] == SLOT]


def test_named_measures_that_disagree_are_refused_with_both_values():
    out = compose([SCRIPT, NATIVE])
    [refused] = out['choices_refused']
    assert refused['param'] == SLOT
    assert f'{SCRIPT} {SLOT}={SCRIPT_VALUE}' in refused['hint'] and f'{NATIVE} {SLOT}={NATIVE_VALUE}' in refused['hint']


def test_the_call_raises_the_disagreement_unless_it_gives_the_slot(tmp_path):
    ws = toy_workspace(tmp_path)
    refused = ws.compose([SCRIPT, NATIVE], plan_only=True)
    assert refused['status'] == 'needs_input'
    [error] = [e for e in refused['errors'] if e['where'] == f'params.{SLOT}']
    assert SCRIPT_VALUE in error['hint'] and NATIVE_VALUE in error['hint']
    given = ws.compose([SCRIPT, NATIVE], plan_only=True, params={SLOT: SCRIPT_VALUE})
    assert not [e for e in given.get('errors') or [] if e['where'] == f'params.{SLOT}']


def test_a_value_the_request_gives_is_kept_and_nothing_is_refused():
    out = compose([SCRIPT, NATIVE], parameter_overrides={SLOT: {'default': SCRIPT_VALUE}})
    assert not out['problems'], out['problems']
    assert out['query']['parameters'][SLOT]['default'] == SCRIPT_VALUE
    assert not [n for n in out['switched_on'] if n['switch'] == SLOT]


def test_the_receipt_row_names_the_measures_that_declare_the_value_taken():
    query = {'measures': [{'measure': SCRIPT}, {'measure': 'compartment_sign'}]}
    [row] = annotate_params(shipped(), query, [{'name': SLOT, 'from': 'query', 'value': SCRIPT_VALUE}], {})
    assert row['from'] == 'measure' and row['measures'] == [SCRIPT]
    # a slot the group's measures declare alike gets no list (receipts elsewhere unchanged)
    entries = registry(shipped().root)[NATIVE]['parameters']
    key = next(k for k, e in entries.items() if k != SLOT and '.' not in k and 'default' in e)
    [same] = annotate_params(shipped(), {'measures': [{'measure': NATIVE}]},
                             [{'name': key, 'from': 'query', 'value': entries[key]['default']}], {})
    assert same['from'] == 'measure' and 'measures' not in same
