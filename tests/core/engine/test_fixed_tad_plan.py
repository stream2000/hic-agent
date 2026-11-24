"""Fixed endpoints take registered metadata without triggering a Hi-C conversion."""
from hicagent.schema import sha256_file
from tests.helpers.engine import toy_workspace


def test_fixed_tads_do_not_convert_or_pool_the_reference_hic(tmp_path, monkeypatch):
    hic = tmp_path / 'control.hic'
    hic.write_bytes(b'synthetic registration')
    bed = tmp_path / 'fixed.bed'
    bed.write_text('chrA\t50000\t250000\n')
    monkeypatch.chdir(tmp_path)

    def register(raw):
        control = raw['samples']['C1']['files']
        chromsizes = control.pop('mcool')['resolutions'][50000]['chromsizes']
        control['hic'] = dict(path=str(hic), sha256=sha256_file(hic), size=hic.stat().st_size,
                              mtime_ns=hic.stat().st_mtime_ns, resolutions=[50000],
                              normalizations=['VC_SQRT'], chromsizes=chromsizes)
        del raw['samples']['C2']

    ws = toy_workspace(tmp_path, register)
    params = dict(bin_size=50000, classification_mode='replicate_vote', tad_sets=['fixed'],
                  factor_groups={'treatment': ['Treatment']},
                  class_rules=[{'label': 'weakened', 'when': {'factor': 'treatment', 'op': 'gt'}}])
    external = dict(fixed=dict(path=str(bed), type='tad_set', adapter='boundary_table',
                              declare=dict(assembly='synth1', coordinate_system='0-based half-open',
                                           reference_members=['C1'], source='synthetic domains',
                                           condition='Control', cell='toy', role='fixed_reference_domains')))
    plan = ws.explain(query='boundary-replicate-vote-enrichment', params=params, external_sets=external)
    assert plan['status'] == 'ready', (plan['receipt'].get('errors'), [r for r in plan['decisions'] if r['required']])
    lines = '\n'.join(plan['receipt']['plan'])
    assert 'tad_endpoints(' in lines and 'insulation[custardpy_image](' in lines
    assert 'hic_to_cooler(' not in lines
    assert 'merge_replicates(' not in lines and 'rebalance_matrix(' not in lines
    # the CustardPy insulation jobs are listed with their measured per-job wall (coverage wave Q07: 15-30 min each)
    from hicagent.plan_cost import cost_lines
    rows = [row for row in plan['receipt']['plan_costs'] if row['operator'] == 'insulation']
    assert rows and {obs['host'] for obs in rows[0]['observations']} == {'bagpipe', 'bandoneon'}
    text = '\n'.join(cost_lines(plan['receipt']))
    assert 'insulation' in text and 'one chromosome at a time per job' in text and 'Observed' in text
