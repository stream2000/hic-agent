"""Where things are. One small YAML file (HICRUN_CONFIG, else ~/.hicagent/config.yaml, which the installer writes, else
/etc/hicrun/config.yaml, the first that exists) or environment variables; nothing else is configured.

  assets:      the asset set (measures/, queries/, recipes/, images.yaml; default the assets/ submodule)
  references:  the references root (<assembly>/gc.<bin>.parquet, <assembly>/arms.tsv), default ~/.hicagent/references;
               hg38, hg19, mm10 and mm39 are prepared there on first use (fetch.ensure_references)
  images:      the folder with the compute images (SIF files, Apptainer), default ~/.hicagent/images; an image a job
               needs is pulled or built there the first time (fetch.py)
  engine:      the container engine: apptainer, docker or podman (HICRUN_ENGINE; default the first of them found,
               engine.py)
  data:        where `hic register` downloads a map given by a public URL, default ~/.hicagent/data
  registry:    a folder of dataset registrations (<name>.yaml), or a list of folders/files
  work:        where results and the ledger go (default ./hic under the current folder)
  cores:       cores this session may use (default: the process CPU affinity, or os.cpu_count() if unavailable)
  gpu:         a CUDA device (index or UUID) for measures whose cost asks for one (HICRUN_GPU; default none)
  cache:       config file only, default none: a read-only folder of finished heavy job folders (<measure>/<label>-<key>/,
               e.g. harvested from earlier runs); a heavy job that misses in the work folder is copied from it when its
               folder is there, then reused as usual
  heavy_store: default none (`heavy_store:` in the config file, or HICRUN_HEAVY_STORE): a read-only folder of finished
               heavy job folders shared across work folders (<measure>/<label>-<key>/, harvested from earlier runs). A
               heavy job that misses in the work folder, the cache and its earlier folders is answered in place from the
               store folder of its key (any label): the same input files, parameters, references, image digest and
               heavy_version. Nothing is written there; a miss computes in the work folder as usual
  conversion_cache: cache of completed .hic conversions, keyed by content (HICRUN_CONVERSION_CACHE or
               `conversion_cache:`, default $XDG_CACHE_HOME/hicagent/conversions or ~/.cache/hicagent/conversions).
               'off' disables the cache.
  plan_only:   default off (`plan_only: true`, or HICRUN_PLAN_ONLY=1): a plan-only session runs no new job. A call is
               checked and keyed as usual; a job already finished (in the work folder or the cache) is reused; when a
               job would have to run, the call is recorded instead (<work>/PLAN-CALLS.jsonl and its run log line), it
               prints a short page saying so, and the process ends (exit 0). Job keys and results are unchanged. It is
               on when any source sets it (the environment, the config file in use, /etc/hicrun/config.yaml): a
               session started plan-only stays plan-only.
  Runtime settings a laboratory changes (cores, gpu, prefer_light_images, heavy_store, cache, agent,
               and the limits of hicrun.settings.RUNTIME) may also be kept in the settings database beside the config
               file (`hic settings`, the Settings page of `hic ui`): the environment wins over it, it wins over the file.
  prefer_light_images: default off (`prefer_light_images: true`, or HICRUN_PREFER_LIGHT_IMAGES=1; the environment
               wins either way). On, a job runs in a lighter image registered as giving the same outputs as its own
               (images.yaml `same_results_as`; custardpy-slim-3.6.1, 1.4 GB, for most custardpy-3.6.1 measures, 27.6
               GB) instead of the image its measure names. Off, every job runs in the image its measure names.
               `install.sh` and `hic setup config` write it on for a new install.
"""
import contextlib
import contextvars
import hashlib
import os
from functools import lru_cache
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
SYSTEM_CONFIG = Path('/etc/hicrun/config.yaml')


def user_config():
    """~/.hicagent/config.yaml: the file `install.sh` and `hic setup config` write (read at each lookup, so a test or a
    session that sets HOME gets its own)."""
    return Path.home() / '.hicagent' / 'config.yaml'


def config_file():
    """The config file in use: HICRUN_CONFIG, else ~/.hicagent/config.yaml, else /etc/hicrun/config.yaml, the first
    that is set or exists; '' when there is none."""
    if os.environ.get('HICRUN_CONFIG'):
        return os.environ['HICRUN_CONFIG']
    for path in (user_config(), SYSTEM_CONFIG):
        if path.is_file():
            return str(path)
    return ''


