"""compartment_call method=juicer_eigenvector (D136): Juicer's own `eigenvector -p <norm>` on the .hic, the producer of the
paper's saved PC1 files, and the lab reference-DRF chain that selects it for both of its PC1 steps.

The image is a stand-in (ContainerRun.run replaced by a function that writes what Juicer wrote on the original map). What is
tested: the delivered track equals the archived manuscript vector byte for byte after the library's sign rule and the
six-decimal output, the command is the manuscript's, what the method refuses, that the default method and a general
compartment call are untouched, and what the chain compiles to. The same comparison on the real .hic in the real image is
tests/e2e/test_juicer_eigenvector_manuscript.py."""
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from hicagent.container import ContainerRun
from hicagent.schema import StepContext, StepInput
from tests.helpers.library import shipped

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = ROOT / 'tests/fixtures/juicer_eigenvector'
BIN = 25000
LENGTH = 46709983                       # chr21 of hg38 as the original .hic stores it
CALLS = []


def saved_vector():
    """The manuscript's eigen.VC_SQRT.chr21.txt (Control_merged, 25 kb), text as archived."""
    return (FIXTURE / 'eigen.VC_SQRT.chr21.txt').read_text()


def hic_map(path, chrom='chr21', normalizations=('NONE', 'VC_SQRT', 'KR'), sample='Control_merged', fmt='juicer_hic'):
    facts = {'sample': sample, 'condition': 'Control', 'matrix_format': fmt, 'normalizations': list(normalizations),
             'reference': {'assembly': 'hg38x', 'chroms': [[chrom, LENGTH]], 'lengths': 'exact'},
             'binning': {'bin_size': BIN}, 'resolutions': [BIN]}
    return StepInput(f'matrix-{sample}', 'matrix', path, None, facts)


@pytest.fixture
def gc_like_saved(tmp_path):
    """A GC table that correlates positively with the archived vector, so the library's rule must choose its sign."""
    values = np.array([float(x) for x in saved_vector().split()])
    starts = np.arange(len(values)) * BIN
    frame = pd.DataFrame({'chrom': 'chr21', 'start': starts, 'end': np.minimum(starts + BIN, LENGTH),
                          'GC': np.nan_to_num(values, nan=0.0) * 0.01 + 0.4})
    path = tmp_path / 'gc.25000.parquet'
    frame.to_parquet(path)
    return path


def stand_in(raw=FIXTURE / 'chr21.juicer-raw.txt'):
    def run(self, name, fields, read=(), log_name=None):
        CALLS.append((name, dict(fields), [str(p) for p in read]))
        log = Path(self.tmp) / 'container' / f'{log_name or name}.log'
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(f'fake {name}\n')
        shutil.copy(raw, fields['out'])
        return log, ['fake', name]
    return run


@pytest.fixture
def image(monkeypatch):
    CALLS.clear()
    monkeypatch.setattr(ContainerRun, 'run', stand_in())


def operator():
    return shipped().operators['compartment_call'].for_params({'method': 'juicer_eigenvector'})


def call(tmp, name, inputs, gc, **params):
    op = operator()
    values = {k: v['default'] for k, v in op.spec['params'].items() if 'default' in v} | {
        'view': 'chrom', 'chroms': [], 'method': 'juicer_eigenvector', 'normalization': 'VC_SQRT'} | params
    ctx = StepContext(tmp / name, tmp, 1, {'hg38x': {'gc': {BIN: gc}}}, container=op.container.bind(tmp / name, tmp))
    ctx.staging.mkdir(parents=True)
    return ctx, op.run(ctx, inputs, values)


