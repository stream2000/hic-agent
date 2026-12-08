"""The container engine (engine.py) and images and references fetched on first use (fetch.py). The engines are fake
executables on PATH, the network a local HTTP server: nothing here depends on this machine's engines or internet."""
import gzip
import hashlib
import http.server
import json
import os
import subprocess
import threading
import types
from pathlib import Path

import pytest

from hicrun import catalog, config, engine, fetch, run

DIGEST = 'sha256:' + 'd' * 64


def _exe(folder, name, body):
    path = folder / name
    path.write_text('#!/bin/sh\nPATH=/usr/bin:/bin\n' + body)
    path.chmod(0o755)
    return path


@pytest.fixture
def bin_dir(tmp_path, monkeypatch):
    folder = tmp_path / 'bin'
    folder.mkdir()
    monkeypatch.setenv('PATH', str(folder))
    return folder


def test_auto_takes_the_first_usable_engine_and_says_why_not_the_others(bin_dir, monkeypatch):
    _exe(bin_dir, 'docker', 'echo "permission denied while trying to connect to the Docker daemon socket" >&2; exit 1\n')
    _exe(bin_dir, 'podman', 'echo "podman version 5.2.0"\n')
    found = engine._detect()
    assert (found['engine'], found['version'], found['chosen_by']) == ('podman', '5.2.0', 'auto')
    assert 'not on PATH' in found['others']['apptainer'] and 'daemon does not answer' in found['others']['docker']
    _exe(bin_dir, 'apptainer', 'echo "apptainer version 1.4.0"\n')
    assert engine._detect()['engine'] == 'apptainer'


def test_the_engine_asked_for_is_used_or_refused_never_replaced(bin_dir, monkeypatch):
    _exe(bin_dir, 'apptainer', 'echo "apptainer version 1.4.0"\n')
    _exe(bin_dir, 'docker', 'echo 29.1.0\n')
    monkeypatch.setenv('HICRUN_ENGINE', 'docker')
    found = engine._detect()
    assert (found['engine'], found['version'], found['chosen_by']) == ('docker', '29.1.0', 'config')
    monkeypatch.setenv('HICRUN_ENGINE', 'podman')
    found = engine._detect()
    assert found['engine'] is None
    monkeypatch.setattr(engine, 'detect', lambda: found)
    with pytest.raises(engine.EngineError, match='podman.*is not usable.*install Podman'):
        engine.current()
    monkeypatch.setenv('HICRUN_ENGINE', 'singularity')
    with pytest.raises(engine.EngineError, match='not one of apptainer, docker, podman'):
        engine._detect()


def test_no_engine_names_how_to_get_one(bin_dir, monkeypatch):
    monkeypatch.setattr(engine, 'detect', engine._detect)
    with pytest.raises(engine.EngineError, match='no container engine.*install-unprivileged.sh'):
        engine.current()


def test_each_engine_binds_the_same_paths_read_only_and_the_job_folder_writable():
    kw = dict(read=['/data/a.mcool'], write=['/jobs/one'], env={'OMP_NUM_THREADS': 2}, workdir='/jobs/one/tmp')
    ap = engine.run_argv('/img/x.sif', ['python', '-u', 'r.py'], engine=('apptainer', '/bin/apptainer'), gpu='1', **kw)
    assert ap == ['/bin/apptainer', 'exec', '--nv', '--containall', '--no-home', '--pwd', '/jobs/one/tmp',
                  '-B', '/data/a.mcool:/data/a.mcool:ro', '-B', '/jobs/one:/jobs/one',
                  '--env', 'OMP_NUM_THREADS=2,CUDA_VISIBLE_DEVICES=1', '/img/x.sif', 'python', '-u', 'r.py']
    dk = engine.run_argv('repo@' + DIGEST, ['python', 'r.py'], engine=('docker', '/bin/docker'), gpu='1', **kw)
    assert dk[:5] == ['/bin/docker', 'run', '--rm', '--init', '--entrypoint']
    assert dk[dk.index('--user') + 1] == f'{os.getuid()}:{os.getgid()}' and dk[dk.index('--network') + 1] == 'none'
    assert '/data/a.mcool:/data/a.mcool:ro' in dk and '/jobs/one:/jobs/one' in dk and '--gpus' in dk
    assert {'OMP_NUM_THREADS=2', 'CUDA_VISIBLE_DEVICES=1', 'HOME=/jobs/one/tmp'} <= set(dk)
    assert dk[-3:] == ['repo@' + DIGEST, 'python', 'r.py']
    pm = engine.run_argv('img', ['r'], engine=('podman', '/bin/podman'), gpu='0', **kw)
    assert '--userns' in pm and '--user' not in pm and 'nvidia.com/gpu=all' in pm
    plain = engine.run_argv('img', ['r'], engine=('docker', '/bin/docker'), network=True)
    assert '--network' not in plain and '--gpus' not in plain