def _defaults():
    repo = HERE.parents[1]
    return {
        'assets': os.environ.get('HICRUN_ASSETS', str(repo / 'assets')),
        'references': str(Path.home() / '.hicagent/references'),
        'images': os.environ.get('HICRUN_IMAGES', str(Path.home() / '.hicagent/images')),
        'data': os.environ.get('HICRUN_DATA', str(Path.home() / '.hicagent/data')),
        'registry': os.environ.get('HICRUN_REGISTRY', ''),
        'work': os.environ.get('HICRUN_WORK', ''),
        'cores': int(os.environ.get('HICRUN_CORES', '0') or 0),
    }


@lru_cache(maxsize=None)
def config():
    values = _defaults()
    path = config_file()
    if path:
        loaded = yaml.safe_load(Path(path).read_text()) or {}
        values.update({k: v for k, v in loaded.items() if v not in (None, '')})
    from hicrun import settings        # the settings database (hic settings, hic ui) over the file, under the env
    values.update(settings.database_values())
    values['_configured_references'] = values['references']
    for key in ('HICRUN_ASSETS', 'HICRUN_REFERENCES', 'HICRUN_IMAGES', 'HICRUN_DATA', 'HICRUN_REGISTRY', 'HICRUN_WORK'):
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


def rule_root():
    """Use the bundled rules only for asset sets that predate the rules directory."""
    local = assets() / 'rules'
    return local if local.is_dir() else HERE.parents[1] / 'assets' / 'rules'


def data():
    """Where `hic register` downloads a contact map given by its public URL (<data>/<dataset>/<file>)."""
    return Path(config()['data']).expanduser()


def configured_assets():
    """The asset set the configuration names without HICRUN_ASSETS: `assets:` of the config file in use, else the set
    beside this checkout. A session started by a launcher that writes `assets:` there keeps that as the registered one
    when a command sets HICRUN_ASSETS to a copy."""
    path = config_file()
    loaded = (yaml.safe_load(Path(path).read_text()) or {}) if path else {}
    return Path(loaded.get('assets') or HERE.parents[1] / 'assets')


def assets_digest(root):
    """The first 12 hex of a sha256 over the asset set's files (relative path and bytes, in path order; tests/,
    checks/, __pycache__, dot files and root receipts or contributor notes left out), or None when the folder is not
    there. Read whole each time (about 0.2 s; once per call, assets_fixed)."""
    root = Path(root)
    if not root.is_dir():
        return None
    h = hashlib.sha256()
    for p in sorted(p for p in root.rglob('*') if p.is_file() and p.relative_to(root).parts not in {('AGENTS.md',), ('COMMIT',)} and not any(
            part in ('tests', 'checks', '__pycache__') or part.startswith('.') for part in p.relative_to(root).parts)):
        h.update(str(p.relative_to(root)).encode() + b'\0' + p.read_bytes() + b'\0')
    return h.hexdigest()[:12]


_ASSETS_TEXT = contextvars.ContextVar('hicrun_assets_text', default=None)


@contextlib.contextmanager
def assets_fixed():
    """Inside this block (the agent's own call, runlog.call) assets_text() is computed once: the set does not change
    during a call, and a query renders a result per step."""
    token = _ASSETS_TEXT.set(_ASSETS_TEXT.get() or assets_text())
    try:
        yield
    finally:
        _ASSETS_TEXT.reset(token)


def assets_text():
    """'Assets: <path> (content sha256 <digest>)', and where HICRUN_ASSETS points elsewhere than the configured set,
    whether its content is that set's (a run that patched a copy of the assets would otherwise leave no mark of it). With no
    configured set on disk, HICRUN_ASSETS is the configuration and nothing more is said."""
    if _ASSETS_TEXT.get():
        return _ASSETS_TEXT.get()
    used, configured = assets(), configured_assets()
    ours = assets_digest(used)
    text = f'Assets: {used} (content sha256 {ours})'
    rules = rule_root()
    fallback = None
    if rules.parent.resolve() != used.resolve() and rules.is_dir():
        fallback = assets_digest(rules.parent)
        text += f'; compatibility rules and display defaults: {rules.parent} (content sha256 {fallback})'
    if used.resolve() != configured.resolve():
        theirs = fallback if configured.resolve() == rules.parent.resolve() else assets_digest(configured)
        if theirs is None:       # no configured set to hold it against: HICRUN_ASSETS is the configuration
            pass
        elif theirs == ours:
            text += f'; set by HICRUN_ASSETS, the same content as the configured {configured}'
        else:
            text += (f'; set by HICRUN_ASSETS, NOT the configured {configured} (content sha256 {theirs}): '
                     'results here come from changed assets')
    return text


