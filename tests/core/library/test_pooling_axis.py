"""The `pooling` axis (DESIGN-READINGS axis 4, P02 / F-Q02-1) on site_pair_contacts and adjacent_domain_contacts: the number of a
sample is read twice, one reading beside the other, and the two are judged by the same replicate rule. Synthetic data only.

F-Q02-1: the pooled readout +1.9 % 'no clear change', the equal-weight readout +7.1 % 'marginal' on one run. The tables and the
`reading_verdict_differs` flag are what is checked here; the card line is the measure_summary's text (its own tests)."""
import numpy as np
import pandas as pd
import pytest
import yaml

from assets.operators import measure_summary as ms
from assets.operators._common import read_table
from hicagent.schema import StepInput
from tests.helpers.library import context, defaults, shipped
from tests.helpers.library_tree import REPO

MEASURES = REPO / 'sets/core/measures'
FRAGMENTS = REPO / 'sets/core/fragments'
SAMPLES = {'ES_1': 'ES', 'ES_2': 'ES', 'CN_1': 'CN', 'CN_2': 'CN'}


def measure(name):
    return yaml.safe_load((MEASURES / f'{name}.yaml').read_text())


def axis(name):
    return measure(name)['readings']['pooling']


# ------------------------------------------------------------------------------------------------------- the declaration


@pytest.mark.parametrize('name, default, other, analysis', [
    ('site_pair_contacts', 'pooled', 'equal_weight', 'site_pair_contacts_equal_weight'),
    ('adjacent_domain_contacts', 'equal_weight', 'pooled', 'adjacent_domain_contacts_pooled')])
def test_the_pooling_axis_is_form_a_with_one_default_and_the_other_reading_computed_beside(name, default, other, analysis):
    m, spec = measure(name), axis(name)
    options = {o['name']: o for o in spec['options']}
    assert spec['kind'] == 'school' and set(options) == {default, other}
    assert [o['name'] for o in spec['options'] if o.get('default')] == [default]
    assert all(o['sets'] == {} for o in options.values())                          # form (a): the step writes both
    assert options[other]['computed'] == 'beside' and options[other]['cost'] == 'none'
    delivered = {d['table'] for d in m['delivers']}
    assert 'rows' not in options[other]                                            # the companion's numbers are the summary's tagged row
    assert all(rows_of(name, o)['table'] in delivered for o in options)
    assert rows_of(name, other)['contrast'] == analysis
    assert m['verdict'][other]['result_key'] == analysis                           # the companion is judged by its own verdict step


def test_site_pair_contacts_keeps_its_old_two_key_readings_out_of_the_measure():
    assert 'primary' not in measure('site_pair_contacts')['readings']              # the old {primary, secondary, headline} is gone
    assert set(measure('site_pair_contacts')['readings']) == {'pooling'}


def test_the_new_steps_are_written_beside_the_old_ones_and_change_none_of_them():
    pairs = yaml.safe_load((FRAGMENTS / 'site-pair-contacts/fragment.yaml').read_text())
    steps = {s['id']: s for s in pairs['steps']}
    assert steps['equal_pair_diff']['operator'] == 'sample_pair_difference'
    assert steps['equal_pair_diff']['params']['value'] == 'center_oe_over_shifted_control'
    assert steps['pair_diff']['params']['value'] == 'pooled_observed_over_shifted_control'      # the old one, as it was
    assert pairs['outputs']['equal_pairs'] == {'type': 'metric_table', 'from': 'equal_pair_diff'}
    domains = yaml.safe_load((FRAGMENTS / 'domain-adjacent/fragment.yaml').read_text())
    steps = {s['id']: s for s in domains['steps']}
    assert steps['pooled']['operator'] == 'pooled_feature_mean' and steps['pooled']['in'] == {'values': 'values.values'}
    assert steps['pooled_pairs']['in'] == {'values': 'pooled.summary'}
    assert steps['pairs']['params']['value'] == 'adjacent_domain_oe'                              # the old one, as it was
    assert {'pooled_summary', 'pooled_pairs'} <= set(domains['outputs'])


# ---------------------------------------------------------------------------------------------- the pooled blocks (table)