def test_rootless_docker_maps_the_job_user_to_the_host_caller(bin_dir, monkeypatch):
    _exe(bin_dir, 'docker', 'echo "29.9.3 name=seccomp,profile=builtin name=rootless name=cgroupns"\n')
    monkeypatch.setenv('HICRUN_ENGINE', 'docker')
    monkeypatch.setattr(engine, 'detect', engine._detect)
    assert engine.detect()['version'] == '29.9.3'
    argv = engine.run_argv('img', ['python'], write=['/jobs/one'], workdir='/jobs/one')
    assert argv[argv.index('--user') + 1] == '0:0'


# ------------------------------------------------------------------------------------------------------------ images

class _Server(http.server.SimpleHTTPRequestHandler):
    """Serves its folder, answering a Range request with the rest of the file (206)."""

    def log_message(self, *args):
        pass

    def do_GET(self):
        path = self.translate_path(self.path)
        if not os.path.isfile(path):
            return self.send_error(404)
        data = open(path, 'rb').read()
        start = int(self.headers['Range'].split('=')[1].split('-')[0]) if self.headers.get('Range') else 0
        self.send_response(206 if start else 200)
        self.send_header('Content-Length', str(len(data) - start))
        self.server.requests.append((self.path, start))
        self.end_headers()
        self.wfile.write(data[start:])


@pytest.fixture
def served(tmp_path):
    root = tmp_path / 'origin'
    root.mkdir()
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0),
                                             lambda *a: _Server(*a, directory=str(root)))
    server.requests = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield types.SimpleNamespace(root=root, url=f'http://127.0.0.1:{server.server_port}', requests=server.requests)
    server.shutdown()


@pytest.fixture
def images(tmp_path, monkeypatch, served):
    assets, root = tmp_path / 'assets', tmp_path / 'images'
    (assets / 'images').mkdir(parents=True)
    (assets / 'images' / 'ours.Dockerfile').write_text('FROM base\nCOPY images/env.yml /tmp/env.yml\n'
                                                       'COPY --from=x /opt /opt\n')
    (assets / 'images' / 'env.yml').write_text('dependencies: [python]\n')
    sif = b'SIF' * 1000
    (served.root / 'ours.sif').write_bytes(sif)
    registry = {
        'ours': {'local': 'ours.sif', 'sha256': hashlib.sha256(sif).hexdigest(), 'size': len(sif),
                 'source': {'url': f'{served.url}/ours.sif', 'build': 'images/ours.Dockerfile'}},
        'public': {'local': 'public.sif', 'sha256': 'f' * 64, 'size': 99,
                   'source': {'docker': f'quay.io/x/public@{DIGEST}', 'size': 5_000_000_000}},
        'plain': {'local': 'plain.sif', 'sha256': 'e' * 64, 'size': 4}}
    monkeypatch.setattr(fetch.shutil, 'disk_usage', lambda path: types.SimpleNamespace(free=100_000_000_000))
    monkeypatch.setattr(config, 'assets', lambda: assets)
    monkeypatch.setattr(config, 'images', lambda: root)
    monkeypatch.setattr(catalog, 'images', lambda: registry)
    return types.SimpleNamespace(root=root, assets=assets, registry=registry, sif=sif)


def _use(monkeypatch, name, path):
    found = {'engine': name, 'version': 't', 'path': str(path), 'chosen_by': 'auto', 'others': {}}
    monkeypatch.setattr(engine, 'detect', lambda: found)


def test_the_key_holds_the_registered_content_and_the_ledger_what_ran(images, monkeypatch, bin_dir):
    def key(name):
        return run.job_key(images.assets / 'images' / 'env.yml', name, {}, {}, {})

    apptainer = key('public'), key('ours')
    assert fetch.identity('public') == DIGEST and fetch.identity('ours') == images.registry['ours']['sha256']
    assert apptainer[0][1]['image'] == 'f' * 64        # the registered sha256, not the docker digest that is pulled
    _use(monkeypatch, 'docker', _exe(bin_dir, 'docker', 'exit 1\n'))
    assert fetch.identity('public') == DIGEST          # what runs: the pinned digest under any engine
    assert key('public') == apptainer[0]               # the same key under Apptainer and Docker
    built = fetch.identity('ours')
    assert built.startswith('build:')                  # a local build is other bytes: keyed apart from the SIF
    assert key('ours')[1]['image'] == built and key('ours')[0] != apptainer[1][0]
    (images.assets / 'images' / 'env.yml').write_text('dependencies: [python, numpy]\n')
    assert fetch.identity('ours') != built             # a file the Dockerfile copies is part of it
    # a recorded digest (job.json, the ledger) maps back to the key it was computed under
    assert fetch.recorded_key(DIGEST) == 'f' * 64 and fetch.recorded_key('f' * 64) == 'f' * 64
    assert fetch.recorded_key(built) == built