def references():
    return Path(config()['references'])


def reference_roots():
    """Read in precedence order. Only references() is a destination for setup and cleanup."""
    default = Path.home() / '.hicagent/references'
    configured = Path(config().get('_configured_references', default))
    return list(dict.fromkeys((references(), configured, default)))


def reference_folder(assembly):
    """Select one folder for the whole assembly, even when some files are missing."""
    folders = [root / str(assembly) for root in reference_roots()]
    return next((folder for folder in folders if folder.is_dir()), folders[0])


def reference_path(assembly, name):
    return reference_folder(assembly) / name


def images():
    return Path(config()['images'])


def work():
    w = config().get('work') or ''
    return Path(w) if w else Path.cwd() / 'hic'


_CALL_CORES = contextvars.ContextVar('hicrun_call_cores', default=None)


def cores():
    if configured := _CALL_CORES.get() or config().get('cores'):
        return max(1, int(configured))
    try:
        return len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        return os.cpu_count() or 1


def check_cores(value):
    """`cores=<n>` of a call, refused unless a whole number of at least 1."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f'cores={value!r}: give a whole number of cores, e.g. cores=8')
    return value


@contextlib.contextmanager
def call_cores(value):
    """Set the core limit for this call and the calls it makes."""
    if value is None:
        yield
        return
    check_cores(value)
    outer = _CALL_CORES.get()
    token = _CALL_CORES.set(min(outer, value) if outer else value)
    try:
        yield
    finally:
        _CALL_CORES.reset(token)


def cores_text(limit=None, hint=True):
    """'<n> cores' and how to change it (`hint`; a call's step lines say it once, runlog.once)."""
    return f'{cores() if limit is None else limit} cores' + (
        ' (cores=<n> on a hic query, measure or compare for that call; the cores setting, hic settings, for every '
        'call)' if hint else '')


def registry_roots():
    value = config().get('registry') or ''
    items = value if isinstance(value, list) else [x for x in str(value).split(os.pathsep) if x]
    return [Path(x) for x in items]


def cache():
    """The read-only heavy-job cache folder (`cache:` in the config file), or None."""
    value = config().get('cache') or ''
    return Path(value) if value else None


def heavy_store():
    """The read-only heavy-job store shared across work folders (HICRUN_HEAVY_STORE, else `heavy_store:` in the config
    file), or None."""
    value = os.environ.get('HICRUN_HEAVY_STORE') or config().get('heavy_store') or ''
    return Path(value) if value else None


def conversion_cache():
    """Writable cache of completed .hic conversions shared across work folders."""
    root = os.environ.get('HICRUN_CONVERSION_CACHE') or config().get('conversion_cache')
    if str(root).lower() == 'off':
        return None
    if root:
        return Path(root).expanduser().resolve()
    return Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache') / 'hicagent' / 'conversions'


def prefer_light_images():
    """True when jobs may run in a lighter image registered as giving the same outputs (fetch.substitute):
    HICRUN_PREFER_LIGHT_IMAGES when set (on or off), else `prefer_light_images:` of the config file in use. Read each
    call."""
    value = os.environ.get('HICRUN_PREFER_LIGHT_IMAGES')
    if value is None or not value.strip():
        value = config().get('prefer_light_images')
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')


def plan_only():
    """True in a plan-only session: when HICRUN_PLAN_ONLY, `plan_only:` of the config file in use or of
    /etc/hicrun/config.yaml says so. A source that says off does not turn another one off. Read each call."""
    values = [os.environ.get('HICRUN_PLAN_ONLY'), config().get('plan_only')]
    if SYSTEM_CONFIG.is_file():
        values.append((yaml.safe_load(SYSTEM_CONFIG.read_text()) or {}).get('plan_only'))
    return any(str(v or '').strip().lower() in ('1', 'true', 'yes', 'on') for v in values)
