"""Run the library's composer (`<composer>` of the set declaring it, e.g. tools/render.py) over the library of the
given sets and write every file it changes back into the set that holds it.

    python scripts/assets/render.py [--check] [set or directory ...]     (default: the sets HICAGENT_ASSET_SETS or
                                                                           the config enable, else every set of the
                                                                           repository, plus tests/asset-sets/synth;
                                                                           the repository: the config assets: path,
                                                                           else assets/)

The composer reads one tree, so it runs on an assembled copy (hicagent.library.sets.assemble_sources); a file it
rewrites goes back to its owner's directory, never into another set. --check runs `<composer> --check` instead and
writes nothing."""
import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))

from hicagent.library.sets import assemble, plan_tree, providers, requested_sets, resolve  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--check', action='store_true')
    ap.add_argument('--repository', type=Path, help='the asset repository (default: the config assets: path, else assets/)')
    ap.add_argument('sets', nargs='*')
    a = ap.parse_args()
    from hicagent_config import Config
    config = Config()
    repository = a.repository or Path(config.path('assets') or ROOT / 'assets')
    # Default: every set of the repository, not only its roots (the root alone is core, and lab's templates would
    # be neither regenerated nor checked), plus this checkout's test set synth: the composer's self-check plans the
    # templates on the synthetic dataset toy, whose assembly synth1 only that set defines. Named sets are used as given.
    requested = a.sets or requested_sets(config) or sorted(p.parent.name for p in (repository / 'sets').glob('*/assetset.yaml'))
    synth = ROOT / 'tests/asset-sets/synth'
    if synth.is_dir() and not a.sets and str(synth) not in requested:
        requested = [*requested, str(synth)]
    sets = resolve(repository, requested)
    composer = providers(sets).get('composer')
    if composer is None:
        sys.exit('no enabled set declares a composer')
    files = plan_tree(sets)
    with tempfile.TemporaryDirectory() as tmp:
        tree = assemble(sets, Path(tmp) / 'assets', link=False)
        before = {rel: (tree / rel).read_bytes() for rel in files}
        # as registration's check: the composer plans and runs no job, so no worker image is needed
        env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(ROOT / 'src'), str(ROOT)]), HICAGENT_RUNNER='host')
        args = [sys.executable, '-B', str(tree / composer.manifest['composer'])] + (['--check'] if a.check else [])
        result = subprocess.run(args, env=env)
        if a.check or result.returncode:
            sys.exit(result.returncode)
        changed = [rel for rel in files if (tree / rel).read_bytes() != before[rel]]
        new = sorted(p.relative_to(tree).as_posix() for p in tree.rglob('*')
                     if p.is_file() and p.relative_to(tree).as_posix() not in files
                     and p.name not in ('assetset.yaml', 'library.json') and '__pycache__' not in p.parts)
        for rel in changed:
            files[rel].write_bytes((tree / rel).read_bytes())
            print('wrote', files[rel])
        if new:
            print('the composer created files no set holds (not copied):', *new, sep='\n  ')
        print(f'{len(changed)} file(s) rewritten')


if __name__ == '__main__':
    main()
