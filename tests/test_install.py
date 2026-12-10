"""install.sh on a throwaway home: what it owns, what it removes, the sudo guard, a tarball install moving to git, a
relative --from. The code it installs is a stand-in (a bin/hic that does nothing, an asset set with images.yaml) from
a local git repository or tarball: no network, no real hic."""
import hashlib
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

INSTALL = Path(__file__).resolve().parents[1] / 'install.sh'
GIT = ['git', '-c', 'user.name=t', '-c', 'user.email=t@t', '-c', 'protocol.file.allow=always',
       '-c', 'init.defaultBranch=main']


def _git(*args, cwd):
    subprocess.run([*GIT, *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def box(tmp_path):
    """A home with a bin folder holding python3 (with PyYAML) and the commands install.sh needs, nothing else."""
    home = tmp_path / 'home'
    (home / 'bin').mkdir(parents=True)
    (home / 'bin' / 'python3').symlink_to(sys.executable)
    env = {'HOME': str(home), 'PATH': f'{home / "bin"}{os.pathsep}/usr/bin{os.pathsep}/bin', 'SHELL': '/bin/bash',
           'TMPDIR': str(tmp_path), 'NO_COLOR': '1'}
    return home, env


def _code(root):
    """The stand-in checkout: bin/hic, VERSION-less, with an assets submodule (git) or folder (tarball)."""
    (root / 'bin').mkdir(parents=True)
    (root / 'bin' / 'hic').write_text('#!/bin/sh\nexit 0\n')
    (root / 'bin' / 'hic').chmod(0o755)


@pytest.fixture
def git_source(tmp_path):
    assets, core = tmp_path / 'src-assets', tmp_path / 'src-core'
    assets.mkdir()
    (assets / 'images.yaml').write_text('{}\n')
    _git('init', '-q', cwd=assets)
    _git('add', '-A', cwd=assets)
    _git('commit', '-qm', 'a', cwd=assets)
    _code(core)
    _git('init', '-q', cwd=core)
    _git('submodule', 'add', '-q', str(assets), 'assets', cwd=core)
    _git('add', '-A', cwd=core)
    _git('commit', '-qm', 'c', cwd=core)
    return core


def _tarball(where):
    stage = where / 'stage' / 'hic-agent'
    _code(stage)
    (stage / 'assets').mkdir()
    (stage / 'assets' / 'images.yaml').write_text('{}\n')
    (stage / 'VERSION').write_text('hic-agent main (0123456789), assets 0123456789\n')
    out = where / 'hic-agent.tar.gz'
    with tarfile.open(out, 'w:gz') as tar:
        tar.add(stage, arcname='hic-agent')
    Path(f'{out}.sha256').write_text(f'{hashlib.sha256(out.read_bytes()).hexdigest()}  hic-agent.tar.gz\n')
    return out


def install(env, *args, cwd=None):
    return subprocess.run(['bash', str(INSTALL), '--yes', '--no-agents', '--no-modify-path', *args], env=env,
                          cwd=cwd, capture_output=True, text=True, timeout=120)


def test_uninstall_removes_only_what_the_install_made(box, git_source):
    """--prefix ~/.local: bin/ and cache/ are the user's; uninstall removes hic's files only."""
    home, env = box
    prefix = home / '.local'
    (prefix / 'bin').mkdir(parents=True)
    (prefix / 'bin' / 'theirs').write_text('x')
    (prefix / 'cache').mkdir()
    (prefix / 'cache' / 'theirs').write_text('x')
    got = install(env, '--prefix', str(prefix), '--from', str(git_source))
    assert got.returncode == 1 and 'not a HiCAgent install' in got.stderr        # an existing prefix that is not ours
    got = install(env, '--prefix', str(prefix), '--uninstall')
    assert got.returncode == 1 and 'no install receipt' in got.stderr
    assert (prefix / 'bin' / 'theirs').is_file() and (prefix / 'cache' / 'theirs').is_file()

    own = prefix / 'hic'
    got = install(env, '--prefix', str(own), '--from', str(git_source))
    assert got.returncode == 0, got.stdout + got.stderr
    assert (own / 'hic-agent' / '.git').exists() and (own / 'bin' / 'hic').is_file()
    assert not (home / '.local' / 'bin' / 'hic').exists()                         # --prefix writes nothing outside it
    (own / 'bin').mkdir(exist_ok=True)
    (own / 'bin' / 'theirs').write_text('x')       # put there by the user afterwards
    (own / 'notes.txt').write_text('x')
    (own / 'config.yaml').write_text('work: w\n')     # hic setup config writes it (the stand-in hic does not)
    got = install(env, '--prefix', str(own), '--uninstall')
    assert got.returncode == 0, got.stdout + got.stderr
    assert not (own / 'hic-agent').exists() and not (own / 'bin' / 'hic').exists()
    assert (own / 'bin' / 'theirs').is_file() and (own / 'notes.txt').is_file() and (own / 'config.yaml').is_file()
    assert (prefix / 'bin' / 'theirs').is_file() and not (own / 'installed.tsv').exists()


def test_sudo_is_refused_before_anything_also_for_uninstall(box, tmp_path):
    home, env = box
    (home / 'bin' / 'id').write_text('#!/bin/sh\n[ "$1" = -u ] && echo 0 || echo root\n')
    (home / 'bin' / 'id').chmod(0o755)
    env = {**env, 'SUDO_USER': 'someone'}
    for args in (['--uninstall'], ['--from', str(tmp_path / 'nothing.tar.gz')]):
        got = install(env, '--prefix', str(tmp_path / 'p'), *args)
        assert got.returncode == 1 and 'sudo' in got.stderr and not (tmp_path / 'p').exists()


def test_a_tarball_install_moves_to_git_and_a_relative_from_works(box, tmp_path, git_source):
    home, env = box
    _tarball(tmp_path)
    got = install(env, '--from', 'hic-agent.tar.gz', cwd=tmp_path)                 # relative path of a file
    assert got.returncode == 0, got.stdout + got.stderr
    dest = home / '.hicagent' / 'hic-agent'
    assert (dest / 'VERSION').is_file() and not (dest / '.git').exists()
    got = install(env, '--from', str(git_source))
    assert got.returncode == 0, got.stdout + got.stderr
    assert (dest / '.git').exists() and (dest / 'assets' / 'images.yaml').is_file() and not (dest / 'VERSION').exists()
    assert not Path(f'{dest}.new').exists() and not Path(f'{dest}.old').exists()


def test_a_tarball_is_not_published_without_the_public_scan_unless_said(tmp_path):
    script = INSTALL.parent / 'scripts' / 'release' / 'publish_installer.sh'
    got = subprocess.run(['bash', str(script), '--installer', str(tmp_path / 'install.sh'), '--tarball',
                          str(tmp_path / 'pub'), '--url', 'https://example.org/x'], capture_output=True, text=True)
    assert got.returncode == 2 and '--public-check' in got.stderr and '--no-public-check' in got.stderr
    assert not (tmp_path / 'pub').exists() and not (tmp_path / 'install.sh').exists()


def test_the_docker_image_copies_only_the_runtime_launcher_and_assets():
    """A build from a lab checkout must not carry eval/, git metadata or local files into a layer."""
    root = INSTALL.parent
    copies = [line.split()[1:-1] for line in (root / 'Dockerfile').read_text().splitlines()
              if line.startswith('COPY ') and '--from=' not in line]
    assert sorted(p for c in copies for p in c) == ['LICENSE', 'NOTICE', 'assets', 'bin', 'pyproject.toml', 'src']
    ignore = [line for line in (root / '.dockerignore').read_text().splitlines() if line and not line.startswith('#')]
    assert ignore[0] == '**' and '**/.git' in ignore and not any('eval' in line for line in ignore)


def test_a_prefix_keeps_every_file_in_it_unless_asked_and_a_commit_installs_by_its_start(box, tmp_path, git_source):
    """--prefix: the hic command in <prefix>/bin, no rc line, no agent linked, the last screen naming the command;
    --bin-dir puts the command where it says. --version takes a commit's first characters, as the help says."""
    home, env = box
    first = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=git_source, capture_output=True, text=True).stdout.strip()
    later = git_source / 'later.txt'
    later.write_text('x')
    _git('add', '-A', cwd=git_source)
    _git('commit', '-qm', 'later', cwd=git_source)
    prefix = tmp_path / 'p'
    got = subprocess.run(['bash', str(INSTALL), '--yes', '--prefix', str(prefix), '--from', str(git_source),
                          '--version', first[:10]], env=env, capture_output=True, text=True, timeout=120)
    assert got.returncode == 0, got.stdout + got.stderr
    head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=prefix / 'hic-agent', capture_output=True, text=True)
    assert head.stdout.strip() == first and not (prefix / 'hic-agent' / 'later.txt').exists()
    assert (prefix / 'bin' / 'hic').is_file() and not (home / '.local').exists() and not (home / '.bashrc').exists()
    assert 'Coding agents' not in got.stdout and '--prefix keeps it in' in got.stdout
    assert f'Command:  {prefix}/bin/hic' in got.stdout and f'run {prefix}/bin/hic' in got.stdout
    got = install(env, '--prefix', str(prefix), '--from', str(git_source), '--version', 'nosuchref')
    assert got.returncode == 1 and 'no branch, tag or commit of that name' in got.stderr
    got = install(env, '--prefix', str(tmp_path / 'q'), '--bin-dir', str(tmp_path / 'b'), '--from', str(git_source))
    assert got.returncode == 0 and (tmp_path / 'b' / 'hic').is_file() and not (tmp_path / 'q' / 'bin' / 'hic').exists()
