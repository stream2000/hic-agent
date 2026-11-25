"""E1 item 1: the compartment reading block of a card says where the axis was not E1 (compartment_orientation's
axis_reason e1_off_axis_taken or e1_dominated_taken), whatever was planned. Regions are named with the axis_note sentence, capped at 6; with the
pc1_orientation check in the run the card points to that check's line, and a second card of a page points to the first."""
import csv

from hicagent.library import module_at
from tests.helpers.library_tree import REPO

CORE = REPO / 'sets/core'
COLUMNS = ['sample', 'condition', 'region', 'chosen_index', 'axis_reason', 'axis_note']
TABLE = 'compartment_orientation/orientation.tsv'
NOTE = 'axis E2 taken: E1 |rho| 0.00812 < floor 0.1 (E2 0.43, margin 0.1)'


def _cards():
    return module_at(CORE / 'tools/cards.py')


def _table(tmp_path, regions):
    """orientation.tsv with one row per (region, reason); returns the delivered items list."""
    path = tmp_path / 'orientation.tsv'
    with open(path, 'w', newline='') as f:
        out = csv.DictWriter(f, COLUMNS, delimiter='\t')
        out.writeheader()
        for region, reason in regions:
            out.writerow(dict(sample='9Y', condition='9Y', region=region, chosen_index=2 if reason in ('e1_off_axis_taken', 'e1_dominated_taken') else 1,
                              axis_reason=reason, axis_note=NOTE if reason in ('e1_off_axis_taken', 'e1_dominated_taken') else ''))
    return [{'table': TABLE, 'path': 'orientation.tsv'}]


def _readings(cards, tmp_path, regions, checks=None, seen=None, name='compartment_sign'):
    items = _table(tmp_path, regions)
    card = cards.card(cards._catalog().registry()[name], {}, items, tmp_path, {}, {1}, cards._catalog(), [],
                      depth='full depth only', checks=checks, seen=seen)
    return [line for line in card['full'] if line.startswith('Axis not E1')]


def test_one_off_axis_region_gets_the_line_with_no_pc1_orientation_in_the_plan(tmp_path):
    lines = _readings(_cards(), tmp_path, [('chr10', 'e1_off_axis_taken'), ('chr1', 'e1_on_axis')])
    assert len(lines) == 1
    assert lines[0].startswith('Axis not E1 in 1 region') and f'chr10: {NOTE}' in lines[0] and 'chr1:' not in lines[0]


def test_no_off_axis_region_gets_no_line(tmp_path):
    cards = _cards()
    assert _readings(cards, tmp_path, [('chr1', 'e1_on_axis'), ('chr2', 'e1_off_axis_kept')]) == []


def test_the_list_is_capped_at_six_and_counts_the_rest(tmp_path):
    lines = _readings(_cards(), tmp_path, [(f'chr{i}', 'e1_off_axis_taken') for i in range(8)])
    assert 'Axis not E1 in 8 regions' in lines[0] and lines[0].endswith('; and 2 more') and 'chr5:' in lines[0] and 'chr6:' not in lines[0]


def test_the_line_is_said_in_one_place(tmp_path):
    cards = _cards()
    regions = [('chr10', 'e1_off_axis_taken')]
    check = [{'check': 'pc1_orientation', 'result': 'pass', 'summary': 'Axis not E1 or not plain: chr10: x'}]
    assert 'pc1_orientation check line' in _readings(cards, tmp_path, regions, checks=check)[0]
    assert 'chr10' not in _readings(cards, tmp_path, regions, checks=check)[0]
    seen = {}
    first = _readings(cards, tmp_path, regions, seen=seen)
    second = _readings(cards, tmp_path, regions, seen=seen, name='pc1_correlation')
    assert f'chr10: {NOTE}' in first[0] and 'chr10' not in second[0] and 'compartment_sign' in second[0]


DOMINATED = 'axis E2 taken: E1 |rho| 0.117 is dominated by E2 0.539 (at least 2 times E1 and 0.1 above it)'


def test_a_dominated_e1_gets_the_axis_line_with_its_sentence(tmp_path):
    path = tmp_path / 'orientation.tsv'
    with open(path, 'w', newline='') as f:
        out = csv.DictWriter(f, COLUMNS, delimiter='\t')
        out.writeheader()
        out.writerow(dict(sample='9Y_1', condition='9Y', region='chr10', chosen_index=2, axis_reason='e1_dominated_taken', axis_note=DOMINATED))
        out.writerow(dict(sample='9Y_1', condition='9Y', region='chr1', chosen_index=1, axis_reason='e1_on_axis', axis_note=''))
    cards = _cards()
    card = cards.card(cards._catalog().registry()['compartment_sign'], {}, [{'table': TABLE, 'path': 'orientation.tsv'}], tmp_path, {}, {1},
                      cards._catalog(), [], depth='full depth only', checks=None, seen=None)
    lines = [line for line in card['full'] if line.startswith('Axis not E1')]
    assert len(lines) == 1 and f'chr10: {DOMINATED}' in lines[0] and 'chr1:' not in lines[0]


def _two_replicates(tmp_path, rows, seen=None):
    path = tmp_path / 'orientation.tsv'
    with open(path, 'w', newline='') as f:
        out = csv.DictWriter(f, [*COLUMNS, 'branch'], delimiter='\t')
        out.writeheader()
        for sample, condition, region, index, branch in rows:
            out.writerow(dict(sample=sample, condition=condition, region=region, chosen_index=index, branch=branch,
                              axis_reason='e1_on_axis' if index == 1 else 'e1_dominated_taken', axis_note='' if index == 1 else DOMINATED))
    cards = _cards()
    card = cards.card(cards._catalog().registry()['compartment_sign'], {}, [{'table': TABLE, 'path': 'orientation.tsv'}], tmp_path, {}, {1},
                      cards._catalog(), [], depth='full depth only', checks=None, seen=seen)
    return [line for line in card['full'] if line.startswith('Axis differs')]


def test_replicates_of_one_condition_on_different_axes_are_said_in_one_line(tmp_path):
    rows = [('9Y_1', '9Y', 'chr10', 1, 'main'), ('9Y_2', '9Y', 'chr10', 2, 'main'),      # R3: 9Y_1 kept E1, 9Y_2 switched to E2
            ('9Y_1', '9Y', 'chr3', 1, 'main'), ('9Y_2', '9Y', 'chr3', 1, 'main'),         # the same axis in both: not said
            ('E70_1', 'E70', 'chr10', 1, 'main'), ('9Y_1', '9Y', 'chrX', 1, 'depth')]     # another condition / another branch: not said
    [line] = _two_replicates(tmp_path, rows)
    assert line.startswith('Axis differs between replicates on chr10 (9Y: 9Y_1 E1, 9Y_2 E2)') and 'chr3' not in line and 'chrX' not in line


def test_the_same_axis_in_every_replicate_and_one_replicate_say_nothing_and_a_second_card_does_not_repeat_it(tmp_path):
    assert _two_replicates(tmp_path, [('9Y_1', '9Y', 'chr10', 2, 'main'), ('9Y_2', '9Y', 'chr10', 2, 'main')]) == []
    assert _two_replicates(tmp_path, [('9Y_1', '9Y', 'chr10', 2, 'main')]) == []
    seen = {}
    rows = [('9Y_1', '9Y', 'chr10', 1, 'main'), ('9Y_2', '9Y', 'chr10', 2, 'main')]
    assert len(_two_replicates(tmp_path, rows, seen)) == 1 and _two_replicates(tmp_path, rows, seen) == []
