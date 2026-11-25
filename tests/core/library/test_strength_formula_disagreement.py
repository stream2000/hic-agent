"""STRP: the corner ratio and AA x BB / AB^2 (Gu 2026) are delivered together on every compartment_strength card. Where the two
move the other way for a condition, the primary row says so (reading_direction_differs:strength_formula:class_product) and the
card names both directions; a chromosome with no value says why (not_evaluable) instead of printing nothing."""
import numpy as np
import pandas as pd
import yaml
from types import SimpleNamespace

from assets.operators import measure_summary as ms
from hicagent.library import module_at
from tests.helpers.library_tree import REPO

CORE = REPO / 'sets/core'
SPEC = yaml.safe_load((CORE / 'measures/compartment_strength.yaml').read_text())


def strength(ctl, trt):
    rows = [(f'c{i + 1}', 'Ctl', v) for i, v in enumerate(ctl)] + [(f't{i + 1}', 'Trt', v) for i, v in enumerate(trt)]
    return pd.DataFrame([(s, c, 'compartment_strength', v) for s, c, v in rows], columns=['sample', 'condition', 'metric', 'value'])


def classes(ctl, trt, chrom_values=None, why=None):
    """genome rows (one per sample) and, per chromosome, rows with `chrom_values` {chrom: (ctl list, trt list)}."""
    rows = []
    for region, (c, t) in {'genome': (ctl, trt), **(chrom_values or {})}.items():
        for i, v in enumerate(c):
            rows.append((f'c{i + 1}', 'Ctl', region, v, '' if np.isfinite(v) else why))
        for i, v in enumerate(t):
            rows.append((f't{i + 1}', 'Trt', region, v, '' if np.isfinite(v) else why))
    table = pd.DataFrame(rows, columns=['sample', 'condition', 'region', 'strength_product', 'not_evaluable'])
    # the classes table the saddle writes names its distance band; the whole range is low 0, high -1 (Q01: the primary rows have no band)
    return table.assign(low_bp=0, high_bp=-1)


def summarize(strength_table, class_table):
    levels, contrasts = ms.summarize({'saddle/strength.tsv': strength_table, 'saddle/classes.tsv': class_table}, SPEC['summary'],
                                     measure='compartment_strength', reference_condition='Ctl')
    return levels, contrasts


def test_the_formulas_moving_the_other_way_flag_the_primary_and_the_card_names_both_directions():
    # the corner ratio rises with treatment (2 -> 3), AA x BB / AB^2 falls (4 -> 3)
    levels, contrasts = summarize(strength([2.0, 2.1], [3.0, 3.1]), classes([4.0, 4.1], [3.0, 3.1]))
    main = contrasts[(contrasts['reading'] == 'primary') & (contrasts['quantity'] == 'value')].iloc[0] \
        if 'quantity' in contrasts else contrasts[contrasts['reading'] == 'primary'].iloc[0]
    assert 'reading_direction_differs:strength_formula:class_product' in str(main['flags'])
    cards = module_at(CORE / 'tools/cards.py')
    # as the card reads the delivered table: an empty band cell comes back as NaN (Q01: the primary rows have no band)
    read = contrasts.astype(str).replace({'low_bp': {'nan': 'NaN', '': 'NaN'}, 'high_bp': {'nan': 'NaN', '': 'NaN'}})
    read.loc[read['reading'] == 'primary', ['low_bp', 'high_bp']] = 'NaN'
    summary = cards._Summary(levels.astype(str).to_dict('records'), read.to_dict('records'))
    spec = {'readings': SPEC['readings']}
    compared = cards._compared(summary, 'main', spec)
    got = compared[('strength_formula', 'class_product')]
    assert got['disagrees'] and got['status'].startswith('direction changes')
    assert 'Trt: up under primary (corner ratio), down under second formula (AA x BB / AB^2)' in got['detail']
    # the companion rows carry the whole-range band the primary rows do not (the real table)
    bands = contrasts[contrasts['reading'] == 'strength_formula:class_product'][['low_bp', 'high_bp']].astype(str)
    assert set(map(tuple, bands.values)) == {('0', '-1')}


