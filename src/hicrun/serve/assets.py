"""The asset versions `hic serve` offers: the checkout the server runs with (`default`) and, when the laboratory lists
them (the `serve_asset_refs` setting: refs of the assets repository, comma separated, e.g. `main,bench`), those refs.

A job that asks for another ref runs against a read-only snapshot of it, `<folder of settings.db>/assets-snapshots/<sha>/`,
exported once from git (`git archive`) and kept; HICRUN_ASSETS points the agent's process at it. The runtime is the
server's own in every case: an asset version is chosen, a runtime version is not (one runtime per server). The version a
job ran with is recorded in its spec (`assets: {ref, sha}`) and, as always, in the ledger."""
import subprocess
from pathlib import Path

from hicrun import config, settings


def repo():
    return Path(config.assets())


def _git(*args):
    """git's output in the checkout, or '' when it gives none: not a repository, or no git on this host."""
    try:
        out = subprocess.run(['git', '-C', str(repo()), *args], capture_output=True, text=True)
    except OSError:
        return ''
    return out.stdout.strip() if out.returncode == 0 else ''


def head():
    return _git('rev-parse', 'HEAD')


def refs():
    """The refs the laboratory offers (in order), each as {ref, sha, date}; only those that resolve."""
    out = []
    for ref in [r.strip() for r in str(settings.get('serve_asset_refs') or '').split(',') if r.strip()]:
        sha = _git('rev-parse', '--verify', '--quiet', ref + '^{commit}')
        if sha:
            out.append({'ref': ref, 'sha': sha, 'date': _git('log', '-1', '--format=%cs', sha)})
    return out


def default():
    return {'ref': 'default', 'sha': head()}


def resolve(ref):
    """{ref, sha} of an offered ref (or the default); ValueError when it is not offered."""
    if not ref or ref == 'default':
        return default()
    for offered in refs():
        if offered['ref'] == ref:
            return {'ref': ref, 'sha': offered['sha']}
    raise ValueError(f'asset version {ref!r} is not offered here (serve_asset_refs lists them)')


def snapshot(sha):
    """The folder holding the assets of commit `sha`, made on first use."""
    folder = settings.db_path().parent / 'assets-snapshots' / sha
    if (folder / '.complete').is_file():
        return folder
    folder.mkdir(parents=True, exist_ok=True)
    try:
        archive = subprocess.Popen(['git', '-C', str(repo()), 'archive', sha], stdout=subprocess.PIPE)
    except OSError as exc:
        raise OSError(f'cannot export the assets at {sha[:10]}: git does not run here ({exc})') from None
    untar = subprocess.run(['tar', '-x', '-C', str(folder)], stdin=archive.stdout, capture_output=True)
    archive.stdout.close()
    if archive.wait() != 0 or untar.returncode != 0:
        raise OSError(f'cannot export the assets at {sha[:10]}: {untar.stderr.decode(errors="replace").strip()}')
    (folder / '.complete').write_text(sha + '\n')
    return folder