def test_a_url_image_is_downloaded_once_checked_and_resumed(images, served, capsys):
    status = fetch.image_status('ours')
    assert not status['present'] and status['size'] == len(images.sif)
    part = images.root / 'ours.sif.part'
    images.root.mkdir()
    part.write_bytes(images.sif[:1000])               # an interrupted download
    path = fetch.ensure_image('ours')
    assert path == images.root / 'ours.sif' and path.read_bytes() == images.sif and not part.exists()
    assert served.requests == [('/ours.sif', 1000)]    # it asked for the rest only
    receipt = json.loads((images.root / 'ours.sif.origin.json').read_text())   # what hic clean may remove later
    assert receipt['identity'] == fetch.identity('ours') and receipt['size'] == len(images.sif)
    assert 'downloading' in capsys.readouterr().err
    assert fetch.ensure_image('ours') == path and len(served.requests) == 1     # present: nothing fetched


def test_a_download_with_another_sha256_is_removed(images, served):
    images.registry['ours']['sha256'] = '0' * 64
    with pytest.raises(fetch.FetchError, match='not the registered 0000.*download was removed'):
        fetch.ensure_image('ours')
    assert not list(images.root.glob('ours.sif*'))


def test_a_file_that_is_not_the_registered_image_is_refused(images):
    images.root.mkdir()
    (images.root / 'ours.sif').write_bytes(b'other')
    with pytest.raises(fetch.FetchError, match='is not the registered image.*hic setup images ours'):
        fetch.ensure_image('ours')
    with pytest.raises(fetch.FetchError, match='no source it can be fetched from.*copy the registered file'):
        fetch.ensure_image('plain')


def test_apptainer_converts_a_docker_source_and_records_its_origin(images, monkeypatch, bin_dir):
    log = bin_dir / 'calls'
    _use(monkeypatch, 'apptainer', _exe(bin_dir, 'apptainer', f'echo "$@" >> {log}; printf converted > "$3"\n'))
    path = fetch.ensure_image('public')
    assert path.read_bytes() == b'converted' and log.read_text().split()[:2] == ['pull', '--force']
    assert f'docker://quay.io/x/public@{DIGEST}' in log.read_text()
    assert json.loads((images.root / 'public.sif.origin.json').read_text())['identity'] == DIGEST
    assert fetch.image_status('public')['present']      # its size is not the registered one: the origin says what it is


def test_apptainer_keeps_the_layers_of_a_stopped_pull_under_the_images_folder_and_removes_them_once_made(
        images, monkeypatch, bin_dir):
    cache = images.root / '.tmp' / 'public.cache'
    _use(monkeypatch, 'apptainer', _exe(bin_dir, 'apptainer', 'touch "$APPTAINER_CACHEDIR/layer"; exit 1\n'))
    with pytest.raises(fetch.FetchError, match='apptainer pull failed'):
        fetch.ensure_image('public')
    assert (cache / 'layer').exists()                   # a retry resumes from what was downloaded
    _use(monkeypatch, 'apptainer', _exe(bin_dir, 'apptainer',
                                        'test -f "$APPTAINER_CACHEDIR/layer" || exit 1; printf converted > "$3"\n'))
    assert fetch.ensure_image('public').read_bytes() == b'converted' and not cache.exists()


def test_docker_pulls_a_public_image_and_builds_ours(images, monkeypatch, bin_dir):
    log, have = bin_dir / 'calls', bin_dir / 'have'
    have.write_text('')
    docker = _exe(bin_dir, 'docker', f'echo "$@" >> {log}\n'
                  f'case "$1" in image) grep -qxF "$3" {have} ;; pull) echo "$2" >> {have} ;; '
                  f'build) echo "$5" >> {have} ;; esac\n')
    _use(monkeypatch, 'docker', docker)
    assert fetch.ensure_image('public') == f'quay.io/x/public@{DIGEST}'
    tag = fetch.ensure_image('ours')
    assert tag == f'hicagent/ours:{fetch.identity("ours")[6:18]}'
    calls = log.read_text().splitlines()
    assert f'pull quay.io/x/public@{DIGEST}' in calls
    assert any(c.startswith(f'build -f {images.assets}/images/ours.Dockerfile -t {tag}') for c in calls)
    listing = fetch.setup_images(dry_run=True)
    assert 'engine: docker' in listing and 'build images/ours.Dockerfile' in listing.split('ours', 1)[1].splitlines()[0]
    assert 'plain' in listing


