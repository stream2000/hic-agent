"""Juicer Arrowhead exits 0 and prints `0 domains written to file: <dir>/<res>_blocks.bedpe`, writing no file, when it
finds no domain in a map (Q03 on 73b14b99: HCT116_RAD21mAC_ctrl_r6, KR present at 25 kb). The call is an empty call
set of that replicate, stated with its count; the pool goes on over the other replicates; a pooled call fails only when
every replicate gives 0 (naming each); a real failure (non-zero exit, or no file and no `0 domains` line) still fails."""
import json
import stat
import sys

import pytest

from hicagent.delivery_summary import run_stated_limits
from hicagent.library.load import module_at
from tests.helpers.library import SET

each = module_at(SET / 'operators/arrowhead_domains.py')
pooled = module_at(SET / 'operators/arrowhead_pooled.py')

FAKE_JAVA = '''#!{python}
import sys
from pathlib import Path
args = sys.argv[1:]
hic, out = Path(args[-2]), Path(args[-1])
res = args[args.index('-r') + 1]
if hic.name.startswith('boom'):
    print('Exception in thread "main" java.lang.NullPointerException'); sys.exit(1)
if hic.name.startswith('silent'):
    sys.exit(0)
if hic.name.startswith('zero'):
    print('Using', 'KR', 'normalization')
    print('0 domains written to file: ' + str(out / (res + '_blocks.bedpe')))
    sys.exit(0)
out.mkdir(parents=True, exist_ok=True)
rows = [('chr1', 100000, 200000), ('chr1', 300000, 500000)] if hic.name.startswith('a') else [('chr1', 100000, 200000), ('chr2', 0, 100000)]
(out / (res + '_blocks.bedpe')).write_text('#chr1\\tx1\\tx2\\tchr2\\ty1\\ty2\\tname\\tscore\\tstrand1\\tstrand2\\tcolor\\tcorner_score\\tuVarScore\\tlVarScore\\tupSign\\tloSign\\n'
    + ''.join(f'{{c}}\\t{{a}}\\t{{b}}\\t{{c}}\\t{{a}}\\t{{b}}\\t.\\t0\\t.\\t.\\t0,0,0\\t1.5\\t2\\t3\\t4\\t5\\n' for c, a, b in rows))
print(f'{{len(rows)}} domains written to file: ' + str(out / (res + '_blocks.bedpe')))
'''


def _java(tmp_path, monkeypatch):
    path = tmp_path / 'bin' / 'java'
    path.parent.mkdir()
    path.write_text(FAKE_JAVA.format(python=sys.executable))
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv('PATH', f'{path.parent}:/usr/bin:/bin')


def _hic(tmp_path, sample, name):
    path = tmp_path / name
    path.write_bytes(b'h')
    return {'object_id': f'hic-{sample}', 'type': 'hic_file', 'path': str(path),
            'facts': {'sample': sample, 'condition': 'ctrl', 'resolutions': [25000], 'normalizations': ['KR'],
                      'reference': {'chroms': [['chr1', 1_000_000], ['chr2', 500_000]]}}}


def _job(tmp_path, slot, hics):
    work, out = tmp_path / 'work', tmp_path / 'out'
    work.mkdir(), out.mkdir()
    job = {'params': {'resolution': 25000, 'normalization': 'KR', 'matrix_size': 2000, 'chroms': []},
           'inputs': {slot: hics}, 'tmp': str(work), 'output_dir': str(out), 'nproc': 1, 'result': str(tmp_path / 'result.json')}
    (tmp_path / 'job.json').write_text(json.dumps(job))
    return tmp_path / 'job.json'


def _result(tmp_path):
    return json.loads((tmp_path / 'result.json').read_text())


