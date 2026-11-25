"""A ratio of a class median to the reference median is a quantity only on a positive scale (class: a median ratio of a signal
against its genome or reference median).

Q15 (lane SUBC): the fibroblast lamin log-ratio track has a genome-wide median of -0.712, so the class median over it read 1.48 for a
class the rank-sum put below the genome. The rule lives in class_comparison (`_class_comparison.signed_scale`): a signed scale is
decided from the declared unit or the values, never from the track's name; there the estimate is the difference in the track's units.
Every reader of the median ratio inherits it; the lint lists them."""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from tests.helpers.library import REPO, operator_module

SET = Path(REPO) / 'sets' / 'core'
cc = operator_module('class_comparison')
shared = operator_module('_class_comparison')


def table(values_a, values_b, unit=None, name='mark'):
    """A one-vs-rest comparison of two classes A and B on one signal; the genome median is that of all the values."""
    values = np.array([*values_a, *values_b], dtype=float)
    frame = pd.DataFrame({'sample': 'S', 'signal': name, 'signal_unit': unit, '_class': ['A'] * len(values_a) + ['B'] * len(values_b),
                          '_value': values})
    by = ['sample', 'signal', 'signal_unit']
    params = dict(by=by, reference_strata=['signal', 'signal_unit'], reference_condition=None, reference_scope='own_all',
                  value_name='signal', value_column='value', interval_profile=True)
    return cc.compare_rest(frame, params).set_index('class_a')


def test_a_positive_scale_keeps_the_ratio_by_hand():
    out = table([4.0, 6.0, 8.0], [1.0, 2.0, 3.0]).loc['A']                  # genome median of 1,2,3,4,6,8 = 3.5; class median 6
    assert out.reference_median == 3.5 and out.median_ratio == pytest.approx(6 / 3.5)
    assert out.estimate_kind == shared.RATIO_KIND and out.estimate_unit == 'ratio' and np.isnan(out.median_difference_to_reference)


def test_a_signed_scale_gives_the_difference_in_the_track_units_and_no_ratio():
    """Genome median of -1.4,-1.0,-0.8,-0.6,-0.2,0.4 is -0.7; the class A median -0.6 is above it: ratio 0.86 would read "below"."""
    out = table([-1.0, -0.6, -0.2, 0.4], [-1.4, -0.8]).loc['A']
    assert out.reference_median == pytest.approx(-0.7)
    assert np.isnan(out.median_ratio)
    assert out.median_difference_to_reference == pytest.approx(-0.4 - -0.7)           # class median -0.4, minus the genome median
    assert out.estimate_kind == shared.DIFFERENCE_KIND and out.estimate_unit == 'track units'
    assert out.auc > 0.5 and out.median_difference_to_reference > 0                   # the difference agrees with the rank-sum


def test_the_form_comes_from_the_declared_unit_or_the_values_never_from_the_name():
    positive = ([4.0, 6.0, 8.0], [1.0, 2.0, 3.0])
    declared = table(*positive, unit='log2 ratio').loc['A']                            # declared log unit on positive values: a difference
    assert declared.estimate_kind == shared.DIFFERENCE_KIND and declared.estimate_unit == 'log2 ratio' and np.isnan(declared.median_ratio)
    assert declared.median_difference_to_reference == pytest.approx(6 - 3.5)
    named = table(*positive, name='lamin log-ratio z-score').loc['A']                  # the name says signed, the unit and values do not
    assert named.estimate_kind == shared.RATIO_KIND and named.median_ratio == pytest.approx(6 / 3.5)
    values = table([0.2, 0.9, 1.5], [-0.1, 0.3, 0.4, 0.5]).loc['A']                    # positive median, one value below zero: read from the values
    assert values.estimate_kind == shared.DIFFERENCE_KIND and values.reference_median > 0


def test_the_shared_rule_by_hand():
    rule = shared.signed_scale
    assert not rule(None, 0.1, 2.0) and not rule('percent signal', 0.0, 1.0)
    assert rule('log2 ratio', 1.0, 2.0) and rule('z-score', 1.0, 2.0) and rule(None, -0.01, 2.0)
    assert rule(None, 0.5, 0.0) and rule(None, 0.5, -0.1) and not rule(None, 0.5, np.nan)
    assert shared.estimate_unit(False, 'log2') == 'ratio' and shared.estimate_unit(True, None) == 'track units'
    assert shared.estimate_unit(True, 'log2 ratio') == 'log2 ratio'


# ---- the class lint -----------------------------------------------------------------------------------------------------------

# measures that deliver a median ratio of a signal against its genome or reference median must also deliver the difference form
READS_THE_SHARED_RULE = {'signal_by_compartment', 'subcompartment_profile'}   # the second reads class_comparison through class_profile
NOT_THE_CLASS = {   # a `median_ratio` or ratio column that is not a class median over a reference median
    'ab_interaction_ratio': 'the median of a per-bin A/B contact ratio (the track itself is a ratio of contacts, positive by construction)',
}


def delivered():
    for path in sorted((SET / 'measures').glob('*.yaml')):
        for item in yaml.safe_load(path.read_text()).get('delivers') or []:
            yield path.stem, item.get('table'), set(map(str, item.get('columns') or []))


def test_every_measure_that_delivers_a_median_ratio_over_a_reference_median_reads_the_shared_rule():
    found, wrong = set(), []
    for measure, table_name, columns in delivered():
        if {'median_ratio', 'reference_median'} <= columns:
            found.add(measure)
            if not {'median_difference_to_reference', 'estimate_kind', 'estimate_unit'} <= columns:
                wrong.append(f'{measure}: {table_name} delivers median_ratio without estimate_unit / the difference form')
        elif 'median_ratio' in columns and measure not in NOT_THE_CLASS:
            wrong.append(f'{measure}: {table_name} delivers median_ratio with no reference_median: list it in NOT_THE_CLASS with the reason')
    assert wrong == [] and found == READS_THE_SHARED_RULE


def test_no_operator_divides_by_a_reference_median_outside_the_shared_rule():
    import re
    pattern = re.compile(r'/\s*[\w.\[\]\'"]*reference_median\b')
    offenders = []
    for path in sorted((SET / 'operators').glob('*.py')):
        for number, line in enumerate(path.read_text().splitlines(), 1):
            if pattern.search(line) and 'signed_scale' not in line and not line.lstrip().startswith('#'):
                offenders.append(f'{path.name}:{number}: {line.strip()[:100]}')
    # class_comparison divides once, after deciding signed_scale for the same rows
    assert [o for o in offenders if not o.startswith('class_comparison.py')] == []
    assert len([o for o in offenders if o.startswith('class_comparison.py')]) == 1


def test_the_card_has_a_line_of_its_own_for_the_signed_scale():
    spec = yaml.safe_load((SET / 'measures' / 'signal_by_compartment.yaml').read_text())
    lines = [x for x in spec['limits'] if x.get('card') and 'signed scale' in x['text']]
    assert len(lines) == 1 and 'never from the signal' in lines[0]['text'] and 'difference' in lines[0]['text']
    rows = [r for r in spec['summary']['rows'] if r.get('value') == 'median_difference_to_reference']
    assert len(rows) == 1 and 'estimate_unit' in rows[0]['by'] and 'ratio' not in rows[0]['label'].replace('signed', '')
