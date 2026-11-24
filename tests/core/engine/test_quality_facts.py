"""The quality facts of a product (hicagent.quality, DESIGN-QUALITY §2): `Contract.quality` and its readers, from synthetic
coolers and .hic files and from object records. The record is read-time: with `quality.yaml` in or out of the library the same
plans have the same operator versions, steps, parameters and reuse keys."""
import math

import cooler
import numpy as np
import pandas as pd
import pytest
import yaml

from hicagent import contract, quality
from tests.core.engine.test_readings_rule import CHROMS, digest
from tests.helpers.engine import toy_workspace
from tests.helpers.hic_file import write_hic
from tests.helpers.library import copy_repository, shipped


def cooler_with(path, weights, converged, tol=1e-5, chroms=None):
    """A cooler of `chroms` ({name: bins}; default one chromosome of len(weights) bins) with a weight column and the
    attributes cooler balance leaves on it."""
    chroms = chroms or {'chr1': len(weights)}
    bins = pd.concat([pd.DataFrame({'chrom': c, 'start': np.arange(n) * 1000, 'end': (np.arange(n) + 1) * 1000})
                      for c, n in chroms.items()], ignore_index=True)
    bins['chrom'] = pd.Categorical(bins.chrom, categories=list(chroms))
    bins['weight'] = weights
    pixels = pd.DataFrame({'bin1_id': [0], 'bin2_id': [0], 'count': [3]})
    cooler.create_cooler(str(path), bins, pixels, ordered=True, columns=['count'], dtypes={'count': int})
    import h5py
    with h5py.File(path, 'r+') as h5:
        h5['bins']['weight'].attrs.update({'converged': converged, 'tol': tol})
    return path


def of_cooler(path, attrs):
    return contract.Contract(sample='S', format='cool', bin_size=1000, weights={'weight': attrs},
                             chroms=contract.chrom_records({'chr1': 1000}), file={'path': str(path)},
                             layer={'path': str(path), 'internal': ''})


def test_a_cooler_balance_that_did_not_converge_is_recorded_with_its_tolerance_and_nothing_else_is_made_up(tmp_path):
    path = cooler_with(tmp_path / 'a.cool', [1.0, 2.0, np.nan, 1.5], converged=False, tol=1e-4)
    found = of_cooler(path, {'converged': False, 'tol': 1e-4}).quality['converged']['weight']
    assert found == {'value': False, 'tol': 1e-4, 'iterations': None, 'method': 'ICE', 'cap_reached': None}
    ok = of_cooler(path, {'converged': True, 'tol': 1e-5, 'iterations': 42}).quality['converged']['weight']
    assert (ok['value'], ok['iterations']) == (True, 42)
    assert contract.Contract(sample='S').quality == {}          # no weights: nothing is recorded


def test_the_finite_fraction_of_a_weight_column_is_counted_on_the_grid_asked_for(tmp_path):
    path = cooler_with(tmp_path / 'b.cool', [1.0, np.nan, 2.0, np.nan, 1.0, 1.0, 1.0], converged=True,
                       chroms={'chr1': 4, 'chr2': 3})
    c = of_cooler(path, {'converged': True})
    c.chroms = contract.chrom_records({'chr1': 4000, 'chr2': 3000})
    whole = c.finite_fraction('weight')
    assert (whole['n_bins'], whole['n_finite'], whole['value']) == (7, 5, 5 / 7)
    assert whole['grid'] == {'bin_size': 1000, 'chroms': ['chr1', 'chr2']}
    one = c.finite_fraction('weight', chroms=['2'])           # the one spelling rule: 2 is chr2
    assert (one['value'], one['grid']['chroms'], one['per_unit']) == (1.0, ['chr2'], {'chr2': 1.0})
    assert c.finite_fraction('weight', chroms=['chrX']) is None
    assert c.finite_fraction('KR') is None                    # a column the layer does not hold


@pytest.mark.parametrize('version', [8, 9])
def test_the_finite_fraction_of_a_hic_vector_is_read_from_its_block(tmp_path, version):
    path = tmp_path / f'v{version}.hic'
    write_hic(path, chroms=[('chr1', 400000), ('chr2', 300000)], resolutions=[100000], version=version,
              vectors={100000: {'KR': [1, 2]}},
              values={('KR', 100000, 1): [1.0, math.nan, 2.0, 1.5], ('KR', 100000, 2): [1.0, 1.0, 1.0]})
    c = contract.Contract(sample='S', format='hic', bin_size=100000, file={'path': str(path)},
                          chroms=contract.chrom_records({'chr1': 400000, 'chr2': 300000}))
    whole = c.finite_fraction('KR')
    assert (whole['n_bins'], whole['n_finite']) == (7, 6)
    assert c.finite_fraction('KR', chroms=['chr1'])['value'] == 3 / 4
    assert c.finite_fraction('KR', chroms=['chr2'])['value'] == 1.0          # a fully finite vector
    assert c.finite_fraction('VC') is None and c.finite_fraction('KR', bin_size=50000) is None
    assert c.quality == {}                                     # a stored vector has no convergence flag