def block_values(tmp_path, sample, condition, blocks, window=None, analysis='adjacent_domain_contacts'):
    """A measure_domains values table: one row per block between two adjacent domains (its mean O/E, its finite pixels)."""
    frame = pd.DataFrame([dict(branch='main', analysis=analysis, **({'window_bp': window} if window else {}), set_id='s',
                               feature_id=f'f{i}', sample=sample, condition=condition, replicate=1, region_id='r',
                               common_support_id='', metric='adjacent_domain_oe', value=v, n_valid=n, n_total=n)
                          for i, (v, n) in enumerate(blocks)])
    path = tmp_path / f'{sample}-{window}.parquet'
    frame.to_parquet(path)
    return StepInput(f'values-{sample}', 'feature_values', path, None, {'sample': sample, 'condition': condition})


def pool(tmp_path, objects, **params):
    layered = shipped()
    params = defaults(layered, 'pooled_feature_mean', metric='adjacent_domain_oe', as_metric='adjacent_domain_oe_pooled',
                      result_key='adjacent_domain_contacts_pooled', **params)
    out = layered.operators['pooled_feature_mean'].run(context(tmp_path, 'pool'), {'values': objects}, params)
    return read_table(out.files['summary'])[0], out


def test_the_pooled_number_is_the_mean_of_every_finite_pixel_and_differs_from_the_equal_block_mean(tmp_path):
    # a long block of O/E 1.0 (90 pixels) and a short one of 3.0 (10 pixels): equal weight 2.0, every pixel once 1.2
    big_small = [(1.0, 90), (3.0, 10)]
    objects = [block_values(tmp_path, 'ES_1', 'ES', big_small), block_values(tmp_path, 'CN_1', 'CN', [(2.0, 50), (2.0, 50)])]
    summary, out = pool(tmp_path, objects)
    by_sample = summary.set_index('sample')
    assert by_sample.loc['ES_1', 'value'] == pytest.approx(1.2)
    assert np.mean([v for v, _ in big_small]) == pytest.approx(2.0)                # what the equal-block step writes beside it
    assert by_sample.loc['CN_1', 'value'] == pytest.approx(2.0)
    assert set(summary['metric']) == {'adjacent_domain_oe_pooled'} and set(summary['analysis']) == {'adjacent_domain_contacts_pooled'}
    assert by_sample.loc['ES_1', ['n_features', 'n_eligible', 'n_valid']].tolist() == [2, 2, 100]
    assert out.stats == {'n_rows': 2}


def test_a_block_with_no_finite_pixel_is_left_out_and_a_sample_with_none_has_no_number(tmp_path):
    objects = [block_values(tmp_path, 'ES_1', 'ES', [(1.0, 10), (np.nan, 0), (5.0, 10)]),
               block_values(tmp_path, 'CN_1', 'CN', [(np.nan, 0)])]
    summary, _ = pool(tmp_path, objects)
    by_sample = summary.set_index('sample')
    assert by_sample.loc['ES_1', 'value'] == pytest.approx(3.0) and by_sample.loc['ES_1', 'n_eligible'] == 2
    assert np.isnan(by_sample.loc['CN_1', 'value'])                                 # no value is better than a made-up one


def test_each_window_is_pooled_on_its_own_and_the_pair_table_reads_the_summary(tmp_path):
    objects = [block_values(tmp_path, f'{c}_{i}', c, [(v, 10), (v * 2, 30)], window=w)
               for w, v in ((200000, 1.0), (500000, 3.0)) for c in ('ES', 'CN') for i in (1,)]
    summary, out = pool(tmp_path, objects)
    assert sorted(set(summary['window_bp'])) == [200000, 500000] and len(summary) == 4
    assert 'pooled_feature_mean/adjacent_domain_contacts_pooled' in str(out.files['summary'])
    layered = shipped()
    summary_path = tmp_path / 'pooled_summary.parquet'
    summary.to_parquet(summary_path)
    paired = layered.operators['sample_pair_difference'].run(
        context(tmp_path, 'pairs'), {'values': [StepInput('p', 'metric_table', summary_path, None, {})]},
        defaults(layered, 'sample_pair_difference', value='adjacent_domain_oe_pooled', difference='abs_log2_ratio',
                 result_key='adjacent_domain_contacts_pooled'))
    table = read_table(paired.files['pairs'])[0]
    assert set(table['analysis']) == {'adjacent_domain_contacts_pooled'}            # apart from the equal-block pairs, by analysis
    assert sorted(set(table['window_bp'])) == [200000, 500000]


# -------------------------------------------------------------------------------- the verdict and the flag (the F-Q02-1 fixture)