def test_a_docker_pull_shows_one_progress_line_not_its_layer_lines(images, monkeypatch, bin_dir, capsys):
    """Docker 29 on a terminal writes each layer's state between cursor moves (captured 12-08); hic shows its own
    progress line from the byte counts and passes on only the lines that are not a layer's state."""
    have = bin_dir / 'have'
    raw = ('x: Pulling from y\r\n\r\n\x1b[1A\x1b[2K\re9a6423292e1: Pulling fs layer \r\x1b[1B'
           + ''.join(f'\x1b[3A\x1b[2K\re9a6423292e1: Downloading [=>   ]  {n}MB/592.9MB\r\x1b[3B' for n in range(0, 600, 50))
           + '\x1b[2A\x1b[2K\rbd9ddc54bea9: Extracting 1 s\r\x1b[2B\r\nDigest: sha256:abc\r\n')
    (bin_dir / 'raw').write_bytes(raw.encode())
    docker = _exe(bin_dir, 'docker', f'case "$1" in image) test -f {have} ;; pull) cat {bin_dir / "raw"}; touch {have} ;; esac\n')
    _use(monkeypatch, 'docker', docker)
    images.registry['public']['source']['size'] = 593_000_000
    fetch.ensure_image('public')
    shown = [line for line in capsys.readouterr().err.splitlines() if line.startswith('hicrun:   ')]
    assert shown[0] == 'hicrun:   x: Pulling from y' and shown[-1] == 'hicrun:   Digest: sha256:abc'
    assert all(line.startswith('hicrun:   image public: ') for line in shown[1:-1]) and len(shown) > 3
    assert not any('\x1b' in line or 'Extracting' in line or 'Pulling fs layer' in line for line in shown)


@pytest.fixture
def oci_archive(images, served):
    data = b'compressed Docker archive'
    (served.root / 'ours.oci.tar.gz').write_bytes(data)
    source = images.registry['ours']['source']
    source.update(oci_url=f'{served.url}/ours.oci.tar.gz', oci_sha256=hashlib.sha256(data).hexdigest(),
                  oci_image=DIGEST, oci_size=len(data))
    return source


MANIFEST = 'a' * 64      # the ID the containerd image store gives the loaded archive (its manifest digest)


def _oci_engine(bin_dir, name, store, loaded):
    """A fake engine whose `image inspect --format {{.Id}} <ref>` answers as the store does once the archive is
    loaded: the classic Docker store and Podman know it by its configuration digest (Podman prints no sha256:), the
    containerd store by the manifest digest, under that ID or the tag the load printed."""
    config_id = DIGEST.removeprefix('sha256:')
    known = f'{config_id}|hicagent/ours:{config_id[:12]}' if store == 'classic' else \
        f'{MANIFEST}|hicagent/ours:{config_id[:12]}'
    answer = (config_id if name == 'podman' else DIGEST) if store == 'classic' else f'sha256:{MANIFEST}'
    return _exe(bin_dir, name, f'case "$1" in\n'
                f'image) test "$3" = --format && test -f {loaded} || exit 1\n'
                f'  case "$5" in {known}) echo {answer} ;; *) echo "No such image: $5" >&2; exit 1 ;; esac ;;\n'
                f'load) test "$2" = --input && cp "$3" {loaded} && echo "Loaded image: hicagent/ours:{config_id[:12]}" ;;\n'
                '*) exit 99 ;;\nesac\n')


@pytest.mark.parametrize('engine_name, store', [('docker', 'classic'), ('podman', 'classic'),
                                                ('docker', 'containerd')])
