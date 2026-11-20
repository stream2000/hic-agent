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


def test_the_card_value_picks_the_rows_the_operator_writes(setup):
    """The measure's card_value.where must match the summary rows as written (the card said 'no rows of this
    measure' on every run: its metric filter did not match the operator's metric cell; 11-20)."""
    import importlib.util
    import yaml
    pile, _ = setup
    out, _, _ = pile('bnd')
    rows = pd.read_parquet(out.files['summary']).astype(str).to_dict('records')
    spec = importlib.util.spec_from_file_location('pileup_cards', SET / 'tools' / 'cards.py')
    cards = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cards)
    where = yaml.safe_load((SET / 'measures' / 'domain_rescaled_pileup.yaml').read_text())['card_value']['where']
    picked = [r for r in rows if cards._matches(r, where)]
    assert picked and {json.loads(r['metric'])[0] for r in picked} == {'domain_oe'}
