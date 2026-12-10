"""The default config, ~/.hicagent/config.yaml (`hic setup config`; the installer runs it). hicrun reads it when
HICRUN_CONFIG is not set (config.config_file). Every folder is under ~/.hicagent/ unless given:

  assets      the asset set of this checkout (<checkout>/assets)
  images      ~/.hicagent/images       compute images, pulled there on first use
  references  ~/.hicagent/references   per-assembly tables, made there on first use
  registry    ~/.hicagent/registry     dataset registrations (hic register, hic demo)
  work        not written: ./hic under the folder a command runs in, so a project's results, run log and
              sessions sit in that project (hic ui and hic history there read them); --set work=<folder> for one
              folder whatever the current one
  prefer_light_images  true            jobs run in a lighter image registered as giving the same outputs
                                       (custardpy-slim-3.6.1, 1.4 GB, for custardpy-3.6.1, 27.6 GB); false runs the
                                       images the measures name, the configuration the evaluations ran

An existing file is kept as it is (a rerun of the installer is an upgrade, not a reset); `--force` writes it again.
Keys given with --set (images=/data/sif) win over the defaults."""
import argparse
import sys
from pathlib import Path

from hicrun import config
from hicrun.setup import home, repo

KEYS = ('assets', 'images', 'references', 'registry', 'work')
HEAD = ('# HiCAgent settings, written by `hic setup config` (the installer runs it). hicrun reads this file when\n'
        '# HICRUN_CONFIG is not set; an environment variable (HICRUN_IMAGES, ...) wins over a key here. The keys and\n'
        '# the others you can add (cores, gpu, engine, heavy_store): CONFIG.md in the checkout.\n')


LIGHT = ('# true: a job runs in a lighter image registered as giving the same outputs as the one its measure names\n'
         '# (custardpy-slim-3.6.1, 1.4 GB, for custardpy-3.6.1, 27.6 GB). false: the images the measures name, the\n'
         '# configuration the evaluations ran (hic doctor shows which).')


def default_values(root=None):
    root = Path(root or home())
    return {'assets': str(repo() / 'assets'), 'images': str(root / 'images'), 'references': str(root / 'references'),
            'registry': str(root / 'registry'), 'prefer_light_images': 'true'}


def text(values):
    lines = [HEAD]
    lines += [f'{k}: {values[k]}' for k in KEYS if values.get(k)]
    for k, v in values.items():
        if k not in KEYS and v not in (None, ''):
            lines += [LIGHT] if k == 'prefer_light_images' else []
            lines.append(f'{k}: {v}')
    return '\n'.join(lines) + '\n'


def write(path=None, force=False, given=None):
    """Write the config file unless it exists (or force). Returns (path, written). Makes the registry folder (and a
    work folder given), so `hic datasets` and a first call find them."""
    path = Path(path or config.user_config())
    values = {**default_values(path.parent), **(given or {})}
    written = force or not path.is_file()
    if not written and given:        # an existing file: change only the keys given, line by line, comments kept
        lines = path.read_text().splitlines()
        for key, value in given.items():
            at = [i for i, line in enumerate(lines) if line.split(':', 1)[0].strip() == key and not line.startswith('#')]
            if at:
                lines[at[0]] = f'{key}: {value}'
            else:
                lines.append(f'{key}: {value}')
        path.write_text('\n'.join(lines) + '\n')
        config.config.cache_clear()
        return path, True
    if written:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text(values))
        config.config.cache_clear()
        for key in ('registry', 'work'):
            if values.get(key):
                Path(values[key]).mkdir(parents=True, exist_ok=True)
    return path, written


def main(argv=None):
    p = argparse.ArgumentParser(prog='hic setup config', description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--force', action='store_true', help='write it again over an existing file')
    p.add_argument('--set', action='append', default=[], metavar='KEY=VALUE', help='a key to write (repeatable)')
    p.add_argument('--path', help='write here instead of ~/.hicagent/config.yaml')
    args = p.parse_args(argv)
    given = {}
    for item in args.set:
        key, sep, value = item.partition('=')
        if not sep:
            p.error(f'--set takes KEY=VALUE, not {item!r}')
        given[key] = str(Path(value).expanduser()) if key in KEYS else value
    path, written = write(args.path, force=args.force, given=given)
    print(f'{"wrote" if written else "kept (exists; --force to write it again)"} {path}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
