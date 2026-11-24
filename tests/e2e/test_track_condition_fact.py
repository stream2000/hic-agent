"""Q13 EC-b6 (core a298b8845): compartment_sign failed with KeyError 'condition' on the track of the control sample.

The engine copies a sample's facts (sample, condition, replicate) onto an output from its parent object, and the parent is
the one input object of the step or the object a for_each walks. A call that reads one matrix beside a gene annotation
(the pooled control's `reference_track.call`, with orientation_track=gene_density) has neither, so its track had a sample
and no condition; with a single control replicate the track of that sample is the same object (one reuse key), and
compartment_orientation read `obj.facts['condition']` of it. The call (eigs_cis) now names the condition of its matrix itself.
The cooler route stands for the .hic route: a .hic is converted to a cooler first, and the converted cooler takes the same
facts, so the step that makes the track sees one cooler either way (a plan test of the .hic route is in test_compartment_one_recipe).

A real run of the toy workspace (about 50 s): periodic and on demand (E2E). The operator-level check that stays in core is
tests/core/library/test_compartment.py::test_the_tracks_of_a_call_carry_the_condition_of_the_matrix_they_read, and the library-wide
class check is tests/core/library/test_fact_producers.py."""
import numpy as np
import pandas as pd
import pytest

from tests.helpers.engine import toy_workspace
from tests.helpers.external_sets import declaration

BIN = 50000


def one_control_replicate(raw):
    """C1 alone is the control: the reference is the sample itself (no pooled map to carry the condition), and T1 is the treated one."""
    raw['samples'] = {name: raw['samples'][name] for name in ('C1', 'T1')}


def genes(tmp_path):
    """A gene annotation of chrA with a density that varies bin to bin (TSS on the + strand), so it can orient E1."""
    rng = np.random.default_rng(3)
    rows = [('chrA', k * BIN + 100 + 10 * g, k * BIN + 5000, f'g{k}_{g}', 0, '+') for k in range(400)
            for g in range(int(rng.integers(0, 6)))]
    path = tmp_path / 'genes.bed'
    pd.DataFrame(rows).to_csv(path, sep='\t', header=False, index=False)
    return {'genes': declaration(path, 'gene_set', 'gene_bed', assembly='synth1')}


def run(tmp_path, measures):
    ws = toy_workspace(tmp_path, one_control_replicate)
    done = ws.compose(measures, params={'chroms': ['chrA'], 'orientation_track': 'gene_density', 'bin_size': BIN,
                              'compartment_depth_seeds': []},
                      external_sets=genes(tmp_path))
    return ws, done


def test_compartment_sign_runs_when_the_control_track_comes_from_a_call_beside_a_gene_annotation(tmp_path):
    ws, done = run(tmp_path, ['reference_pc1', 'compartment_sign'])
    assert not [e for e in done.get('errors') or [] if 'condition' in str(e)], done['errors']
    assert done['status'] == 'completed', done.get('errors')
    receipt = ws.store.read_receipt(done['run_id'])
    tracks = [oid for row in receipt['steps'] if row['operator'] == 'compartment_call' for oid in row['outputs']
              if oid.startswith('pc1-')]
    assert tracks
    for oid in tracks:
        facts = {k: v['value'] for k, v in ws.store.get(oid)['facts'].items()}
        assert facts.get('condition') in ('Control', 'Treatment'), (oid, facts.get('sample'))