def test_oci_engine_resumes_and_loads_archive_by_image_id(images, monkeypatch, bin_dir, served, oci_archive,
                                                         engine_name, store):
    loaded = bin_dir / 'loaded'
    _use(monkeypatch, engine_name, _oci_engine(bin_dir, engine_name, store, loaded))
    status = fetch.image_status('ours')
    assert status['identity'] == DIGEST and status['size'] == oci_archive['oci_size']
    assert status['source'] == f'archive {oci_archive["oci_url"]}' and not status['present']
    images.root.mkdir()
    part = images.root / f'.ours.{oci_archive["oci_sha256"]}.oci.tar.gz.part'
    data = (served.root / 'ours.oci.tar.gz').read_bytes()
    part.write_bytes(data[:10])
    runs_as = DIGEST.removeprefix('sha256:') if store == 'classic' else MANIFEST
    assert fetch.ensure_image('ours') == runs_as
    assert loaded.read_bytes() == data and served.requests == [('/ours.oci.tar.gz', 10)]
    assert not list(images.root.glob('*.oci.tar.gz*'))
    assert fetch.ensure_image('ours') == runs_as and len(served.requests) == 1
    # only the containerd store needs the ID the load gave: the classic store and Podman have the registered one
    receipt = images.root / '.ours.oci-loaded.json'
    assert receipt.is_file() == (store == 'containerd')
    # the archive holds the registered file system: keyed as the SIF, recorded as the loaded image ID
    assert run.job_key(images.assets / 'images' / 'env.yml', 'ours', {}, {}, {})[1]['image'] == \
        images.registry['ours']['sha256']
    assert fetch.identity('ours') == DIGEST and fetch.recorded_key(DIGEST) == images.registry['ours']['sha256']


def test_containerd_store_trusts_only_ids_of_archives_hic_loaded(images, monkeypatch, bin_dir, oci_archive):
    loaded = bin_dir / 'loaded'
    loaded.write_text('loaded by someone else')
    _use(monkeypatch, 'docker', _oci_engine(bin_dir, 'docker', 'containerd', loaded))
    # the tag is there, but no checked load of hic's gave its ID: fetched (and checked) again
    assert not fetch.image_status('ours')['present']
    images.root.mkdir()
    receipt = images.root / '.ours.oci-loaded.json'
    receipt.write_text(json.dumps({'oci_image': 'sha256:' + 'b' * 64, 'ids': [f'sha256:{MANIFEST}']}))
    assert not fetch.image_status('ours')['present']          # recorded for another registered archive
    receipt.write_text(json.dumps({'oci_image': DIGEST, 'ids': [f'sha256:{MANIFEST}']}))
    status = fetch.image_status('ours')
    assert status['present'] and status['path'] == MANIFEST and status['identity'] == DIGEST


def test_bad_archive_is_not_loaded_or_replaced_by_build(images, monkeypatch, bin_dir, served, oci_archive):
    log = bin_dir / 'calls'
    docker = _exe(bin_dir, 'docker', f'echo "$1" >> {log}\nexit 1\n')
    _use(monkeypatch, 'docker', docker)
    (served.root / 'ours.oci.tar.gz').write_bytes(b'wrong content')
    with pytest.raises(fetch.FetchError, match='download was removed'):
        fetch.ensure_image('ours')
    assert set(log.read_text().splitlines()) == {'image'}
    assert not list(images.root.glob('*.oci.tar.gz*'))


def test_apptainer_uses_sif_with_archive_registered(images, served, oci_archive):
    assert fetch.identity('ours') == images.registry['ours']['sha256']
    assert fetch.ensure_image('ours').read_bytes() == images.sif
    assert served.requests == [('/ours.sif', 0)]


def test_setup_images_dry_run_lists_size_source_and_state(images, monkeypatch):
    images.root.mkdir()
    (images.root / 'plain.sif').write_bytes(b'abcd')
    text = fetch.setup_images(dry_run=True)
    assert f'images root {images.root}' in text
    assert 'public' in text and '5.0 GB' in text and f'docker quay.io/x/public@{DIGEST}' in text
    assert [line.split()[1] for line in text.splitlines()[1:4]] == ['to', 'to', 'present']
    assert text.rstrip().endswith('2 to fetch, 5.0 GB in all')


# -------------------------------------------------------------------------------------------------------- references

def test_arms_are_cut_at_the_centromere_and_padded():
    models = ['1\tchr1\t100\t150\tGJ1', '2\tchr1\t180\t200\tGJ2', '3\tchr2\t50\t60\tGJ3']
    found = fetch.centromere_intervals(models, 'models')
    assert found == {'chr1': (100, 200), 'chr2': (50, 60)}
    gap = ['1\tchr1\t0\t10\t1\tN\t10\ttelomere\tno', '2\tchr1\t100\t200\t2\tN\t100\tcentromere\tno']
    assert fetch.centromere_intervals(gap, 'gap') == {'chr1': (100, 200)}
    sizes = {'chr1': 1000, 'chr2': 60, 'chrM': 16}
    assert fetch.arms(sizes, found, pad=10) == [('chr1', 0, 90, 'chr1_p'), ('chr1', 210, 1000, 'chr1_q'),
                                                ('chr2', 0, 40, 'chr2_p')]


