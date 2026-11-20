"""C-LIB-1 domain pileups: the same inputs and seed give the same pileups.tsv whatever the cores the job was given.

The image is replaced by a stand-in that reads the shipped command line of `pileup` (assets/operators/
compartment_domain_pileup.yaml) and behaves as coolpup.py did on the fig6 runs of 2026-11-17: with `-p 2` or more the
random control shifts of a domain depend on which pool worker takes it (here: on the order the processes come), with
`-p 1` they follow the seed only. The operator must keep every class in its own single-process run."""
import json
import threading
from pathlib import Path
from types import SimpleNamespace

import cooler
import numpy as np
import pandas as pd

from hicagent.schema import StepInput
from tests.helpers.library import defaults, shipped, write_cooler

SIZE = 99


class StandInImage:
    """coolpup.py --local --rescale and the dump script: the pileup of a class is the mean over its domains of the
    domain's observed mean count over the mean of `nshifts` shifted control blocks; the near-diagonal band is 0."""
    arrivals = 0
    lock = threading.Lock()

    def __init__(self, tmp, template):
        self.tmp, self.template, self.piles = Path(tmp), template, {}

    def error(self, message, log):
        return RuntimeError(message)

    def run(self, name, fields, read=(), log_name=None):
        log = self.tmp / f'{log_name or name}.log'
        log.write_text('stand-in\n')
        if name == 'pileup':
            workers = int(self.template[self.template.index('-p') + 1])
            with StandInImage.lock:
                StandInImage.arrivals += 1
                arrival = StandInImage.arrivals if workers > 1 else 0          # the scheduling order a pool adds
            clr = cooler.Cooler(str(fields['cool']))
            rng = np.random.default_rng([int(fields['seed']), arrival])
            ratios = []
            domains = pd.read_csv(fields['bed'], sep='\t', header=0)   # the header row the operator writes, as coolpuppy reads it
            for chrom, start, end in domains.itertuples(index=False, name=None):
                size = end - start
                observed = clr.matrix(balance=False).fetch(f'{chrom}:{start}-{end}').mean()
                shifts = rng.integers(int(fields['minshift']), int(fields['maxshift']), int(fields['nshifts']))
                limit = int(clr.chromsizes[chrom])
                controls = [clr.matrix(balance=False).fetch(f'{chrom}:{min(start + s, limit - size)}-{min(start + s, limit - size) + size}').mean() for s in shifts]
                ratios.append(observed / np.mean(controls))
            self.piles[Path(fields['out'])] = (float(np.mean(ratios)), len(domains))
        elif name == 'dump':
            value, n = self.piles[Path(fields['clpy'])]
            matrix = np.full((SIZE, SIZE), value)
            matrix[np.abs(np.subtract.outer(np.arange(SIZE), np.arange(SIZE))) < 2] = np.nan
            np.savetxt(fields['matrix'], matrix, fmt='%.9g')
            Path(fields['info']).write_text(json.dumps({'n': n, 'shape': [SIZE, SIZE]}))
        return log, ['stand-in', name]


def synthetic_inputs(tmp_path):
    def counts(i, j, b):
        rng = np.random.default_rng(5)
        noise = rng.uniform(0.8, 1.2, (len(b), len(b)))
        return 500 / (1 + (j - i)) * noise[i, j]
    path = write_cooler(tmp_path / 'map.cool', {'chrA': 60, 'chrB': 60}, counts, internal=False)
    rows = [(c, s, s + 600000, 'StrongA' if k % 2 else 'WeakB') for c in ('chrA', 'chrB')
            for k, s in enumerate(range(1000000, 5000000, 700000))]
    table = tmp_path / 'annotations.tsv'
    pd.DataFrame(rows, columns=['chrom', 'start', 'end', 'annotation']).to_csv(table, sep='\t', index=False)
    matrix = StepInput('mat-S1', 'matrix', path, None, {'sample': 'S1', 'condition': 'Control'})
    return matrix, StepInput('met-annotations', 'metric_table', table, None, {})


def pile(tmp_path, name, nproc, template=None):
    lib = shipped()
    operator = lib.operators['compartment_domain_pileup']
    template = template or operator.spec['container']['commands']['pileup']
    work = tmp_path / name
    (work / 'staging').mkdir(parents=True)
    (work / 'tmp').mkdir()
    ctx = SimpleNamespace(tmp=work / 'tmp', staging=work / 'staging', nproc=nproc, container=StandInImage(work / 'tmp', template))
    matrix, annotations = synthetic_inputs(tmp_path)
    params = defaults(lib, 'compartment_domain_pileup', classes=['StrongA', 'WeakB'], chroms=['chrA', 'chrB'])
    out = operator.run(ctx, {'matrix': [matrix], 'annotations': [annotations]}, params)
    return (Path(out.files['pileups']).with_suffix('.tsv').read_bytes(), Path(out.files['summary']).with_suffix('.tsv').read_bytes(),
            out.stats['windows_piled'])


def test_the_same_inputs_and_seed_give_the_same_pileups_at_any_number_of_cores(tmp_path):
    one = pile(tmp_path, 'one', 1)
    assert one[2] and all(n >= 3 for n in one[2].values()), one[2]                    # both classes were piled
    for name, nproc in (('two-a', 2), ('two-b', 2), ('four', 4)):
        again = pile(tmp_path, name, nproc)
        assert again == one, f'the pileups differ between 1 and {nproc} cores at the same seed'
    # the stand-in is faithful to the failure: coolpup.py with a pool of workers (-p 2) is not repeatable
    pool = [c if c != '1' else '2' for c in shipped().operators['compartment_domain_pileup'].spec['container']['commands']['pileup']]
    assert pile(tmp_path, 'pool-a', 1, pool)[0] != pile(tmp_path, 'pool-b', 1, pool)[0]