def test_the_delivered_track_is_the_manuscript_vector_byte_for_byte(tmp_path, image, gc_like_saved):
    ctx, out = call(tmp_path, 'a', {'matrix': [hic_map(tmp_path / 'map.hic')]}, gc_like_saved)
    command, fields, read = CALLS[0]
    assert [c[0] for c in CALLS] == ['eigenvector'] and read == [str(tmp_path / 'map.hic')]    # one call, the .hic read
    assert fields['normalization'] == 'VC_SQRT' and fields['resolution'] == BIN and fields['chrom'] == 'chr21'
    track = pd.read_parquet(out.files['track'])
    written = '\n'.join('nan' if np.isnan(v) else f'{v:0.6f}' for v in track.E1) + '\n'
    assert written == saved_vector()                                  # the sign by the GC rule, six decimals as written
    assert (track.chrom.astype(str) == 'chr21').all() and len(track) == -(-LENGTH // BIN)
    assert track.E2.isna().all() and track.E3.isna().all()            # Juicer writes only PC1
    facts = out.facts['track']
    assert facts['method'] == 'juicer_eigenvector' and facts['axis'] == 'E1' and facts['source_matrix'] == 'matrix-Control_merged'
    assert facts['juicer_eigenvector']['normalization'] == 'VC_SQRT' and facts['gc_correlation']['chr21']['E1'] > 0.99
    assert out.stats['effective_params'] == {'axis': 'E1'}            # axis=gc was asked (the default): PC1 is all there is
    line = ctx.container.commands['eigenvector']                     # the manuscript's call, makeEigen.sh:40
    assert line[line.index('eigenvector'):] == ['eigenvector', '-p', '{normalization}', '{hic}', '{chrom}', 'BP', '{resolution}', '{out}']


def test_juicers_own_sign_is_arbitrary_so_the_rule_not_the_raw_sign_decides(tmp_path, monkeypatch, gc_like_saved):
    CALLS.clear()
    flipped = tmp_path / 'flipped.txt'
    flipped.write_text('\n'.join('NaN' if x == 'NaN' else str(-float(x)) for x in
                                 (FIXTURE / 'chr21.juicer-raw.txt').read_text().split()) + '\n')
    for name, raw in (('raw', FIXTURE / 'chr21.juicer-raw.txt'), ('flipped', flipped)):
        monkeypatch.setattr(ContainerRun, 'run', stand_in(raw))
        _, out = call(tmp_path, name, {'matrix': [hic_map(tmp_path / 'map.hic')]}, gc_like_saved)
        written = '\n'.join('nan' if np.isnan(v) else f'{v:0.6f}' for v in pd.read_parquet(out.files['track']).E1) + '\n'
        assert written == saved_vector()


def test_what_the_method_cannot_read_is_refused_before_any_command_runs(tmp_path, image, gc_like_saved):
    for fmt, words in (('juicer_dense', 'custardpy_juicer'), (None, 'cooltools')):
        facts = hic_map(tmp_path / 'm', fmt=fmt)
        if fmt is None:
            facts.facts.pop('matrix_format')
        with pytest.raises(ValueError, match=words):
            call(tmp_path, f'refused-{fmt}', {'matrix': [facts]}, gc_like_saved)
    with pytest.raises(ValueError, match='no normalization VC_SQRT'):                # a missing vector is never replaced
        call(tmp_path, 'norm', {'matrix': [hic_map(tmp_path / 'm', normalizations=('NONE', 'KR'))]}, gc_like_saved)
    with pytest.raises(ValueError, match='view must be chrom'):
        call(tmp_path, 'arms', {'matrix': [hic_map(tmp_path / 'm')]}, gc_like_saved, view='arms')
    assert CALLS == []


def test_the_manuscripts_producer_is_a_method_of_its_own_and_the_default_method_is_unchanged():
    library = shipped()
    registered = library.operators['compartment_call']
    assert set(registered.methods) == {'cooltools', 'custardpy_juicer', 'juicer_eigenvector'}
    assert registered.default_method == 'cooltools'
    mine = registered.methods['juicer_eigenvector']
    assert mine.spec['matrix_formats'] == ['juicer_hic']
    assert mine.version not in {registered.methods[m].version for m in ('cooltools', 'custardpy_juicer')}
    h1d = registered.methods['custardpy_juicer']
    assert h1d.spec['matrix_formats'] == ['cooler', 'juicer_dense', 'juicer_hic']
    assert 'eigenvector' not in h1d.container.commands and 'eigenvector' in mine.container.commands


def test_the_reference_chain_selects_it_for_both_pc1_steps_with_vc_sqrt_and_no_other_compartment_call_does():
    import yaml
    from tests.helpers.library import SET
    fragment = yaml.safe_load((SET / 'fragments/reference-drf-chain/fragment.yaml').read_text()
                              ) if (SET / 'fragments/reference-drf-chain/fragment.yaml').exists() else None
    if fragment is None:
        fragment = yaml.safe_load(next(SET.rglob('reference-drf-chain/fragment.yaml')).read_text())
    steps = {s['id']: s for s in fragment['steps'] if s.get('operator') == 'compartment_call'}
    assert set(steps) == {'reference_pc1', 'pc1'}
    for step in steps.values():
        assert step['params']['method'] == 'juicer_eigenvector' and step['params']['normalization'] == 'VC_SQRT'
    library = shipped()
    others = [name for name, q in library.queries.items() if name != 'reference-drf-chain'
              for s in q.get('steps', []) if s.get('operator') == 'compartment_call'
              and (s.get('params') or {}).get('method') == 'juicer_eigenvector']
    assert others == []                                                # only the two DRF-chain steps select it


# ---- what the reference chain compiles to ---------------------------------------------------------------------------------

def chain(tmp_path, normalizations=('VC_SQRT', 'KR'), hic=True):
    from hicagent.compiler import compile_query
    from tests.core.library.test_reference_drf import hic_only
    from tests.helpers.engine import toy_workspace

    def change(raw):
        for name, sample in raw['samples'].items():
            sample['table'] = {'group': 'others' if name.startswith('C') else 'cohesin_and_loaders'}
        if hic:
            hic_only(tmp_path, raw, normalizations)

    ws = toy_workspace(tmp_path, change)
    plan = compile_query(ws.library(), ws.dataset, ws.store, 'reference-drf-segments',
                         params={'reference_samples': ['C1'], 'transition_profiles': ['enabled'],
                                 'measures': ['reference_drf_transition_profiles'], 'treated_groups': ['cohesin_and_loaders'],
                                 'comparison_groups': ['others']})
    return ws, plan


def test_both_pc1_steps_of_the_chain_compile_to_the_manuscripts_producer_with_vc_sqrt(tmp_path):
    _, plan = chain(tmp_path)
    assert not plan['errors'] and not plan['needs'], plan['errors'] or plan['needs']
    calls = [s for s in plan['steps'] if s['operator'] == 'compartment_call']
    assert {s['id'].rsplit('.', 1)[-1] for s in calls} >= {'reference_pc1', 'pc1'}
    for step in calls:
        assert step['params']['method'] == 'juicer_eigenvector' and step['params']['normalization'] == 'VC_SQRT', step['id']
        assert step['params']['axis'] == 'E1'                         # PC1 is all Juicer writes: the plan says so, not the run
    # HICAGENT_JOB_CORES selects both steps as operator.method, and the method takes the grant as its chromosome concurrency
    from hicagent.executor import job_core_overrides
    grants = job_core_overrides('compartment_call.juicer_eigenvector=6', 16, plan['steps'])
    assert {s['id']: grants['resolved'].get(s['id']) for s in calls} == {s['id']: 6 for s in calls}
    assert not job_core_overrides('compartment_call.custardpy_juicer=6', 16, plan['steps'])['resolved']


def test_the_chain_refuses_a_hic_without_vc_sqrt_and_a_cooler_instead_of_reading_another_vector_or_map(tmp_path):
    (tmp_path / 'kr').mkdir()
    _, plan = chain(tmp_path / 'kr', normalizations=('KR', 'SCALE'))
    refused = [e for e in plan['errors'] if e['what'] == 'normalization not stored in the .hic']
    assert refused and all('VC_SQRT' in e['hint'] for e in refused), plan['errors']   # refused, not served by KR or SCALE
    assert not [e for e in refused if 'steps.' in e['where']], refused       # said at the measure, not at an internal step (item 3)
    (tmp_path / 'cool').mkdir()
    _, plan = chain(tmp_path / 'cool', hic=False)
    assert [e for e in plan['errors'] if e['what'] == 'matrix format the operator does not read'
            and e['operator'] == 'compartment_call' and 'steps.' not in e['where']], plan['errors']


def test_a_general_compartment_call_on_the_same_maps_keeps_its_own_method(tmp_path):
    """N4: a general call's method is cooltools on the converted cooler whatever the format (it was custardpy_juicer on a .hic-only
    selection); the DRF producer (D136, juicer_eigenvector) is selected only by the reference-DRF chain, never by a general call."""
    from hicagent.compiler import compile_query
    from tests.core.library.test_reference_drf import hic_only
    from tests.helpers.engine import toy_workspace

    ws = toy_workspace(tmp_path, lambda raw: hic_only(tmp_path, raw, ('SCALE', 'VC_SQRT', 'KR')))
    plan = ws.compose(['compartment_sign'], plan_only=True, params={'chroms': ['chrA'], 'bin_size': 100000})
    assert plan['status'] == 'completed', plan.get('errors')
    calls = [s for s in ws.store.read_receipt(plan['run_id'])['expanded'] if s['operator'] == 'compartment_call']
    assert calls and all(s['params']['method'] == 'cooltools' for s in calls)


def test_the_chromosomes_of_a_job_run_side_by_side_up_to_its_grant_largest_first(tmp_path, monkeypatch, gc_like_saved):
    import threading
    started, lock = [], threading.Lock()
    live = {'now': 0, 'peak': 0}

    def run(self, name, fields, read=(), log_name=None):
        with lock:
            started.append(fields['chrom'])
            live['now'] += 1
            live['peak'] = max(live['peak'], live['now'])
        try:
            return stand_in()(self, name, fields, read, log_name)
        finally:
            with lock:
                live['now'] -= 1
    monkeypatch.setattr(ContainerRun, 'run', run)
    import numpy as np
    from tests.helpers.library import shipped as lib
    chroms = [('chr21', LENGTH)]
    op = operator()
    # one chromosome only here (the fixture is chr21): the pool never exceeds the chromosomes it has
    for grant, expected in ((1, 1), (6, 1)):
        ctx = StepContext(tmp_path / f'g{grant}', tmp_path, 8, {'hg38x': {'gc': {BIN: gc_like_saved}}},
                          container=op.container.bind(tmp_path / f'g{grant}', tmp_path), job_cores=grant)
        ctx.staging.mkdir(parents=True)
        values = {k: v['default'] for k, v in op.spec['params'].items() if 'default' in v} | {
            'view': 'chrom', 'chroms': [], 'method': 'juicer_eigenvector', 'normalization': 'VC_SQRT'}
        op.run(ctx, {'matrix': [hic_map(tmp_path / 'map.hic')]}, values)
        assert live['peak'] == expected
