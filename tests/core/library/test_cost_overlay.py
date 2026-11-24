"""A set adds the measured observations of its own hosts and runs to the cost an operator of a set it requires declares
(`costs/<operator>.yaml`): the core operator keeps the basis and the `when`, the lab's file holds the run records. The
observations are no part of the operator's version."""
import pytest
import yaml

from hicagent.library import load
from hicagent.library.sets import SetError, assemble_sources

from tests.helpers.library import copy_repository

OBSERVATION = {'wall_s': [10, 20], 'cores': 1, 'host': 'labhost', 'workload': 'one map', 'source': 'lab/run/receipt.json',
               'reference_only': True}


def library(tmp_path, name, sets, edit=None):
    repo = copy_repository(tmp_path / f'assets-{name}')
    if edit:
        edit(repo)
    return load(assemble_sources(repo, sets, tmp_path / f'tree-{name}'))


def write_overlay(repo, operator, doc, file='lab'):
    path = repo / 'sets' / file / 'costs' / f'{operator}.yaml'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(doc))


def test_the_observations_of_a_requiring_set_join_the_cost_of_a_core_operator_and_change_no_version(tmp_path):
    def add(repo):
        write_overlay(repo, 'hiccups_loops', {'observations': [OBSERVATION]})
    core = library(tmp_path, 'core', ['core'])
    lab = library(tmp_path, 'lab', ['core', 'lab'], add)
    base = core.operators['hiccups_loops'].spec['cost']
    joined = lab.operators['hiccups_loops'].spec['cost']
    assert joined['basis'] == base['basis']
    assert joined['observations'] == [*base.get('observations', []), OBSERVATION]
    assert core.operators['hiccups_loops'].version == lab.operators['hiccups_loops'].version


def test_a_core_operator_declares_no_run_of_the_lab(tmp_path):
    core = library(tmp_path, 'core', ['core'])
    rows = [row for op in core.operators.values()
            for cost in [op.spec.get('cost') or {}, *(m.get('cost') or {} for m in (op.spec.get('methods') or {}).values())]
            for row in cost.get('observations') or []]
    assert rows == []


def test_the_lab_set_holds_the_observations_the_core_operators_lost(tmp_path):
    lab = library(tmp_path, 'lab', ['core', 'lab'])
    for name in ('hic_to_cooler', 'hiccups_loops', 'trans_gaussian_hmm', 'loop_pileup'):
        cost = lab.operators[name].spec['cost']
        assert cost['basis'] and cost['observations'], name
    juicer = lab.operators['compartment_call'].methods['custardpy_juicer'].spec['cost']
    assert juicer['observations'] and all(row['source'] for row in juicer['observations'])


def test_a_method_cost_takes_the_observations_of_its_method(tmp_path):
    def add(repo):
        write_overlay(repo, 'compartment_call', {'methods': {'cooltools': {'observations': [OBSERVATION]}}})
        spec_path = repo / 'sets/core/operators/structure_overview.yaml'
        doc = yaml.safe_load(spec_path.read_text())
        doc['operators']['compartment_call']['methods']['cooltools']['cost'] = {'basis': 'Synthetic basis'}
        spec_path.write_text(yaml.safe_dump(doc))
    lab = library(tmp_path, 'lab', ['core', 'lab'], add)
    assert lab.operators['compartment_call'].methods['cooltools'].spec['cost']['observations'] == [OBSERVATION]


@pytest.mark.parametrize('doc, message', [
    ({'observations': [OBSERVATION]}, 'declares no cost'),
    ({'methods': {'nope': {'observations': [OBSERVATION]}}}, 'no method'),
    ({'rows': []}, 'unknown key'),
])
def test_an_overlay_without_a_cost_to_explain_it_is_refused(tmp_path, doc, message):
    operator = 'count_table_to_gene_table' if 'observations' in doc else 'compartment_call'
    with pytest.raises(ValueError, match=message):
        library(tmp_path, 'bad', ['core', 'lab'], lambda repo: write_overlay(repo, operator, doc))


def test_an_overlay_for_an_operator_the_set_cannot_see_is_refused(tmp_path):
    with pytest.raises(SetError, match='no_such_operator'):
        library(tmp_path, 'scope', ['core', 'lab'], lambda repo: write_overlay(repo, 'no_such_operator', {'observations': []}))