def test_the_formulas_agreeing_say_nothing_and_the_same_direction_is_not_a_disagreement():
    levels, contrasts = summarize(strength([2.0, 2.1], [3.0, 3.1]), classes([4.0, 4.1], [5.0, 5.2]))
    assert 'reading_direction_differs:strength_formula:class_product' not in ''.join(contrasts['flags'].astype(str))


def test_a_chromosome_with_no_value_gives_a_row_with_its_reason():
    why = 'no pair of B bins; no pair of an A bin with a B bin'
    table = classes([4.0, 4.1], [3.0, 3.1], {'chrC': ([np.nan, np.nan], [np.nan, np.nan])}, why)
    levels, _ = summarize(strength([2.0, 2.1], [3.0, 3.1]), table)
    rows = levels[(levels['reading'] == 'strength_formula:class_product') & (levels['region'].astype(str) == 'chrC')]
    assert len(rows) == 2 and set(rows['reason']) == {why} and all('no_finite_values' in f for f in rows['flags'])


def test_a_reading_flagged_on_many_chromosomes_names_the_first_few_and_counts_the_rest():
    cards = module_at(CORE / 'tools/cards.py')
    tag = 'strength_formula:class_product'
    rows = []
    for i in range(1, 8):
        base = dict(branch='main', condition='Trt', reference='Ctl', region=str(i), depth_seed='', stratum='', test='none', analysis='')
        rows.append(dict(base, reading='primary', quantity='value', effect='0.2', flags=f'reading_direction_differs:{tag}'))
        rows.append(dict(base, reading=tag, quantity='strength_product', effect='-0.3', flags='', low_bp='0', high_bp='-1'))
    got = cards._compared(cards._Summary([], rows), 'main', {'readings': SPEC['readings']})[('strength_formula', 'class_product')]
    assert got['detail'].count('under primary') == cards.FLAGGED_SHOWN and 'and 3 more' in got['detail']


def _read(levels, contrasts):
    cards = module_at(CORE / 'tools/cards.py')
    read = contrasts.astype(str).replace({'low_bp': {'nan': 'NaN', '': 'NaN'}, 'high_bp': {'nan': 'NaN', '': 'NaN'}})
    read.loc[read['reading'] == 'primary', ['low_bp', 'high_bp']] = 'NaN'
    return cards, cards._Summary(levels.astype(str).to_dict('records'), read.to_dict('records'))


def test_the_direction_line_is_said_when_both_rows_are_inside_the_replicate_spread():
    """Q01 (JUDGING.md: "strength formula ... can change small contrasts"): the corner ratio goes down and the paper's formula goes up, both
    inside the replicate spread. The "Rests on" flag stays quiet there (the shared rule); the strength measure's own line does not."""
    levels, contrasts = summarize(strength([2.0, 4.0], [3.0, 3.4]), classes([4.0, 6.0], [4.5, 4.6]))
    contrasts = contrasts.assign(today_verdict='within_replicate_variation')   # the verdict step grades every row within the spread
    cards, summary = _read(levels, contrasts)
    line = ''.join(cards._direction_lines({'readings': SPEC['readings']}, summary, 'main'))
    assert 'Trt vs Ctl' in line and 'primary (corner ratio) up (inside the replicate spread)' in line
    assert 'second formula (AA x BB / AB^2) down (inside the replicate spread)' in line and 'depends on the formula' in line


def test_the_direction_line_is_silent_when_the_formulas_agree_and_the_axes_declare_it():
    levels, contrasts = summarize(strength([2.0, 4.0], [3.0, 3.4]), classes([4.0, 6.0], [5.5, 7.5]))
    cards, summary = _read(levels, contrasts)
    assert cards._direction_lines({'readings': SPEC['readings']}, summary, 'main') == []
    assert all(SPEC['readings'][axis].get('compare_direction') for axis in ('strength_formula', 'e1_grouping'))
