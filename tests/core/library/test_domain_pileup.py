"""domain_pileup: which domains are piled up and what the image is asked, without the image (behaviour of the operator,
not the numbers: those are the saved coolpup.py reference's).

- a boundary set is cut into the intervals between adjacent boundary starts within each view region of the expected table,
  a TAD set is used as it is; both go to coolpup.py as one three-column bed with a header, in the cooler's own chromosome names;
- shifted_controls runs `pileup` (seed, nshifts), cis_expected runs `pileup_expected` with the expected table and the view
  written as files, and says the shift parameters are not read;
- a window gives the w<window>/ subdirectory and the window_bp column."""
import csv
import io
import itertools
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from hicagent.library import load
from hicagent.schema import StepInput
from tests.helpers.library import SET, matrix_input, write_cooler

SIZE = 21


@pytest.fixture
def setup(tmp_path, monkeypatch):
    library = load(SET)
    operator = library.operators['domain_pileup']
    module = __import__(operator.run.__module__, fromlist=['run'])
    cool = write_cooler(tmp_path / 'map.cool', {'chr1': 60, 'chr2': 60}, lambda i, j, b: 100 / (1 + (j - i)), internal=False)
    tables = {
        'bnd': (pd.DataFrame({'chrom': ['chr1'] * 4 + ['chr2'] * 2, 'start': [1_000_000, 2_000_000, 2_500_000, 4_000_000, 1_000_000, 3_000_000],
                             'end': [1_025_000, 2_025_000, 2_525_000, 4_025_000, 1_025_000, 3_025_000]}), {}),
        'tad': (pd.DataFrame({'chrom': ['chr2', 'chr1', 'chr1'], 'start': [500_000, 1_500_000, 2_000_000], 'end': [900_000, 2_500_000, 3_000_000]}), {}),
        'exp': (pd.DataFrame({'region1': ['chr1'], 'region2': ['chr1'], 'dist': [0], 'balanced.avg': [1.0]}),
                {'view_regions': [['chr1', 0, 6_000_000, 'chr1'], ['chr2', 0, 6_000_000, 'chr2']], 'weight_column': 'weight'}),
    }
    monkeypatch.setattr(module, 'read_table', lambda path: tables[Path(path).name])
    seen = {'beds': [], 'commands': [], 'files': {}}
    counter = itertools.count()

    def run(name, fields, **kwargs):
        seen['commands'].append(name)
        if name.startswith('pileup'):
            text = Path(fields['bed']).read_text()
            assert csv.Sniffer().has_header(text)
            seen['beds'].append(pd.read_csv(io.StringIO(text), sep='\t'))
            if name == 'pileup_expected':
                seen['files'] = {k: Path(fields[k]).read_text() for k in ('expected', 'view')}
        elif name == 'dump':
            np.savetxt(fields['matrix'], np.full((SIZE, SIZE), 1.5), fmt='%.9g')
            Path(fields['info']).write_text(json.dumps({'n': len(seen['beds'][-1]), 'shape': [SIZE, SIZE]}))
        return tmp_path / 'command.log', []

    def pile(domains, expected=True, **override):
        work = tmp_path / f'w{next(counter)}'
        (work / 'staging').mkdir(parents=True)
        (work / 'tmp').mkdir()
        ctx = SimpleNamespace(tmp=work / 'tmp', staging=work / 'staging', nproc=1, container=SimpleNamespace(run=run))
        for name in ('bnd', 'tad', 'exp'):
            (tmp_path / name).write_text('')
        inputs = {'matrix': [matrix_input(cool, internal=False)],
                  'domains': [StepInput('dom', 'boundary_set' if domains == 'bnd' else 'tad_set', tmp_path / domains, None, {})],
                  'expected': [StepInput('exp', 'expected_table', tmp_path / 'exp', None, {})] if expected else []}
        params = {k: v['default'] for k, v in operator.spec['params'].items() if 'default' in v}
        params.update(override)
        out = operator.run(ctx, inputs, params)
        return out, work / 'staging', params

    return pile, seen


def test_a_boundary_set_is_cut_into_the_domains_between_adjacent_boundaries(setup):
    pile, seen = setup
    out, staging, _ = pile('bnd')
    assert seen['commands'] == ['pileup', 'dump']
    assert seen['beds'][0].values.tolist() == [['chr1', 1_000_000, 2_000_000], ['chr1', 2_000_000, 2_500_000],
                                               ['chr1', 2_500_000, 4_000_000], ['chr2', 1_000_000, 3_000_000]]
    summary = pd.read_parquet(out.files['summary'])
    assert set(summary.annotation) == {'all'} and set(summary.n_features) == {4} and set(summary.n_eligible) == {4}
    assert {json.loads(m)[0] for m in summary.metric} == {'domain_oe', 'center_oe'}
    assert 'window_bp' not in summary and (staging / 'result/domain_pileup/S1/summary.parquet').exists()


