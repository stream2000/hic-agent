"""F1 item 5 (Q15 Hs r1): a refused declaration refuses that item only. One `rna` FPKM declaration was refused and the whole batch
was held back: 17 bigWig tracks lost. The valid items register, the reply lists each refused item with its reason and then what
registered, and a following compose sees the registered ones."""
import pytest

from hicagent.importing import declare_sets
from hicagent.mcp_server import needs_page
from tests.helpers.engine import toy_workspace
from tests.helpers.external_sets import declaration


@pytest.fixture
def ws(tmp_path):
    return toy_workspace(tmp_path)


def sites(tmp_path, name, rows):
    path = tmp_path / f'{name}.bed'
    path.write_text(''.join(f'chrA\t{a}\t{b}\n' for a, b in rows))
    return path


def batch(tmp_path):
    good = [declaration(sites(tmp_path, n, rows), 'peak_set', 'peak_bed', 'synth1')
            for n, rows in (('one', [(200000, 200100), (400000, 400100)]), ('two', [(300000, 300100), (500000, 500100)]))]
    broken = declaration(sites(tmp_path, 'bad', [(200000, 200100)]), 'peak_set', 'peak_bed', 'synth1')
    broken['declare'].pop('condition')           # a required declaration missing: this item is refused
    return {'sites_a': good[0], 'sites_bad': broken, 'sites_b': good[1]}


def test_a_batch_with_one_invalid_item_registers_the_other_two(ws, tmp_path):
    imported, errors = declare_sets(batch(tmp_path), ws.dataset, ws.store)
    assert {row['name'] for row in imported} == {'sites_a', 'sites_b'}
    assert [e['where'] for e in errors] == ['external_sets.sites_bad.declare.condition']
    assert {'sites_a', 'sites_b'} <= ws.dataset.external_sets.keys() and 'sites_bad' not in ws.dataset.external_sets


def test_the_reply_lists_the_refused_item_with_its_reason_then_what_registered_and_the_next_compose_sees_the_two(ws, tmp_path):
    plan = ws.compose(['site_pair_contacts'], plan_only=True, params={'site_pair_sets': ['sites_a']}, external_sets=batch(tmp_path))
    assert plan['status'] == 'needs_input'
    page = needs_page(plan)
    assert page.index('sites_bad') < page.index("Registered from this call: 'sites_a', 'sites_b'; they stay in this workspace")
    assert "required declaration" in page and "send only 'sites_bad' again, fixed" in page
    # the fixed call carries the refused item alone: the two registered ones are in the workspace already
    again = ws.compose(['site_pair_contacts'], plan_only=True, params={'site_pair_sets': ['sites_b']})
    assert again['status'] == 'completed', again.get('errors')
    assert ws.dataset.external_sets.keys() >= {'sites_a', 'sites_b'}
    assert [row['name'] for row in ws.store.read_receipt(plan['run_id']).get('external_sets', [])] == ['sites_a', 'sites_b']


def test_a_batch_whose_items_are_all_valid_registers_all_and_says_nothing_of_refusals(ws, tmp_path):
    good = {k: v for k, v in batch(tmp_path).items() if k != 'sites_bad'}
    imported, errors = declare_sets(good, ws.dataset, ws.store)
    assert not errors and {row['name'] for row in imported} == {'sites_a', 'sites_b'}