def identity(operator, output, stats=None, **facts):
    return {'object_id': 'x-1', 'type': 'metric_table', 'facts': {k: {'value': v} for k, v in facts.items()},
            'provenance': {'operator': operator, 'output': output, 'stats': stats or {}}}


def test_a_computed_object_takes_the_facts_its_producer_declares_from_its_own_stats_and_facts():
    table = shipped().quality['facts']
    signal = contract.of_identity(identity('bin_signal', 'bins', {'fraction_covered': 0.25}), quality=table)
    assert signal.quality == {'finite_fraction': {'value': 0.25, 'from': 'stats.fraction_covered'}}
    fits = contract.of_identity(identity('trans_gaussian_hmm', 'fits', fit_diagnostics=[{'converged': True}]), quality=table)
    assert fits.quality['converged'] == {'value': [{'converged': True}], 'from': 'fact.fit_diagnostics'}
    track = contract.of_identity(identity('compartment_call', 'track', gc_correlation={'chr1': 0.4, 'chr2': 0.02}), quality=table)
    assert track.quality == {'orientation': {'rho': {'gc_correlation': {'chr1': 0.4, 'chr2': 0.02}}, 'unit': 'region'}}
    # another operator, or no table: nothing is said
    assert contract.of_identity(identity('expected', 'expected', {'fraction_covered': 1}), quality=table).quality == {}
    assert contract.of_identity(identity('bin_signal', 'bins', {'fraction_covered': 0.25})).quality == {}


def test_the_shipped_quality_yaml_declares_facts_and_requires_and_the_library_checks_refuse_a_wrong_fact():
    lib = shipped()
    assert set(lib.quality) == {'facts', 'requires'}
    outputs = {'bin_signal': {'bins'}, 'trans_gaussian_hmm': {'fits', 'bins'}}
    checks = {'pc1_orientation'}

    def refused(table, text):
        found = quality.facts_problems(table, outputs, checks)
        assert len(found) == 1 and text in found[0], found

    refused({'nope.bins': {'converged': {'from': 'stats', 'key': 'k'}}}, "no operator 'nope'")
    refused({'bin_signal.rows': {'converged': {'from': 'stats', 'key': 'k'}}}, "no output 'rows'")
    refused({'bin_signal.bins': {'resolution_supported': {}}}, "no fact 'resolution_supported'")
    refused({'bin_signal.bins': {'finite_fraction': {'from': 'stats'}}}, 'names a key')
    refused({'bin_signal.bins': {'finite_fraction': {'from': 'file', 'key': 'k'}}}, 'from is one of')
    refused({'bin_signal.bins': {'finite_fraction': {'from': 'stats', 'key': 'k', 'tol': 1}}}, "no key 'tol'")
    refused({'bin_signal.bins': {'orientation': {'rho_from': ['gc'], 'unit': 'region', 'result_from': {'check': 'x'}}}},
            'result_from')
    refused({'bin_signal.bins': {'orientation': {'rho_from': 'gc', 'unit': 'region'}}}, 'rho_from')
    assert quality.facts_problems({'bin_signal.bins': {'orientation': {
        'rho_from': ['gc'], 'unit': 'region', 'result_from': {'check': 'pc1_orientation'}}}}, outputs, checks) == []
    assert quality.quality_problems({'facts': {}, 'requires': []}, outputs, checks)      # requires: needs the generic check
    assert quality.quality_problems({'facts': {}, 'requires': []}, outputs, {'quality'}) == []


def test_a_library_with_a_wrong_quality_yaml_does_not_load(tmp_path):
    repo = copy_repository(tmp_path / 'assets')
    path = repo / 'sets/core/quality.yaml'
    doc = yaml.safe_load(path.read_text())
    doc['facts']['bin_signal.bins']['finite_fraction']['key'] = 3
    path.write_text(yaml.safe_dump(doc))
    with pytest.raises(ValueError, match='quality facts'):
        toy_workspace(tmp_path, assets_dir=repo).library()


def test_the_same_plans_with_and_without_quality_yaml_have_the_same_operator_versions_steps_and_reuse_keys(tmp_path):
    measures = [['compartment_strength', 'loop_strength'], ['boundary_count_change'], ['site_pair_contacts']]
    runs = {}
    for name, strip in (('with', False), ('without', True)):
        repo = copy_repository(tmp_path / name / 'assets')
        if strip:
            (repo / 'sets/core/quality.yaml').unlink()
            manifest = repo / 'sets/core/assetset.yaml'
            manifest.write_text(''.join(line for line in manifest.read_text().splitlines(True)
                                        if not line.startswith('quality:')))
        ws = toy_workspace(tmp_path / name, assets_dir=repo)
        assert bool(ws.library().manifest.get('quality')) is (not strip)
        runs[name] = ({n: o.version for n, o in ws.library().operators.items()},
                      [digest(ws.compose(asked, plan_only=True, params={**CHROMS, 'bin_size': 50000})) for asked in measures])
    assert runs['with'] == runs['without']
    assert runs['with'][0] and any(d['steps']['total'] for d in runs['with'][1])