def test_references_are_made_from_ucsc_once(tmp_path, monkeypatch, served):
    (served.root / 'hg38' / 'bigZips').mkdir(parents=True)
    (served.root / 'hg38' / 'database').mkdir()
    fasta = b'>chr1\nACGTN\nGG\n>chr1_KI270706v1_random\nAAAA\n>chrM\nCCC\n>chr10\nA\n>chr2\nT\n'
    archive = gzip.compress(fasta)
    (served.root / 'hg38' / 'bigZips' / 'hg38.fa.gz').write_bytes(archive)
    (served.root / 'hg38' / 'bigZips' / 'md5sum.txt').write_text(f'{hashlib.md5(archive).hexdigest()}  hg38.fa.gz\n')
    (served.root / 'hg38' / 'database' / 'centromeres.txt.gz').write_bytes(gzip.compress(b'1\tchr1\t2\t3\tGJ\n'))
    monkeypatch.setattr(fetch, 'UCSC', served.url)
    monkeypatch.setitem(fetch.REFERENCE_SOURCES, 'hg38',
                        ('Homo sapiens', f'{served.url}/hg38/database/centromeres.txt.gz', 'models', 1))
    monkeypatch.setattr(config, 'references', lambda: tmp_path / 'refs')
    assert fetch.prepare_references('hg38', ['fasta']) == []            # no gc or arms asked for
    notes = fetch.prepare_references('hg38', ['arms'])
    root = tmp_path / 'refs' / 'hg38'
    assert notes and 'prepared from UCSC' in notes[0]
    assert (root / 'genome.fa').read_bytes() == b'>chr1\nACGTN\nGG\n>chrM\nCCC\n>chr10\nA\n>chr2\nT\n'
    # the index in chromosome order (the file keeps UCSC's text order)
    assert (root / 'genome.fa.fai').read_text() == ('chr1\t7\t6\t5\t6\nchr2\t1\t40\t1\t2\nchr10\t1\t32\t1\t2\n'
                                                    'chrM\t3\t21\t3\t4\n')
    assert (root / 'arms.tsv').read_text() == 'chrom\tstart\tend\tname\nchr1\t0\t1\tchr1_p\nchr1\t4\t7\tchr1_q\n'
    assert fetch.references_status('hg38')['missing'] == []
    n = len(served.requests)
    assert fetch.prepare_references('hg38', ['arms']) == [] and len(served.requests) == n


def test_a_portal_copy_is_used_first_and_the_upstream_when_the_copy_is_missing_or_wrong(tmp_path, monkeypatch, served):
    body = b'the upstream file'
    (served.root / 'upstream').write_bytes(body)
    upstream, copy, md5 = f'{served.url}/upstream', f'{served.url}/copy', hashlib.md5(body).hexdigest()
    monkeypatch.setitem(fetch.MIRRORS, upstream, (copy, md5))
    for case, served_copy in (('present', body), ('missing', None), ('wrong', b'other bytes here!')):
        if served_copy is not None:
            (served.root / 'copy').write_bytes(served_copy)
        else:
            (served.root / 'copy').unlink(missing_ok=True)
        served.requests.clear()
        dest = tmp_path / case
        assert fetch.download_mirrored(upstream, dest, progress=False).read_bytes() == body
        assert fetch.read_mirrored(upstream) == body
        paths = [path for path, _ in served.requests]          # files served (a 404 is not listed)
        assert paths == {'present': ['/copy', '/copy'], 'missing': ['/upstream', '/upstream'],
                         'wrong': ['/copy', '/upstream', '/copy', '/upstream']}[case]

def test_a_folder_made_otherwise_or_a_plan_only_session_is_left_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'references', lambda: tmp_path / 'refs')
    (tmp_path / 'refs' / 'hg19').mkdir(parents=True)                        # the user's own folder
    monkeypatch.setattr(fetch, 'ensure_references', lambda *a: pytest.fail('nothing to make'))
    monkeypatch.setattr(fetch, 'ensure_gc', lambda *a: pytest.fail('nothing to make'))
    assert fetch.prepare_references('hg19', ['gc', 'arms'], 100000) == []
    assert fetch.prepare_references('dm6', ['gc'], 100000) == []             # not an assembly hicrun prepares
    monkeypatch.setenv('HICRUN_PLAN_ONLY', '1')
    assert fetch.prepare_references('mm10', ['gc'], 100000) == []