def test_method_each_turns_a_call_with_zero_domains_into_an_empty_stated_call_set(tmp_path, monkeypatch):
    _java(tmp_path, monkeypatch)
    each.main(_job(tmp_path, 'hic', [_hic(tmp_path, 'ctrl_r6', 'zero_r6.hic')]))
    result = _result(tmp_path)
    assert result['stats']['n_domains'] == 0
    [note] = result['stats']['data_notes']
    assert note == ('Arrowhead gave 0 domains for ctrl_r6 at 25 kb (Arrowhead exit 0, `0 domains written`): '
                    'its call set is empty.')
    assert run_stated_limits({'dataset_notes': [note]}) == [note]
    assert result['facts']['domains']['derivation']['n_domains'] == 0
    table = (tmp_path / 'out' / result['files']['domains']).read_text().splitlines()
    assert table == ['chrom\tstart\tend\tcorner_score\tuvar\tlvar\tusign\tlsign']


def test_a_call_with_domains_is_unchanged_no_note_and_no_new_fact(tmp_path, monkeypatch):
    _java(tmp_path, monkeypatch)
    each.main(_job(tmp_path, 'hic', [_hic(tmp_path, 'ctrl_r1', 'a1.hic')]))
    result = _result(tmp_path)
    assert result['stats']['n_domains'] == 2 and 'data_notes' not in result['stats']
    assert 'n_domains' not in result['facts']['domains']['derivation']


def test_the_pool_goes_on_without_the_replicate_with_zero_domains_and_says_so(tmp_path, monkeypatch):
    _java(tmp_path, monkeypatch)
    hics = [_hic(tmp_path, 'ctrl_r1', 'a1.hic'), _hic(tmp_path, 'ctrl_r2', 'b2.hic'), _hic(tmp_path, 'ctrl_r6', 'zero_r6.hic')]
    pooled.main(_job(tmp_path, 'hics', hics))
    result = _result(tmp_path)
    assert result['stats']['n_domains'] == 3 and result['stats']['calls_per_replicate'] == {'ctrl_r1': 2, 'ctrl_r2': 2, 'ctrl_r6': 0}
    assert result['facts']['domains']['pooled']['empty_replicates'] == ['ctrl_r6']
    [note] = result['stats']['data_notes']        # one of three: not more than half, so no thin-basis line
    assert note.startswith('Arrowhead gave 0 domains for ctrl_r6 at 25 kb (Arrowhead exit 0') and 'goes on without it' in note


def test_more_than_half_of_the_replicates_at_zero_says_the_pool_rests_on_few(tmp_path, monkeypatch):
    _java(tmp_path, monkeypatch)
    hics = [_hic(tmp_path, 'ctrl_r1', 'a1.hic'), _hic(tmp_path, 'ctrl_r2', 'b2.hic')] \
        + [_hic(tmp_path, f'ctrl_r{i}', f'zero_{i}.hic') for i in (3, 4, 5)]
    pooled.main(_job(tmp_path, 'hics', hics))
    notes = _result(tmp_path)['stats']['data_notes']
    assert len(notes) == 4 and all(n.startswith('Arrowhead ') for n in notes)
    assert 'Arrowhead pooled domains rest on 2 of 5 replicates (ctrl_r3, ctrl_r4, ctrl_r5 gave 0 domains)' in notes[-1]


def test_the_pool_fails_only_when_every_replicate_gives_zero_and_names_each(tmp_path, monkeypatch, capsys):
    _java(tmp_path, monkeypatch)
    hics = [_hic(tmp_path, 'ctrl_r1', 'zero_1.hic'), _hic(tmp_path, 'ctrl_r2', 'zero_2.hic')]
    with pytest.raises(SystemExit):
        pooled.main(_job(tmp_path, 'hics', hics))
    said = capsys.readouterr().err
    assert 'every replicate' in said and 'ctrl_r1: 0 domains, Arrowhead exit 0; ctrl_r2: 0 domains, Arrowhead exit 0' in said


@pytest.mark.parametrize('name, why', [('boom1.hic', 'exited with code 1'), ('silent1.hic', 'wrote no 25000_blocks.bedpe')])
def test_a_real_failure_still_fails(tmp_path, monkeypatch, capsys, name, why):
    _java(tmp_path, monkeypatch)
    with pytest.raises(SystemExit):
        each.main(_job(tmp_path, 'hic', [_hic(tmp_path, 'ctrl_r1', name)]))
    assert why in capsys.readouterr().err