POOLED = {'ES_1': 1.26, 'ES_2': 1.30, 'CN_1': 1.28, 'CN_2': 1.32}          # ES 1.28 -> CN 1.30: +1.6 %
EQUAL = {'ES_1': 1.22, 'ES_2': 1.28, 'CN_1': 1.33, 'CN_2': 1.37}           # ES 1.25 -> CN 1.35: +8.0 %


def rows_of(name, option):
    """The row spec of one reading in the measure's `summary:`: the one tagged with it, or the untagged primary row for the default."""
    rows = measure(name)['summary']['rows']
    declared = next((r for r in rows if r.get('reading') == f'pooling:{option}'), None) or next(r for r in rows if 'reading' not in r)
    return {**{k: v for k, v in declared.items() if k in ('table', 'where', 'value', 'contrast')}, 'by': ['condition']}


def tables(analyses=('site_pair_contacts', 'site_pair_contacts_equal_weight')):
    """The sample table; `analyses`: the analysis label of the pooled rows and of the equal-weight rows. loop_pileup labels both
    with the result_key of the measure ('site_pair_contacts'), the pair_contrast verdict of the equal-weight reading has its own."""
    rows = [dict(analysis=analysis, sample=s, condition=c, metric=metric, value=values[s])
            for analysis, metric, values in zip(analyses, ('pooled_observed_over_shifted_control', 'center_oe_over_shifted_control'),
                                                (POOLED, EQUAL))
            for s, c in SAMPLES.items()]
    return {'measure_loops/summary.tsv': pd.DataFrame(rows)}


def verdicts(pooled, equal):
    return pd.DataFrame([('ES', 'CN', 'site_pair_contacts', *pooled), ('ES', 'CN', 'site_pair_contacts_equal_weight', *equal)],
                        columns=['reference_condition', 'condition', 'analysis', 'verdict', 'strength'])


def flags_of(contrast, analyses=('site_pair_contacts', 'site_pair_contacts_equal_weight')):
    equal = rows_of('site_pair_contacts', 'equal_weight')
    equal['where'] = {**equal['where'], 'analysis': analyses[1]}                       # where the table labels the reading apart
    summary = {'rows': [rows_of('site_pair_contacts', 'pooled'), {'reading': 'pooling:equal_weight', **equal}]}
    _, contrasts = ms.summarize(tables(analyses), summary, measure='site_pair_contacts', reference_condition='ES', contrast=contrast)
    return set(x for x in str(contrasts[contrasts['reading'] == 'primary'].iloc[0]['flags']).split(';') if x)


def test_the_declared_rows_read_both_readings_of_the_sample_table():
    summary = {'rows': [rows_of('site_pair_contacts', 'pooled'),
                        {'reading': 'pooling:equal_weight', **rows_of('site_pair_contacts', 'equal_weight')}]}
    levels, contrasts = ms.summarize(tables(('site_pair_contacts',) * 2), summary, measure='site_pair_contacts', reference_condition='ES')
    assert list(dict.fromkeys(contrasts['reading'])) == ['primary', 'pooling:equal_weight']
    effect = contrasts.set_index('reading')['effect']
    assert effect['primary'] == pytest.approx(np.mean([1.28, 1.32]) - np.mean([1.26, 1.30]))
    assert effect['pooling:equal_weight'] == pytest.approx(np.mean([1.33, 1.37]) - np.mean([1.22, 1.28]))


def test_readings_judged_differently_flag_the_primary_and_readings_that_agree_do_not():
    differ = flags_of(verdicts(('within_replicate_variation', 'none'), ('beyond_replicate_variation', 'marginal')))
    assert {'reading_verdict_differs:pooling:equal_weight', 'not_robust:pooling:equal_weight'} <= differ
    assert 'reading_direction_differs:pooling:equal_weight' not in differ          # both rise: the difference is the verdict
    same = flags_of(verdicts(('within_replicate_variation', 'none'), ('within_replicate_variation', 'none')))
    assert not {f for f in same if f.startswith(('reading_', 'not_robust'))}      # (two samples a side: the mechanical flags stay)


def test_the_flag_fires_on_the_shape_the_pileup_table_really_has():
    both_labelled_alike = ('site_pair_contacts', 'site_pair_contacts')
    differ = flags_of(verdicts(('within_replicate_variation', 'none'), ('beyond_replicate_variation', 'marginal')), both_labelled_alike)
    assert 'reading_verdict_differs:pooling:equal_weight' in differ
