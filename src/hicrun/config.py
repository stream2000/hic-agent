"""Where things are. One small YAML file (HICRUN_CONFIG, else /etc/hicrun/config.yaml when it exists) or environment
variables; nothing else is configured.

  assets:      the light asset set (measures/, queries/, recipes/, images.yaml)
  references:  the references root (<assembly>/gc.<bin>.parquet, <assembly>/arms.tsv)
  images:      the folder with the compute images (SIF files)
  registry:    a folder of dataset registrations (<name>.yaml), or a list of folders/files
  work:        where results and the ledger go (default ./hic under the current folder)
  cores:       cores this session may use (default: os.cpu_count())
  gpu:         a CUDA device (index or UUID) for measures whose cost asks for one (HICRUN_GPU; default none)
  cache:       config file only, default none: a read-only folder of finished heavy job folders (<measure>/<label>-<key>/,
               e.g. harvested from earlier runs); a heavy job that misses in the work folder is copied from it when its
               folder is there, then reused as usual
"""
import os
from functools import lru_cache
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
SYSTEM_CONFIG = Path('/etc/hicrun/config.yaml')


def _defaults():
    repo = HERE.parents[1]
    return {
        'assets': os.environ.get('HICRUN_ASSETS', str(repo / 'assets' / 'sets' / 'light')),
        'references': os.environ.get('HICRUN_REFERENCES', str(Path.home() / '.local/share/hicagent/references')),
        'images': os.environ.get('HICRUN_IMAGES', str(Path.home() / '.local/share/hicagent/images')),
        'registry': os.environ.get('HICRUN_REGISTRY', ''),
        'work': os.environ.get('HICRUN_WORK', ''),
        'cores': int(os.environ.get('HICRUN_CORES', '0') or 0),
    }


@lru_cache(maxsize=None)
def config():
    values = _defaults()
    path = os.environ.get('HICRUN_CONFIG') or (str(SYSTEM_CONFIG) if SYSTEM_CONFIG.is_file() else '')
    if path:
        loaded = yaml.safe_load(Path(path).read_text()) or {}
        values.update({k: v for k, v in loaded.items() if v not in (None, '')})
    for key in ('HICRUN_ASSETS', 'HICRUN_REFERENCES', 'HICRUN_IMAGES', 'HICRUN_REGISTRY', 'HICRUN_WORK'):
        if os.environ.get(key):
            values[key.split('_', 1)[1].lower()] = os.environ[key]
    if os.environ.get('HICRUN_CORES'):
        values['cores'] = int(os.environ['HICRUN_CORES'])
    return values


def gpu():
    """The CUDA device for measures that ask for one (HICRUN_GPU, else `gpu:` in the config file); '' = none. Read
    each call (not cached), so a session can set it before a call."""
    return str(os.environ.get('HICRUN_GPU') or config().get('gpu') or '').strip()


def assets():
    return Path(config()['assets'])


def references():
    return Path(config()['references'])


def images():
    return Path(config()['images'])


def work():
    w = config().get('work') or ''
    return Path(w) if w else Path.cwd() / 'hic'


def cores():
    return int(config().get('cores') or os.cpu_count() or 1)


def registry_roots():
    value = config().get('registry') or ''
    items = value if isinstance(value, list) else [x for x in str(value).split(os.pathsep) if x]
    return [Path(x) for x in items]


def cache():
    """The read-only heavy-job cache folder (`cache:` in the config file), or None."""
    value = config().get('cache') or ''
    return Path(value) if value else None
