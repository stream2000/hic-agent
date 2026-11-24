"""4b lane F: what a summary row carries beyond its number reaches the card. A row's `reason` (copied from its table) is said
beside "not computable"; the conditions with one sample and no value are said once, in the table's own reason; the chromosomes a measure left out
(`left_out`) get a line; a block whose rows have a unit other than the measure's says it in its title; a requirement that
judged no unit reads "not judged (no applicable units)" and not "0 of 0". The card is built from summary rows alone."""
import csv

from hicagent.library import module_at
from tests.helpers.library_tree import REPO

LEVELS = ['measure', 'reading', 'target', 'row_kind', 'quantity', 'region', 'branch', 'analysis', 'window_bp', 'tolerance_bp',
          'flank_bp', 'low_bp', 'high_bp', 'motif_class', 'chroms', 'depth_seed', 'stratum', 'condition', 'n', 'samples',
          'sample_values', 'value', 'statistic', 'value_low', 'value_high', 'unit', 'n_positions', 'units_ok', 'units_total',
          'evaluable_fraction', 'left_out', 'reason', 'flags', 'inputs']
KIND = 'metric=strength'


def write(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'w', newline='') as stream:
        writer = csv.DictWriter(stream, LEVELS, delimiter='\t', restval='')
        writer.writeheader()
        writer.writerows(rows)


def card_text(tmp_path, rows):
    cards = module_at(REPO / 'sets/core/tools/cards.py')
    folder = 'result/toy'
    write(tmp_path / folder / 'compartment_strength_summary_levels/levels.tsv', rows)
    summary = cards._summary_of('compartment_strength', tmp_path, folder, {})
    measure = dict(cards._catalog().registry()['compartment_strength'], readings=None, e1_used=None, unit='', sample_unit='',
                   summary={'rows': [{'table': 'toy/strength.tsv', 'where': {'metric': 'strength'}, 'value': 'value',
                                      'by': ['condition'], 'label': 'Strength of each sample'}]})
    made = cards.card(measure, {}, [], tmp_path, {}, {3}, cards._catalog(), [], depth='full depth only', summary=summary)
    return '\n'.join(made['full'])


def row(condition, **fields):
    return dict(measure='compartment_strength', reading='primary', row_kind=KIND, quantity='value', condition=condition, **fields)


def test_a_reason_is_said_beside_not_computable_and_single_sample_conditions_are_said_once_in_plain_terms(tmp_path):
    text = card_text(tmp_path, [
        row('ctrl', n=2, value=4.4, value_low=4.1, value_high=4.7),
        row('solo', n=1, samples='s1', value='NaN', flags='no_finite_values', reason='only sample of its condition: nothing to compare'),
        row('solo2', n=1, samples='s2', value='NaN', flags='no_finite_values', reason='only sample of its condition: nothing to compare'),
    ])
    assert 'not computable (only sample of its condition: nothing to compare)' in text
    assert ('Summary note: 2 conditions have one sample and no value (only sample of its condition: nothing to compare): '
            'solo, solo2.') in text


def test_the_chromosomes_left_out_and_a_unit_of_a_row_other_than_the_measures_are_said(tmp_path):
    text = card_text(tmp_path, [
        row('ctrl', n=2, value=4.4, value_low=4.1, value_high=4.7, unit='balanced contacts per pixel', left_out='chr16, chr30'),
        row('treat', n=2, value=2.5, value_low=2.2, value_high=2.9, unit='balanced contacts per pixel', left_out='chr16, chr30'),
    ])
    assert 'Left out: chr16, chr30' in text
    assert '[balanced contacts per pixel]' in text


def test_a_requirement_that_judged_no_unit_reads_not_judged_and_not_zero_of_zero(tmp_path):
    text = card_text(tmp_path, [
        row('ctrl', n=2, value=4.4, value_low=4.1, value_high=4.7, flags='rests_on:orientation:0/0;quality_unchecked:orientation:no_units'),
    ])
    assert 'orientation not judged (no applicable units)' in text
    assert '0 of 0' not in text and 'no unit judged: a supplied track' not in text