def test_large_image_refuses_before_starting_a_conversion(images, monkeypatch):
    monkeypatch.setattr(fetch.shutil, 'disk_usage', lambda path: types.SimpleNamespace(free=6_000_000_000))
    monkeypatch.setattr(fetch, '_run', lambda *a, **kw: pytest.fail('started pull without conversion space'))
    with pytest.raises(fetch.FetchError) as error:
        fetch.ensure_image('public')
    assert str(images.root) in str(error.value) and 'HICRUN_IMAGES' in str(error.value)


def test_waiters_do_not_restart_a_pull_that_failed(images, monkeypatch):
    import fcntl
    from concurrent.futures import ThreadPoolExecutor

    images.root.mkdir()
    entered, waiting = threading.Event(), threading.Event()
    flock = fcntl.flock
    attempts = []

    def lock(file, flags):
        if flags == fcntl.LOCK_EX:
            waiting.set()
        return flock(file, flags)

    def interrupted(*args):
        attempts.append(args[0])
        entered.set()
        waiting.wait()
        raise fetch.FetchError('interrupted')

    def ensure():
        with pytest.raises(fetch.FetchError):
            fetch.ensure_image('ours', progress=False)

    monkeypatch.setattr(fetch.fcntl, 'flock', lock)
    monkeypatch.setattr(fetch, '_fetch', interrupted)
    with ThreadPoolExecutor(2) as pool:
        owner = pool.submit(ensure)
        entered.wait()
        waiter = pool.submit(ensure)
        owner.result()
        waiter.result()
    assert attempts == ['ours']


@pytest.mark.parametrize('terminal', [False, True])
def test_a_download_shows_one_progress_line(tmp_path, monkeypatch, capsys, terminal):
    """One format: percent, size, rate and time left from the bytes of this run; in place on a terminal, at each tenth
    in a log."""
    import io
    import itertools
    import sys

    path = tmp_path / 'file'
    answer = io.BytesIO(b'0' * (40 << 20))
    answer.headers = {'Content-Length': str(40 << 20)}
    answer.status = 200
    opener = types.SimpleNamespace(open=lambda *a, **kw: answer)
    monkeypatch.setattr(fetch.urllib.request, 'build_opener', lambda *a: opener)
    clock = itertools.count(0, 2)          # 2 s per 4 MiB block: 2.1 MB/s
    monkeypatch.setattr(fetch.time, 'monotonic', lambda: next(clock))
    monkeypatch.setattr(sys.stderr, 'isatty', lambda: terminal)
    assert fetch.download('https://example.org/file', path, size=40 << 20).stat().st_size == 40 << 20
    err = capsys.readouterr().err
    if terminal:
        assert err.count('\n') == 1 and err.endswith('\n') and err.count('\r') >= 9   # one line, rewritten
        shown = err.split('\r')[1:]
    else:
        shown = err.splitlines()
        assert len(shown) == 10                                 # 10%, 20%, ... 100%
    assert all(line.startswith('hicrun:   file: ') and '% of 41.9 MB' in line for line in shown)
    assert '10% of 41.9 MB, 2.1 MB/s, about 18 s left' in shown[0] and '100% of 41.9 MB' in shown[-1]


def test_setup_references_refuses_to_adopt_an_existing_folder(tmp_path, monkeypatch):
    root = tmp_path / 'hg38'
    root.mkdir()
    (root / 'arms.tsv').write_text('manually curated\n')
    monkeypatch.setattr(config, 'references', lambda: tmp_path)
    monkeypatch.setattr(fetch, 'download', lambda *a, **kw: pytest.fail('would modify the unmanaged folder'))
    with pytest.raises(fetch.FetchError, match='reference.yaml'):
        fetch.ensure_references('hg38')
    assert sorted(p.name for p in root.iterdir()) == ['arms.tsv']


def test_registered_fasta_takes_priority_over_generated_gc(tmp_path, monkeypatch):
    from hicrun import api, data

    genome = tmp_path / 'custom.fa'
    genome.write_text('>chr1\nAAA\n')
    (tmp_path / 'custom.fa.fai').touch()
    registry = tmp_path / 'dataset.yaml'
    registry.write_text(f'assembly: hg38\ngenome_fasta: {genome}\n')
    generated = tmp_path / 'hg38'
    generated.mkdir()
    (generated / 'reference.yaml').write_text(f'hg38:\n  made_by: {fetch.MADE_BY}\n')
    (generated / 'gc.100.parquet').touch()
    monkeypatch.setattr(config, 'references', lambda: tmp_path)
    ds = data.Dataset('custom', registry)
    refs, _ = api._references(ds, {'references': ['gc']}, 100)
    assert refs == {'fasta': genome}


