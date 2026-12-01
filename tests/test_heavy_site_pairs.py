"""site_pair_contacts (site_pairs.py) is a heavy step: keyed on data, parameters, image and a
version, and an older folder without heavy_version counts as version 1 only when its key is one reproduced from
site_pairs.py version 1 (the folder name is the proof; its facts are the same in earlier drafts)."""
import json
import os
import time
import types

import pytest

from hicrun import catalog, config, run

PARAMS = {'resolution': 5000, 'flank': 100000}


@pytest.fixture
def lab(tmp_path, monkeypatch):
    assets, images, work = tmp_path / 'assets', tmp_path / 'images', tmp_path / 'work'
    (assets / 'recipes').mkdir(parents=True)
    images.mkdir()
    (assets / 'recipes' / '_hic.py').write_text('def read_job():\n    return 1\n')
    (assets / 'recipes' / '_loops.py').write_text('from _hic import read_job\n')
    (assets / 'recipes' / 'site_pairs.py').write_text('from _loops import read_job\n')
    sif = images / 'fake.sif'
    sif.write_bytes(b'x' * 10)
    os.utime(sif, (time.time() - 3600, time.time() - 3600))
    sites = tmp_path / 'sites.bed'
    sites.write_text('chr1\t0\t10\n')
    os.utime(sites, (time.time() - 1800, time.time() - 1800))
    monkeypatch.setattr(config, 'assets', lambda: assets)
    monkeypatch.setattr(config, 'images', lambda: images)
    monkeypatch.setattr(config, 'work', lambda: work)
    monkeypatch.setattr(catalog, 'images', lambda: {'custardpy-3.6.1': {'local': 'fake.sif', 'sha256': 'abc', 'size': 10,
                                                                         'python': '/usr/bin/python3'}})
    calls = []

    def fake_run(argv, stdout=None, **kwargs):
        calls.append(argv)
        job = json.loads(open(argv[-1]).read())
        stdout.write('piling\n')
        open(job['result'], 'w').write(json.dumps({'tables': {}, 'files': {}, 'facts': {'n_pairs': 3}, 'notes': []}))
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(run.subprocess, 'run', fake_run)
    return types.SimpleNamespace(assets=assets, work=work, sites=sites, sif=sif, calls=calls)


def pile(lab):
    return run.run_job('site_pair_contacts', 'group', 'site_pairs.py', {'sites': str(lab.sites)}, dict(PARAMS), {})


def _unversioned(lab, key):
    """A folder as the runtime wrote it before site_pairs.py was heavy: job.json without heavy_version."""
    folder = lab.work / 'jobs' / 'site_pair_contacts' / f'group-{key}'
    folder.mkdir(parents=True)
    (folder / 'job.json').write_text(json.dumps({'format': 1, 'measure': 'site_pair_contacts', 'label': 'group',
                                                 'inputs': {'sites': str(lab.sites)}, 'params': PARAMS,
                                                 'references': {}}))
    (folder / 'log.txt').write_text(f'/usr/bin/apptainer exec --containall {lab.sif} python site_pairs.py job.json\n')
    (folder / 'result.json').write_text(json.dumps({'tables': {}, 'files': {}, 'facts': {'n_pairs': 3}, 'notes': []}))
    return folder


def test_site_pairs_is_heavy_and_a_helper_edit_keeps_its_result(lab):
    assert run.HEAVY['site_pairs.py'] == 6     # 2: scaled_contacts; 3: by_distance.tsv; 4: by_relation, by_rank, sets; 5: no distance line with ranks; 6: sets each
    first = pile(lab)
    assert not first.reused and len(lab.calls) == 1
    assert json.loads((first.folder / 'job.json').read_text())['heavy_version'] == run.HEAVY['site_pairs.py']
    (lab.assets / 'recipes' / '_hic.py').write_text('def read_job():\n    return 2\n')
    again = pile(lab)
    assert again.reused and again.folder == first.folder and len(lab.calls) == 1


def test_unversioned_folder_with_a_proven_key_is_version_1(lab, monkeypatch):
    folder = _unversioned(lab, '0123456789abcdef')
    monkeypatch.setattr(run, '_SITE_PAIRS_V1_KEYS', frozenset({'0123456789abcdef'}))
    monkeypatch.setitem(run.HEAVY, 'site_pairs.py', 1)
    reused = pile(lab)
    assert reused.reused and reused.folder == folder and not lab.calls


def test_a_version_1_folder_runs_again_once_the_version_moves_on(lab, monkeypatch):
    _unversioned(lab, '0123456789abcdef')
    monkeypatch.setattr(run, '_SITE_PAIRS_V1_KEYS', frozenset({'0123456789abcdef'}))
    fresh = pile(lab)           # HEAVY is 2: a folder proven only as version 1 lacks the newer outputs
    assert not fresh.reused and len(lab.calls) == 1


def test_unversioned_folder_with_an_unproven_key_runs_again(lab):
    _unversioned(lab, 'fedcba9876543210')
    assert 'fedcba9876543210' not in run._SITE_PAIRS_V1_KEYS
    fresh = pile(lab)
    assert not fresh.reused and len(lab.calls) == 1


def test_the_reproduced_version_1_key_is_the_proven_one():
    assert run._site_pairs_v1({}, {}, '/x/jobs/site_pair_contacts/group-f5bc2598b9ffdf87')
    assert not run._site_pairs_v1({}, {}, '/x/jobs/site_pair_contacts/group-13b9f14a78c4cfe5')
    assert not run._site_pairs_v1({}, {}, None)
