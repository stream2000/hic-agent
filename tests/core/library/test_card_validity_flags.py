"""D6: no number on a card looks clean when it is not. Every number the card prints from a summary row that carries a
validity flag (not converged, orientation unchecked, n too small to test, not computable, ...) has that flag on its own line,
next to the number; never only in a note or folded into a word. The card is built from summary rows alone."""
import csv
import re

import pytest

from hicagent.library import module_at
from tests.helpers.library_tree import REPO

LEVELS = ['measure', 'reading', 'target', 'row_kind', 'quantity', 'region', 'branch', 'analysis', 'window_bp', 'tolerance_bp',
          'flank_bp', 'low_bp', 'high_bp', 'motif_class', 'chroms', 'depth_seed', 'stratum', 'condition', 'n', 'samples',
          'sample_values', 'value', 'statistic', 'value_low', 'value_high', 'unit', 'n_positions', 'units_ok', 'units_total',
          'evaluable_fraction', 'left_out', 'flags', 'inputs']
CONTRASTS = ['measure', 'reading', 'target', 'row_kind', 'quantity', 'region', 'branch', 'analysis', 'window_bp', 'tolerance_bp',
             'flank_bp', 'low_bp', 'high_bp', 'motif_class', 'chroms', 'depth_seed', 'stratum', 'reference', 'condition',
             'design', 'effect', 'effect_kind', 'ci_low', 'ci_high', 'ci_level', 'ci_level_requested', 'test', 'unit',
             'statistic', 'p', 'p_floor', 'n_ref', 'n_cond', 'n_assignments', 'n_draws', 'exact', 'seed', 'family', 'm', 'q',
             'test_source', 'test_chosen_by', 'today_verdict', 'today_strength', 'today_margin', 'today_noise', 'units_ok',
             'units_total', 'flags', 'inputs']
# the words each validity flag is said in on the line of its number
SAID = {'n_too_small_for_test': 'n too small to test', 'quality_unchecked:pc1_orientation': 'orientation unchecked',
        'quality_unchecked:converged': 'not converged', 'not_evaluable': 'not computable', 'no_finite_values': 'not computable',
        'not_converged': 'not converged'}


def _write(path, columns, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'w', newline='') as stream:
        writer = csv.DictWriter(stream, columns, delimiter='\t', restval='')
        writer.writeheader()
        writer.writerows(rows)


def _measure(cards):
    # a registered measure (the catalog knows its family) with summary rows of this test
    return dict(cards._catalog().registry()['compartment_strength'], readings=None, e1_used=None,
                summary={'rows': [
                {'table': 'toy/strength.tsv', 'where': {'metric': 'strength'}, 'value': 'value', 'by': ['condition'],
                 'label': 'Strength of each sample'},
                {'table': 'toy/region.tsv', 'where': {'metric': 'strength'}, 'value': 'value', 'by': ['chrom', 'condition'],
                 'label': 'Strength of each chromosome'}]})


def _rows():
    kind, region_kind = 'metric=strength', 'metric=strength'
    levels = [
        dict(measure='compartment_strength', reading='primary', row_kind=kind, quantity='value', condition='ctrl', n=3, value=4.4,
             value_low=4.1, value_high=4.9, units_ok=12, units_total=14, flags='quality_unchecked:converged:12/14'),
        dict(measure='compartment_strength', reading='primary', row_kind=kind, quantity='value', condition='treat', n=3, value=2.5,
             value_low=2.2, value_high=2.9, units_ok=3, units_total=3),
        dict(measure='compartment_strength', reading='primary', row_kind=region_kind, quantity='value', region='chr1', condition='ctrl',
             n=3, value=3.3, value_low=3.1, value_high=3.6, units_ok=26, units_total=28,
             flags='quality_unchecked:pc1_orientation:26/28'),
        dict(measure='compartment_strength', reading='primary', row_kind=region_kind, quantity='value', region='chr14', condition='ctrl',
             n=0, value='NaN', flags='no_finite_values'),
    ]
    contrasts = [
        dict(measure='compartment_strength', reading='primary', row_kind=kind, quantity='value', reference='ctrl', condition='treat',
             design='replicated', effect=-0.81, effect_kind='log2_ratio', test='none', unit='replicates', p_floor=0.1,
             n_ref=3, n_cond=1, today_verdict='beyond_replicate_variation', today_strength='weak', today_margin=0.4,
             today_noise=0.05, flags='single_sample_side;n_too_small_for_test'),
        dict(measure='compartment_strength', reading='primary', row_kind=region_kind, quantity='value', region='chr1', reference='ctrl',
             condition='treat', design='replicated', effect=-0.52, effect_kind='log2_ratio', test='rank_sum_samples',
             unit='replicates', p=0.1, p_floor=0.1, m=2, q=0.2, n_ref=3, n_cond=3, flags='not_converged'),
    ]
    return levels, contrasts


