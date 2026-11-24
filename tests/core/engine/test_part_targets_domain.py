"""A domain target on `region_contact_counts`, stage 2.3b-f: the part's window binds `contact_regions` (the window row) and
`domain_windows` (the called domains of the control condition, counted beside it), the template's own `when:` branch adds the
domain call, and a dataset that names no control condition keeps the window row and says what is missing. Plan only."""
from tests.helpers.engine import toy_workspace

DOMAIN = {'type': 'domain', 'region': 'chrA:0-20000'}


def planned(ws, parts, params=None):
    result = ws.compose(['region_contact_counts'], params=params or {}, plan_only=True, parts=parts)
    return ws.store.read_receipt(result['run_id'])


def test_a_domain_target_adds_the_domain_call_and_the_window_row_stays(tmp_path):
    ws = toy_workspace(tmp_path)
    plain = planned(ws, None, {'contact_regions': ['chrA:0-20000']})
    named = planned(ws, [{'part': 'the domain', 'measures': ['region_contact_counts'], 'target': DOMAIN}])
    ids = lambda r: [s['operator'] for s in r['expanded']]
    assert 'call_domains' not in ids(plain) and ids(named)[-3:-1] == ['call_domains', 'region_contact_counts']
    counts = [s for s in named['expanded'] if s['operator'] == 'region_contact_counts'][0]['params']
    assert counts['contact_regions'] == ['chrA:0-20000'] and counts['domain_windows'] == ['chrA:0-20000']
    [row] = named['how']['targets']
    assert row['status'] == 'bound' and sorted(b['param'] for b in row['bound']) == ['contact_regions', 'domain_windows']


def test_without_a_reference_condition_the_window_row_binds_and_the_missing_domain_call_is_said(tmp_path):
    ws = toy_workspace(tmp_path, lambda raw: raw['defaults'].pop('reference_condition'))
    named = planned(ws, [{'part': 'the domain', 'measures': ['region_contact_counts'], 'target': DOMAIN}])
    [row] = named['how']['targets']
    assert [b['param'] for b in row['bound']] == ['contact_regions']
    assert 'domain_windows' in row['note'] and 'no reference condition' in row['note']
    assert 'call_domains' not in [s['operator'] for s in named['expanded']]


def test_a_reference_condition_the_call_gives_is_the_control_and_the_given_window_leaves_only_the_domains_to_bind(tmp_path):
    ws = toy_workspace(tmp_path, lambda raw: raw['defaults'].pop('reference_condition'))
    named = planned(ws, [{'part': 'the domain', 'measures': ['region_contact_counts'], 'target': DOMAIN}],
                    {'contact_regions': ['chrA:0-20000'], 'reference_condition': 'Control'})
    [row] = named['how']['targets']
    assert row['status'] == 'bound' and [b['param'] for b in row['bound']] == ['domain_windows'] and 'note' not in row
    assert 'call_domains' in [s['operator'] for s in named['expanded']]


def test_a_target_that_is_scoped_and_could_not_fill_its_parameter_still_says_why(tmp_path):
    ws = toy_workspace(tmp_path, lambda raw: raw['defaults'].pop('reference_condition'))
    named = planned(ws, [{'part': 'the domain', 'measures': ['region_contact_counts'], 'target': DOMAIN}],
                    {'contact_regions': ['chrA:0-20000']})
    [row] = named['how']['targets']
    assert row['status'] == 'scoped' and 'domain_windows' in row['note'] and 'no reference condition' in row['note']


def test_a_default_window_snapped_to_bins_that_no_step_reads_is_not_said_on_the_plan_page(tmp_path):
    """Class: a plan line that reports a change to a value nothing reads. The domain window (500 kb) snaps to whole bins
    at 40 kb, but with no domain target no step takes it: the parameter row says unused and the page has no
    `Default windows 500000 -> 480000` line. The 40 kb grid has no matrix on the toy data, so the plan stops at the input
    choice; the how block is still written."""
    ws = toy_workspace(tmp_path)
    result = ws.compose(['region_contact_counts'], params={'contact_regions': ['chrA:0-20000'], 'bin_size': 40000}, plan_only=True)
    how = ws.store.read_receipt(result['run_id'])['how']
    window = {p['name']: p for p in how['params']}['domain_insulation_window']
    assert window['value'] == 480000 and window.get('unused') is True
    assert not [r for r in how.get('bin_snapped') or [] if r['param'].startswith('domain_insulation_window')]