def test_a_tad_set_is_piled_as_it_is_sorted_and_chromosomes_can_be_restricted(setup):
    pile, seen = setup
    pile('tad', chroms=['chr1'])
    assert seen['beds'][0].values.tolist() == [['chr1', 1_500_000, 2_500_000], ['chr1', 2_000_000, 3_000_000]]


def test_cis_expected_hands_the_expected_and_the_view_to_coolpup_and_names_the_unread_parameters(setup):
    pile, seen = setup
    out, _, _ = pile('tad', expected_model='cis_expected')
    assert seen['commands'] == ['pileup_expected', 'dump']
    assert 'balanced.avg' in seen['files']['expected'] and seen['files']['view'].splitlines()[0] == 'chr1\t0\t6000000\tchr1'
    assert set(out.stats['unused_params']) == {'nshifts', 'minshift', 'maxshift', 'seed'}


def test_cis_expected_without_the_expected_table_is_refused_and_so_is_an_unknown_model(setup):
    pile, _ = setup
    with pytest.raises(ValueError, match='needs the sample'):
        pile('tad', expected=False, expected_model='cis_expected')
    with pytest.raises(ValueError, match='expected_model is'):
        pile('tad', expected_model='other')


def test_a_window_gives_its_own_subdirectory_and_the_window_column(setup):
    pile, _ = setup
    out, staging, _ = pile('bnd', window=500_000)
    assert (staging / 'result/domain_pileup/w500000/S1/summary.parquet').exists()
    assert pd.read_parquet(out.files['pileups']).window_bp.eq(500_000).all()


def test_plot_uses_the_delivered_cells_and_keeps_insulation_windows_separate(setup, tmp_path):
    from tests.helpers.library import context, shipped

    pile, _, = setup
    inputs = []
    for window in (500_000, 800_000):
        out, _, _ = pile('bnd', window=window)
        inputs.append(StepInput(str(window), 'metric_table', out.files['pileups'], None, {}))
    ctx = context(tmp_path, 'plot')
    plot = shipped().operators['plot_domain_pileup'].run(
        ctx, {'cells': inputs}, {'name': 'domains', 'formats': ['png']})
    drawn = pd.read_parquet(plot.files['figure'])
    assert plot.stats['n_panels'] == 2
    assert (ctx.staging / 'result/plots/domains.png').stat().st_size > 0
    pd.testing.assert_frame_equal(drawn, pd.concat([pd.read_parquet(obj.path) for obj in inputs], ignore_index=True))


def test_cis_expected_passes_a_typed_view_for_numeric_chromosomes(tmp_path, monkeypatch):
    import runpy
    import sys

    import bioframe
    from tests.helpers.library import shipped

    view, bed, expected = (tmp_path / name for name in ('view.bed', 'domains.bed', 'expected.tsv'))
    view.write_text('1\t0\t800000\t1\n')
    bed.write_text('chrom\tstart\tend\n1\t210000\t330000\n')
    expected.write_text('region1\tregion2\tdist\tbalanced.avg\n1\t1\t2\t4.0\n')
    cool = write_cooler(tmp_path / 'map.cool', {'1': 80}, lambda i, j, b: 10 + i * 0,
                        resolution=10_000, internal=False)
    seen = []

    def pileup(clr, domains, *, view_df, expected_df, **params):
        assert bioframe.is_viewframe(view_df)
        assert view_df.values.tolist() == [['1', 0, 800000, '1']]
        assert expected_df.region1.tolist() == expected_df.region2.tolist() == domains.chrom.tolist() == ['1']
        assert clr.chromnames == ['1']
        assert params['local'] and params['rescale'] and params['min_diag'] == 2
        return 'piled'

    monkeypatch.setitem(sys.modules, 'coolpuppy.coolpup', SimpleNamespace(pileup=pileup))
    monkeypatch.setitem(sys.modules, 'coolpuppy.lib.io', SimpleNamespace(save_pileup_df=lambda *args: seen.append(args)))
    op = shipped().operators['domain_pileup']
    script = Path(op.run.__code__.co_filename).with_name('coolpup_expected.py')
    command = op.container.commands['pileup_expected']
    fields = dict(script=script, cool=cool, bed=bed, expected=expected, view=view, weight='weight',
                  rescale_size=21, rescale_flank=1, ignore_diags=2, out=tmp_path / 'result.clpy')
    assert command[0] == 'python'
    monkeypatch.setattr(sys, 'argv', [str(arg).format_map(fields) for arg in command[1:]])
    runpy.run_path(str(script), run_name='__main__')
    assert seen == [(str(fields['out']), 'piled')]
