"""Run the library's build tool (`<build>` of the set declaring it, e.g. tools/render.py) over the library of the
given sets and write every file it changes back into the set that holds it.

    python scripts/assets/render.py [--check] [set or directory ...]     (default: the sets HICAGENT_ASSET_SETS or
                                                                           the config enable, else every set of the
                                                                           repository, plus tests/asset-sets/synth;
                                                                           the repository: the config assets: path,
                                                                           else assets/)

The build tool reads one tree, so it runs on an assembled copy (hicagent.library.sets.assemble_sources); a file it
rewrites goes back to its owner's directory, never into another set. After it, the engine's generator
(`python -m hicagent.library.check --write`) rewrites the templates queries/*/query.yaml that follow from the measure
registry (their tail, e.g. after a measure declares `summary:`), and they go back the same way. --check runs `<build> --check` and the engine's
library checks (`python -m hicagent.library.check`, what composes or compiles) instead and writes nothing."""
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
    # be neither regenerated nor checked), plus this checkout's test set synth: the library check plans the
    # templates on the synthetic dataset toy, whose assembly synth1 only that set defines. Named sets are used as given.
    requested = a.sets or requested_sets(config) or sorted(p.parent.name for p in (repository / 'sets').glob('*/assetset.yaml'))
    synth = ROOT / 'tests/asset-sets/synth'
    if synth.is_dir() and not a.sets and str(synth) not in requested:
        requested = [*requested, str(synth)]
    sets = resolve(repository, requested)
    builder = providers(sets).get('build')
    if builder is None:
        sys.exit('no enabled set declares a build tool (build: in assetset.yaml)')
    files = plan_tree(sets)
    with tempfile.TemporaryDirectory() as tmp:
        tree = assemble(sets, Path(tmp) / 'assets', link=False)
        before = {rel: (tree / rel).read_bytes() for rel in files}
        # as registration's check: the checks plan and run no job, so no worker image is needed
        env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(ROOT / 'src'), str(ROOT)]), HICAGENT_RUNNER='host')
        args = [sys.executable, '-B', str(tree / builder.manifest['build'])] + (['--check'] if a.check else [])
        result = subprocess.run(args, env=env)
        if a.check:
            # the engine's checks of what composes and compiles (a template's tail, its switches, the notes' verbs)
            engine = subprocess.run([sys.executable, '-B', '-m', 'hicagent.library.check', str(tree)], env=env)
            sys.exit(result.returncode or engine.returncode)
        if result.returncode:
            sys.exit(result.returncode)
        # the templates generated from the registry (queries/*/query.yaml: their tail, from the measures' declarations such as
        # `summary:`, and their parameters' basis text) are the engine's text, not the build tool's: the same checks that refuse a
        # stale one (`hicagent.library.check`) write it here, and the loop below puts each rewritten file back into its set
        engine = subprocess.run([sys.executable, '-B', '-m', 'hicagent.library.check', '--write', str(tree)], env=env)
        changed = [rel for rel in files if (tree / rel).read_bytes() != before[rel]]
        new = sorted(p.relative_to(tree).as_posix() for p in tree.rglob('*')
                     if p.is_file() and p.relative_to(tree).as_posix() not in files
                     and p.name not in ('assetset.yaml', 'library.json') and '__pycache__' not in p.parts)
        for rel in changed:
            files[rel].write_bytes((tree / rel).read_bytes())
            print('wrote', files[rel])
        if new:
            print('the build tool created files no set holds (not copied):', *new, sep='\n  ')
        print(f'{len(changed)} file(s) rewritten')
        sys.exit(engine.returncode)     # what the engine's checks still find after the rewrite (they print it above)


if __name__ == '__main__':
    main()
