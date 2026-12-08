"""prefer_light_images: a job may run in a lighter image registered as giving the same outputs as its own
(images.yaml same_results_as), keyed by the image that runs and recorded as standing in for the one it replaces. The
job key holds an image's registered content whatever the engine; a recorded digest maps back to it."""
import json
import types

import pytest

from hicrun import catalog, config, fetch, ledger, methods, run

FULL, LIGHT = 'a' * 64, 'b' * 64
REGISTRY = {
    'full': {'local': 'full.sif', 'sha256': FULL, 'size': 10, 'python': '/usr/bin/python3',
             'source': {'docker': 'quay.io/x/full@sha256:' + 'c' * 64}},
    'light': {'local': 'light.sif', 'sha256': LIGHT, 'size': 10, 'python': '/usr/bin/python3',
              'same_results_as': {'image': 'full', 'measures': ['listed', 'compare']}},
}


@pytest.fixture
def lab(tmp_path, monkeypatch):
    assets, images, work = tmp_path / 'assets', tmp_path / 'images', tmp_path / 'work'
    (assets / 'recipes').mkdir(parents=True)
    images.mkdir()
    (assets / 'recipes' / 'plain.py').write_text('pass\n')
    for name in ('full.sif', 'light.sif'):
        (images / name).write_bytes(b'x' * 10)
    monkeypatch.setattr(config, 'assets', lambda: assets)
    monkeypatch.setattr(config, 'images', lambda: images)
    monkeypatch.setattr(config, 'work', lambda: work)
    monkeypatch.setattr(catalog, 'images', lambda: REGISTRY)
    monkeypatch.setattr(fetch.engine, 'detect', lambda: {'engine': 'apptainer', 'path': 'apptainer', 'version': 't',
                                                         'chosen_by': 'auto', 'others': {}})
    monkeypatch.delenv('HICRUN_PREFER_LIGHT_IMAGES', raising=False)
    (tmp_path / 'config.yaml').write_text('{}\n')
    monkeypatch.setenv('HICRUN_CONFIG', str(tmp_path / 'config.yaml'))
    config.config.cache_clear()
    calls = []

    def fake_run(argv, stdout=None, **kwargs):
        calls.append(argv)
        job = json.loads(open(argv[-1]).read())
        open(job['result'], 'w').write(json.dumps({'tables': {}, 'files': {}, 'facts': {}, 'notes': []}))
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(run.subprocess, 'run', fake_run)
    yield types.SimpleNamespace(work=work, calls=calls, tmp=tmp_path)
    config.config.cache_clear()


def job(measure):
    return run.run_job(measure, 's', 'plain.py', {}, {'x': 1}, {}, image_name='full')


def test_off_every_job_runs_in_the_image_its_measure_names(lab):
    assert fetch.substitute('listed', 'full') == ('full', None)
    done = job('listed')
    record = json.loads((done.folder / 'job.json').read_text())
    assert 'full.sif' in ' '.join(map(str, lab.calls[0])) and 'substitute_for' not in record
    assert record['image_digest'] == 'sha256:' + 'c' * 64           # what ran: the pinned digest
    assert done.extra == {}


def test_on_a_listed_measure_runs_in_the_substitute_keyed_by_its_own_image(lab, monkeypatch):
    off = run._job_folder('listed', 's', 'plain.py', {}, {'x': 1}, {}, 'full')
    monkeypatch.setenv('HICRUN_PREFER_LIGHT_IMAGES', '1')
    assert fetch.substitute('listed', 'full') == ('light', 'full')
    assert fetch.substitute('unlisted', 'full') == ('full', None)    # not shown equal: its own image
    assert fetch.substitute(None, 'full') == ('light', 'full')       # a header read, no result
    on = run._job_folder('listed', 's', 'plain.py', {}, {'x': 1}, {}, 'full')
    assert on[3]['image'] == LIGHT and off[3]['image'] == FULL and on[2] != off[2]   # its own cache
    assert on[5:] == ('light', 'full')
    done = job('listed')
    assert 'light.sif' in ' '.join(map(str, lab.calls[0]))
    record = json.loads((done.folder / 'job.json').read_text())
    assert record['image_digest'] == LIGHT and record['substitute_for'] == 'full'
    [entry] = ledger.read('job')
    assert entry['image'] == 'light' and entry['image_digest'] == LIGHT and entry['substitute_for'] == 'full'
    assert done.extra == {'image': 'light', 'substitute_for': 'full'}
    again = job('listed')                                            # reused: still says where it ran
    assert again.reused and again.extra == done.extra and len(lab.calls) == 1
    assert run._job_folder('unlisted', 's', 'plain.py', {}, {'x': 1}, {}, 'full')[3]['image'] == FULL


def test_the_environment_wins_over_the_config_file_either_way(lab, monkeypatch):
    path = lab.tmp / 'config.yaml'
    path.write_text('prefer_light_images: true\n')
    monkeypatch.setenv('HICRUN_CONFIG', str(path))
    config.config.cache_clear()
    assert config.prefer_light_images()
    monkeypatch.setenv('HICRUN_PREFER_LIGHT_IMAGES', '0')
    assert not config.prefer_light_images()
    path.write_text('prefer_light_images: false\n')
    config.config.cache_clear()
    monkeypatch.setenv('HICRUN_PREFER_LIGHT_IMAGES', 'on')
    assert config.prefer_light_images()


def test_a_recorded_digest_maps_back_to_the_registered_content(lab):
    assert fetch.key_image('full') == FULL                      # not the docker digest Apptainer converted
    assert fetch.recorded_key('sha256:' + 'c' * 64) == FULL     # a job recorded under the usability line's identity
    assert fetch.recorded_key(FULL) == FULL                     # and one recorded before it (image_sha256)
    assert fetch.recorded_key('build:' + 'd' * 64) == 'build:' + 'd' * 64


def test_methods_and_the_card_name_the_substitute(lab, monkeypatch):
    rows = [{'kind': 'job', 'key': 'k', 'image': 'light', 'image_digest': LIGHT, 'substitute_for': 'full'}]
    assert methods._image({'kind': 'job', 'key': 'k', 'reused': True}, rows)[4] == 'full'
    text = fetch.substitute_text('light', 'full')
    assert text.startswith('ran in light, registered as giving the same outputs as full (the evaluated configuration')


def test_doctor_shows_the_edition_and_how_to_switch(lab, monkeypatch):
    from hicrun.setup import doctor
    state, label, text, fix = doctor.check_light_images()
    assert label == 'Edition' and text.startswith('full') and 'prefer_light_images: true' in fix
    assert 'light for 1 analysis and the comparison step of full' in fix
    monkeypatch.setenv('HICRUN_PREFER_LIGHT_IMAGES', '1')
    state, label, text, fix = doctor.check_light_images()
    assert text.startswith('light (prefer_light_images on): light for 1 analysis and the comparison step of full')
    assert 'prefer_light_images: false' in fix
    assert 'HICRUN_PREFER_LIGHT_IMAGES=0' in fix and 'evaluated configuration' in fix


def test_a_new_config_turns_it_on_an_existing_one_is_kept(tmp_path, monkeypatch):
    from hicrun.setup import defaults
    monkeypatch.setenv('HOME', str(tmp_path))
    path, written = defaults.write(tmp_path / 'new.yaml')
    assert written and 'prefer_light_images: true' in path.read_text()
    old = tmp_path / 'old.yaml'
    old.write_text('work: /x\n')
    defaults.write(old)
    assert 'prefer_light_images' not in old.read_text()          # an upgrade does not change what runs
    config.config.cache_clear()