def _card(tmp_path, levels, contrasts):
    cards = module_at(REPO / 'sets/core/tools/cards.py')
    folder = 'result/toy'
    _write(tmp_path / folder / 'compartment_strength_summary_levels/levels.tsv', LEVELS, levels)
    _write(tmp_path / folder / 'compartment_strength_summary_contrasts/contrasts.tsv', CONTRASTS, contrasts)
    summary = cards._summary_of('compartment_strength', tmp_path, folder, {})
    made = cards.card(_measure(cards), {}, [], tmp_path, {}, {3}, cards._catalog(), [], depth='full depth only', summary=summary)
    return cards, made


def unflagged(cards, text, rows, column):
    """The (row, flag) pairs of summary rows with a validity flag whose number is printed on a line that does not say it."""
    out = []
    for r in rows:
        flags = [f for f in str(r.get('flags') or '').split(';') if f]
        for flag in flags:
            words = next((w for k, w in SAID.items() if flag == k or flag.startswith(k + ':')), None)
            if words is None:
                continue
            value = r.get(column)
            number = cards.num(str(value)) if value not in ('', None, 'NaN') else cards.MISSING
            region = str(r.get('region') or '')
            lines = [x for x in text.split('\n') if x.startswith('- ') and re.search(rf'(?<![\w.]){re.escape(number)}(?![\w])', x)
                     and (not region or region in x)]
            if not lines or not all(words in x for x in lines):
                out.append((r.get('region') or r.get('condition'), flag))
    return out


@pytest.mark.parametrize('layer', ['brief', 'full'])
def test_every_flagged_number_says_its_flag_on_its_line(tmp_path, layer):
    levels, contrasts = _rows()
    cards, made = _card(tmp_path, levels, contrasts)
    text = '\n'.join(made[layer])
    assert unflagged(cards, text, levels, 'value') == []
    assert unflagged(cards, text, contrasts, 'effect') == []
    # the units a quality requirement established, as the summary gives them (no subtraction on the card)
    assert 'not converged: 12 of 14 units established' in text
    assert 'orientation unchecked: 26 of 28 units established' in text


def test_the_check_fails_on_a_card_that_drops_a_flag(tmp_path):
    levels, contrasts = _rows()
    cards, made = _card(tmp_path, levels, contrasts)
    text = '\n'.join(made['full']).replace(' [n too small to test]', '').replace('; n too small to test', '')
    assert unflagged(cards, text, contrasts, 'effect') == [('treat', 'n_too_small_for_test')]


def test_an_orientation_flag_names_the_units_it_leaves_out_and_a_supplied_track_reads_not_judged(tmp_path):
    """4b-early: every row of a summary over the E1 sign carries rests_on:orientation:k/n, a row with a failing unit also
    quality_unchecked:orientation:k/n; the receipt's quality rows name the units (sample, region, rho). 0/0: no unit was
    judged (a supplied E1 track), neither confirmed nor failed."""
    kind = 'metric=strength'
    base = dict(measure='compartment_strength', reading='primary', row_kind=kind, quantity='value', n=2)
    levels = [
        dict(base, condition='old', samples='9Y_1;9Y_2', value=1.7, units_ok=34, units_total=36,
             flags='rests_on:orientation:34/36;quality_unchecked:orientation:34/36'),
        dict(base, condition='young', samples='3M_1;3M_2', value=2.1, units_ok=36, units_total=36,
             flags='rests_on:orientation:36/36'),
        dict(base, condition='delXa', samples='RPE1_delXa', value=0.9, flags='rests_on:orientation:0/0'),
    ]
    unit = lambda sample, chrom, rho: {'unit': f'{sample} {chrom}', 'result': 'fail',
                                       'measured': {'sample': sample, 'region': chrom, 'rho': rho, 'basis': 'GC'}}
    checks = [{'check': 'quality', 'quality': {'measures': ['compartment_strength'], 'fact': 'orientation', 'requirement': 'orientation',
                                               'not_established': [unit('9Y_1', 'chr10', 0.017), unit('9Y_2', 'chr10', 0.027)]}}]
    cards = module_at(REPO / 'sets/core/tools/cards.py')
    folder = 'result/toy'
    _write(tmp_path / folder / 'compartment_strength_summary_levels/levels.tsv', LEVELS, levels)
    summary = cards._summary_of('compartment_strength', tmp_path, folder, {})
    made = cards.card(_measure(cards), {}, [], tmp_path, {}, {3}, cards._catalog(), [], depth='full depth only',
                      summary=summary, checks=checks)
    lines = [x for x in made['full'] if x.startswith('- ')]
    old = next(x for x in lines if x.startswith('- old:'))
    assert 'orientation unchecked: 34 of 36 units established; not established: 9Y_1 chr10 ρ 0.017, 9Y_2 chr10 ρ 0.027' in old
    young = next(x for x in lines if x.startswith('- young:'))
    assert '[' not in young            # 36 of 36: nothing to flag
    supplied = next(x for x in lines if x.startswith('- delXa:'))
    assert 'orientation not judged' in supplied and 'unchecked' not in supplied
