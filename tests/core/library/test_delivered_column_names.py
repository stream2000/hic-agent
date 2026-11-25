"""Class lint: a column name must not imply a pairing or identity the row does not have.

crossed_insulation_pairs delivered `sample_a` and `median_a` on its across rows, where sample_a is the control that called
the positions (not measured there) and median_a the mean of the *other* controls, so a script read them as the donor-matched
medians of sample_a and sample_b. A delivered table that has sample_a and a per-side value column (value_a, median_a, mean_a,
level_...) says that the value is sample_a's own; it is allowed only if every row is (listed, with the reason) or the table
carries a_measured to say which rows are not."""
from pathlib import Path
import re

import yaml

from tests.helpers.library import REPO

SET = Path(REPO) / 'sets' / 'core'
OWN_SIDE_COLUMNS = {'value_a', 'value_b', 'median_a', 'median_b', 'mean_a', 'mean_b', 'level_median_depth', 'median_depth_b'}
EVERY_ROW_IS_MEASURED = {          # the per-side column is the measured value of sample_a / sample_b in every row
    'sample_pair_difference/pairs.tsv': 'one value per sample, the two samples of the pair',
    'boundary_classes/positions.tsv': 'the two samples compared at each position',
    'pair_classes/positions.tsv': 'the two samples compared at each position',
    'measure_loops/sites.tsv': 'the two samples measured at each loop site',
}


def delivered_tables():
    for path in sorted((SET / 'measures').glob('*.yaml')):
        for item in yaml.safe_load(path.read_text()).get('delivers') or []:
            yield path.stem, item.get('table'), [str(c) for c in item.get('columns') or []]


def offenders(tables):
    out = []
    for measure, table, columns in tables:
        own = OWN_SIDE_COLUMNS & set(columns)
        if 'sample_a' in columns and own and 'a_measured' not in columns and table not in EVERY_ROW_IS_MEASURED:
            out.append(f'{measure}: {table} has sample_a and {sorted(own)} but says nowhere which rows measure sample_a')
    return out


def test_no_delivered_table_names_a_value_as_sample_as_own_unless_every_row_is_or_the_table_says_which_rows_are():
    assert offenders(delivered_tables()) == []


def test_the_lint_flags_the_old_crossed_insulation_columns_and_passes_the_new_ones():
    old = [('boundary_insulation_change', 'crossed_insulation_pairs/pairs.tsv', ['sample_a', 'sample_b', 'median_a', 'median_b'])]
    new = [('boundary_insulation_change', 'crossed_insulation_pairs/pairs.tsv',
            ['sample_a', 'sample_b', 'calling_control', 'a_measured', 'level_median_depth', 'median_depth_b'])]
    assert len(offenders(old)) == 1 and offenders(new) == []
    assert any(t == 'crossed_insulation_pairs/pairs.tsv' and 'a_measured' in c for _, t, c in delivered_tables())


def test_the_card_says_the_across_rows_are_not_donor_matched():
    doc = yaml.safe_load((SET / 'measures' / 'boundary_insulation_change.yaml').read_text())
    line = next(x for x in doc['limits'] if x.get('card') and 'not donor-matched' in x['text'])
    assert 'held_out_boundary_depth/summary.tsv' in line['text'] and 'not computed here' in line['text']
