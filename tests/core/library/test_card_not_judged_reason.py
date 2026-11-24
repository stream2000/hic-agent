"""E3 (row 29): a card that is not judged says why. With one condition there is no between-sample comparison, and that is
the reason (`not judged: one condition, so no between-sample comparison exists; the values are descriptive`); the old
`not judged (a position set, an intermediate or a description)` stays for a measure whose output is a position set or an
intermediate (it feeds other measures)."""
import yaml

from hicagent.library import module_at
from tests.helpers.library_tree import REPO

CORE = REPO / 'sets/core'
ONE_CONDITION = 'not judged: one condition, so no between-sample comparison exists; the values are descriptive'
POSITION_REASON = 'a position set, an intermediate or a description'
# the types of the outputs that are positions to read other things at (declared in the fragment of the measure's output)
POSITION_TYPES = {'boundary_set', 'domain_set', 'tad_set', 'gene_set', 'peak_set', 'loop_set', 'motif_set', 'pc1_track'}


def _cards():
    return module_at(CORE / 'tools/cards.py')


def _declared_kind(measure):
    """(output type, feeds) of a measure as its own files declare them: measures/<m>.yaml and its fragment's outputs."""
    doc = yaml.safe_load((CORE / 'measures' / f'{measure}.yaml').read_text())
    fragment, output = doc.get('fragment'), doc.get('output')
    kind = None
    if fragment and output and (CORE / 'fragments' / fragment / 'fragment.yaml').is_file():
        declared = (yaml.safe_load((CORE / 'fragments' / fragment / 'fragment.yaml').read_text()).get('outputs') or {}).get(output)
        kind = declared.get('type') if isinstance(declared, dict) else declared
    return kind, bool(doc.get('feeds'))


def _card(cards, name, n_conditions, tmp_path):
    measure = dict(cards._catalog().registry()[name], readings=None, e1_used=None)
    return cards.card(measure, {}, [], tmp_path, {}, {1}, cards._catalog(), [], depth='full depth only',
                      n_conditions=n_conditions)


def _unjudged(cards):
    """Every measure of the core set the card reads as not judged (no pair_contrast, combined or rule verdict)."""
    return [n for n, m in cards._catalog().registry().items()
            if m.get('kind', 'measure') == 'measure' and not isinstance(m.get('verdict'), dict) and m.get('fragment')]


def test_a_one_condition_dataset_gets_the_true_reason_on_every_unjudged_measure_that_is_not_a_position_set(tmp_path):
    cards = _cards()
    names = _unjudged(cards)
    assert len(names) > 30
    wrong = []
    for name in names:
        kind, feeds = _declared_kind(name)
        card = _card(cards, name, 1, tmp_path)
        text = '\n'.join(card['full'])
        position = kind in POSITION_TYPES or feeds
        if POSITION_REASON in text and not position:
            wrong.append(name)
        if not position:
            assert ONE_CONDITION in card['brief'][0] and card['index'][0] == ONE_CONDITION, name
    assert not wrong, wrong


def test_a_position_set_or_an_intermediate_keeps_its_own_reason_on_a_one_condition_dataset(tmp_path):
    cards = _cards()
    for name in ('reference_boundaries', 'reference_loops', 'reference_pc1'):
        card = _card(cards, name, 1, tmp_path)
        assert f'not judged ({POSITION_REASON})' in card['brief'][0], name
        assert ONE_CONDITION not in '\n'.join(card['full']) and card['index'][0] == 'not judged'


def test_with_two_conditions_or_none_known_the_old_reason_stands(tmp_path):
    cards = _cards()
    for n_conditions in (2, 3, None, 0):
        card = _card(cards, 'trans_fraction', n_conditions, tmp_path)
        assert f'not judged ({POSITION_REASON})' in card['brief'][0] and card['index'][0] == 'not judged'


def _page(tmp_path, measure, conditions):
    cards = _cards()
    table = 'toy/table.tsv'
    (tmp_path / table).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / table).write_text('sample\tcondition\tvalue\nC1\tControl\t1\n')
    query = dict(name='synthetic', measures=[dict(measure=measure)])
    receipt = dict(delivers=[dict(measure=measure, table=table, path=table)], run_id='synthetic',
                   delivery_folder='result/synthetic', query=query, steps=[],
                   how={'params': [], 'samples': {'matrices': list(conditions)}})
    return cards.cards(receipt, query, conditions, tmp_path)


def test_the_page_and_its_index_read_the_conditions_of_the_samples_the_run_read(tmp_path):
    """The conditions come from the receipt's samples through the dataset's {sample: condition}: one gives the true reason on
    the card, the index line and the headline; two give the old words."""
    one = _page(tmp_path / 'one', 'trans_fraction', {'C1': 'Control'})
    assert ONE_CONDITION in one['measures']['trans_fraction'] and ONE_CONDITION in one['page']
    assert not one['headlines']['trans_fraction']['judged']
    two = _page(tmp_path / 'two', 'trans_fraction', {'C1': 'Control', 'T1': 'Treated'})
    assert f'not judged ({POSITION_REASON})' in two['measures']['trans_fraction'] and ONE_CONDITION not in two['page']
    assert not two['headlines']['trans_fraction']['judged']