def test_truncated_download_is_not_promoted(tmp_path, monkeypatch):
    import io

    answer = io.BytesIO(b'short')
    answer.headers = {'Content-Length': '20'}
    answer.status = 200
    opener = types.SimpleNamespace(open=lambda *a, **kw: answer)
    monkeypatch.setattr(fetch.urllib.request, 'build_opener', lambda *a: opener)
    target = tmp_path / 'file'
    with pytest.raises(fetch.FetchError):
        fetch.download('https://example.org/file', target)
    assert not target.exists()
    assert target.with_suffix('.part').read_bytes() == b'short'


@pytest.mark.parametrize('matching', [True, False])
def test_range_unsatisfiable_promotes_only_a_verified_complete_part(tmp_path, monkeypatch, matching):
    from urllib.error import HTTPError

    target = tmp_path / 'file'
    part = target.with_suffix('.part')
    part.write_bytes(b'full' if matching else b'junk')
    digest = hashlib.sha256(b'full').hexdigest()

    def open_(*_, **__):
        raise HTTPError('https://example.org/file', 416, 'Range Not Satisfiable',
                        {'Content-Range': 'bytes */4'}, None)

    monkeypatch.setattr(fetch.urllib.request, 'build_opener', lambda *_: types.SimpleNamespace(open=open_))
    if matching:
        assert fetch.download('https://example.org/file', target, digest).read_bytes() == b'full'
    else:
        with pytest.raises(fetch.FetchError):
            fetch.download('https://example.org/file', target, digest)
        assert not target.exists()
    assert not part.exists()


def test_reference_retry_discards_corrupt_gzip_and_keeps_its_ownership(tmp_path, monkeypatch):
    root = tmp_path / 'hg38'
    monkeypatch.setattr(config, 'references', lambda: tmp_path)
    monkeypatch.setattr(fetch, '_fasta_md5', lambda url: 'received-checksum')

    def invalid_archive(url, raw, **kwargs):
        assert fetch.managed_reference(root)
        assert not (root / 'arms.tsv').exists()
        raw.write_bytes(b'not a gzip file')

    monkeypatch.setattr(fetch, 'download', invalid_archive)
    with pytest.raises(gzip.BadGzipFile):
        fetch.ensure_references('hg38')
    assert not (root / '.source.fa.gz').exists()
    assert not (root / 'genome.fa').exists()
    with pytest.raises(gzip.BadGzipFile):
        fetch.prepare_references('hg38', ['arms'])


def test_helper_scripts_go_to_the_image_as_an_argument_not_a_bind_of_the_install(tmp_path, monkeypatch):
    """Under Docker from a container (the Dockerfile's form), the host daemon resolves bind sources on the host: a
    bind of the launcher's own src/hicrun is not there. The GC and Cooler-digest helpers are passed with -c."""
    from hicrun import export, run
    root = tmp_path / 'refs' / 'hg38'
    root.mkdir(parents=True)
    (root / 'genome.fa').write_text('>chr1\nA\n')
    seen = []
    monkeypatch.setattr(fetch, 'ensure_references', lambda *a, **k: root)
    monkeypatch.setattr(fetch, 'ensure_image', lambda *a, **k: 'img')
    monkeypatch.setattr(fetch, 'record', lambda name: {'python': 'python'})
    monkeypatch.setattr(run, 'image_of', lambda name: ('img', {'python': 'python'}))
    monkeypatch.setattr(engine, 'run_argv', lambda image, command, **kw: seen.append((command, kw)) or ['x'])

    def fake_run(argv, **kw):
        (root / 'gc.100.parquet').write_text('')
        return subprocess.CompletedProcess(argv, 0, 'v2:' + '0' * 64, '')
    monkeypatch.setattr(fetch.subprocess, 'run', fake_run)
    fetch.ensure_gc('hg38', 100, progress=False)
    export.cooler_digest(tmp_path / 'a.mcool')
    helpers = Path(fetch.__file__).parent
    for (command, kw), name in zip(seen, ('_gc_table.py', '_cooler_digest.py')):
        assert command[command.index('-c') + 1] == (helpers / name).read_text()
        assert not any(Path(p) in (helpers, helpers / name) for p in kw.get('read', []))
