"""L24 (S3-6b): the summary step of a measure is planned on a dataset with one condition: its levels need no comparison. The operator
declares `without_control`; the planner gives the step the declared parameters in place of the ones that read the control (one of
them says why there is no contrast) instead of leaving the step out for want of a control nobody can give. A dataset with two
conditions plans the step as before. Nothing is keyed to a measure.

The measure here is chromosome_pair_enrichment, the Q10 measure: its change against the control is an optional add-on
(`needs_control: optional`), so the call has something to compute without a control and the step that reads one is what is left
out. A private copy of the asset repository gives it a `summary:` (it declares none on this base)."""
import copy
import shutil
from pathlib import Path

import pytest
import yaml

from hicagent.compiler import input_refs
from tests.core.engine.test_summary_step import render_queries
from tests.helpers.engine import one_sample, toy_workspace
from tests.helpers.library import copy_repository

MEASURE = 'chromosome_pair_enrichment'
SUMMARY = {'rows': [{'table': 'chromosome_pairs/pairs.tsv', 'value': 'oe', 'by': ['chrom1', 'chrom2', 'condition']}]}


def no_default_control(raw):
    one_sample(raw)
    del raw['defaults']['reference_condition']       # one condition, so no control to give (as Q10)


@pytest.fixture(scope='module')
def repository(tmp_path_factory):
    repo = copy_repository(tmp_path_factory.mktemp('declared') / 'assets')
    path = repo / 'sets/core/measures' / f'{MEASURE}.yaml'
    doc = yaml.safe_load(path.read_text())
    doc['summary'] = copy.deepcopy(SUMMARY)
    path.write_text(yaml.safe_dump(doc, sort_keys=False, width=10 ** 6))
    render_queries(repo)
    return repo


def planned(tmp_path, repository, change=None):
    repo = Path(shutil.copytree(repository, tmp_path / 'assets', ignore=shutil.ignore_patterns('deferred', '__pycache__', '.git')))
    ws = toy_workspace(tmp_path, change, assets_dir=repo)
    plan = ws.compose([MEASURE], plan_only=True, params={'chroms': ['chrA']})
    assert plan['status'] == 'completed', (plan.get('errors'), plan.get('needs'), plan.get('hint'))
    steps = ws.store.read_receipt(plan['run_id'])['expanded']
    return {s['params']['measure']: s for s in steps if s.get('operator') == 'measure_summary'}, plan


def test_a_one_condition_dataset_plans_the_summary_for_its_levels_and_says_there_is_no_second_condition(tmp_path, repository):
    summaries, _ = planned(tmp_path, repository, no_default_control)
    step = summaries[MEASURE]
    assert step['params']['reference_condition'] is None and step['params']['design'] == {} and step['params']['test'] == 'default'
    assert 'no second condition' in step['params']['no_contrast']
    assert not step['in'].get('contrast')
    assert [r for item in step['in']['tables'] for r in input_refs(item)]


def test_a_dataset_with_two_conditions_plans_the_summary_without_a_no_contrast_reason(tmp_path, repository):
    """S3-7 (a measure with no verdict step is summarized as its levels, with no control parameter) after S3-6b: the two-condition
    summary has the change table among its inputs and says nothing about a missing contrast."""
    summaries, _ = planned(tmp_path, repository)
    step = summaries[MEASURE]
    assert step['params']['reference_condition'] is None and not step['params'].get('no_contrast')
    assert step['params']['design'] == {} and step['params']['test'] == 'default'
