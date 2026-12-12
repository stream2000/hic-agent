"""Settings a laboratory changes without editing code, kept in a SQLite file beside the config file (`settings.db` in
the folder of HICRUN_CONFIG, else ~/.hicagent/), with who changed each one, when, from what, to what and why.
`hic settings`, the Settings page of `hic ui`, `hic doctor` and the MCP tools of `hic serve` read them through this module; `hic settings`
and the page write them through `change()`, which refuses a change without a one-line reason.

Two kinds of setting:

  runtime settings   RUNTIME: limits, timeouts, page sizes, the agent hic ask starts, the light images. A value is
                     taken from the first source that sets it (ORDER): the environment variable, the settings
                     database, the config file, the default. The folders (assets, images, references, registry, work)
                     and the engine stay in the config file (`hic setup config`); they are shown with their source.
  laboratory         `<measure or query>.<parameter>` for a parameter of level `convention` (an outside source,
  defaults           changeable with a reason). It replaces the definition's default in catalog.resolve_params, so it
                     enters the job key through the parameter's value; the call records it as changed, with
                     `lab_default: {reason, by, at}` (ledger `changed`, the Choices line of RESULT.md and CARD.md, a
                     line under the call's run log line), and a replay reads the job's recorded value. A value given on
                     the call wins over it. `locked` parameters are part of what is measured and are refused;
                     `question` parameters belong to the call. The measures the runtime runs itself to prepare maps
                     (PREPARED) take none: no card of theirs would show it.

A stored laboratory default the asset set no longer accepts (the parameter is gone, no longer `convention`, or the
value is outside its choices) is not applied; `hic settings` and the page show why."""
import datetime
import getpass
import json
import os
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import yaml

from hicrun import config

ORDER = ('environment', 'settings database', 'config file', 'default')
PREPARED = ('hic_to_cool', 'map_draw', 'map_depth', 'map_weights')    # run by maps.py inside other calls
DURATION = re.compile(r'\d+(?:\.\d+)?[smh]?')


@dataclass(frozen=True)
class Runtime:
    key: str
    kind: str            # int, bool, text, path, duration, choice
    default: object
    help: str
    env: str = ''
    choices: tuple = ()


RUNTIME = (
    Runtime('cores', 'int', 0, 'Cores a session may use; 0 = the cores this process may run on.', 'HICRUN_CORES'),
    Runtime('gpu', 'text', '', 'CUDA device (index or UUID) for measures whose cost asks for one; empty = none.',
            'HICRUN_GPU'),
    Runtime('prefer_light_images', 'bool', False, 'Run a job in a lighter image registered as giving the same outputs '
            '(images.yaml same_results_as); off = the images the measures name.',
            'HICRUN_PREFER_LIGHT_IMAGES'),
    Runtime('heavy_store', 'path', '', 'Read-only folder of finished heavy jobs shared across work folders.',
            'HICRUN_HEAVY_STORE'),
    Runtime('cache', 'path', '', 'Read-only folder of finished heavy job folders, copied in on a miss.'),
    Runtime('agent', 'choice', '', 'The coding agent hic ask starts; empty = the first one logged in (Claude Code, '
            'then Codex).', choices=('', 'claude', 'codex')),
    Runtime('ui_port', 'int', 8765, 'Local port of hic ui (127.0.0.1 only).', 'HICRUN_UI_PORT'),
    Runtime('serve_max_jobs', 'int', 0, 'Questions hic serve runs at the same time; the others wait in the queue. 0 = '
            'no limit: every question starts when it is submitted.', 'HICRUN_SERVE_MAX_JOBS'),
    Runtime('serve_resume_on_wait', 'bool', True, 'A question hic serve runs: when its agent runs hic wait on calls that '
            'still run after a minute, the agent ends its turn, and hic serve resumes its conversation as soon as one of '
            'them ends, with its result. Off = the agent waits in hic wait.', 'HICRUN_SERVE_RESUME_ON_WAIT'),
    Runtime('serve_asset_refs', 'text', '', 'Refs of the assets repository hic serve offers on its Submit page besides the '
            'version it runs with (comma separated, e.g. main,bench).'),
    Runtime('serve_public_url', 'text', '', 'The address people use to reach hic serve, put in the links its MCP tools '
            'return (empty: the address the request came to, as an ssh -L forward on any local port gives it).'),
    Runtime('history_lines', 'int', 20, 'Sessions and calls hic history prints by default (0 = all).'),
    Runtime('wait_max', 'duration', '9m', 'How long hic wait waits by default before it returns (the call goes on); '
            "under the 10-minute ceiling of an agent's shell call.", 'HICRUN_WAIT_MAX'),
    Runtime('wait_every', 'duration', '1m', 'How often hic wait prints a line.'),
    Runtime('download_timeout', 'int', 120, 'Seconds a download (an image, a reference) may wait for the server '
            'before it fails.', 'HICRUN_DOWNLOAD_TIMEOUT'),
)
BY_KEY = {r.key: r for r in RUNTIME}
# shown with their source, set in the config file or the environment only (hic setup config writes them)
FILE_ONLY = (('assets', 'HICRUN_ASSETS'), ('references', 'HICRUN_REFERENCES'), ('images', 'HICRUN_IMAGES'),
             ('registry', 'HICRUN_REGISTRY'), ('work', 'HICRUN_WORK'), ('engine', 'HICRUN_ENGINE'),
             ('plan_only', 'HICRUN_PLAN_ONLY'))


class SettingError(ValueError):
    """A change the store refuses: the message says why and what to give."""


# ---------------------------------------------------------------------------------------------------------- the store

def db_path():
    """settings.db beside the config file: the folder of HICRUN_CONFIG, else of ~/.hicagent/config.yaml."""
    named = os.environ.get('HICRUN_CONFIG')
    return (Path(named).parent if named else config.user_config().parent) / 'settings.db'


SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (scope TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
  changed_by TEXT NOT NULL, changed_at TEXT NOT NULL, reason TEXT NOT NULL, PRIMARY KEY (scope, key));
CREATE TABLE IF NOT EXISTS history (id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL, key TEXT NOT NULL,
  old TEXT, new TEXT, changed_by TEXT NOT NULL, changed_at TEXT NOT NULL, reason TEXT NOT NULL);
"""


def _connect(write=False):
    path = db_path()
    if not write and not path.is_file():
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=10)
    con.row_factory = sqlite3.Row
    if write:
        con.executescript(SCHEMA)
    return con


_CACHE = {}


def stored(scope):
    """{key: {value, by, at, reason}} of one scope ('runtime' or 'parameter'), read again when the file changed."""
    path = db_path()
    try:
        st = path.stat()
    except OSError:
        return {}
    stamp = (str(path), st.st_mtime_ns, st.st_size)
    if _CACHE.get('stamp') != stamp:
        con = _connect()
        try:
            rows = con.execute('SELECT * FROM settings').fetchall() if _has_tables(con) else []
        finally:
            con.close()
        table = {}
        for r in rows:
            table.setdefault(r['scope'], {})[r['key']] = {'value': json.loads(r['value']), 'by': r['changed_by'],
                                                          'at': r['changed_at'], 'reason': r['reason']}
        _CACHE.update(stamp=stamp, table=table)
    return dict(_CACHE['table'].get(scope, {}))


def _has_tables(con):
    return bool(con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='settings'").fetchone())


def history(key=None, limit=None):
    """The changes, newest first: [{id, scope, key, old, new, by, at, reason}] (old/new None: not set)."""
    con = _connect()
    if con is None:
        return []
    try:
        if not _has_tables(con):
            return []
        sql = 'SELECT * FROM history' + (' WHERE key = ?' if key else '') + ' ORDER BY id DESC' \
              + (f' LIMIT {int(limit)}' if limit else '')
        rows = con.execute(sql, (key,) if key else ()).fetchall()
    finally:
        con.close()
    load = lambda text: None if text is None else json.loads(text)
    return [{'id': r['id'], 'scope': r['scope'], 'key': r['key'], 'old': load(r['old']), 'new': load(r['new']),
             'by': r['changed_by'], 'at': r['changed_at'], 'reason': r['reason']} for r in rows]


def _user():
    try:
        return getpass.getuser()
    except (KeyError, OSError):
        return os.environ.get('USER') or str(os.getuid())


def _now():
    return datetime.datetime.now().astimezone().isoformat(timespec='seconds')


def _write(scope, key, value, reason):
    """Store `value` (None: remove the setting) and one history row, in one transaction."""
    con = _connect(write=True)
    try:
        with con:
            row = con.execute('SELECT value FROM settings WHERE scope = ? AND key = ?', (scope, key)).fetchone()
            old = row['value'] if row else None
            new = None if value is None else json.dumps(value)
            if old == new:
                raise SettingError(f'{key} is already {"unset" if new is None else new}: nothing to change')
            by, at = _user(), _now()
            if new is None:
                con.execute('DELETE FROM settings WHERE scope = ? AND key = ?', (scope, key))
            else:
                con.execute('INSERT OR REPLACE INTO settings VALUES (?, ?, ?, ?, ?, ?)', (scope, key, new, by, at, reason))
            con.execute('INSERT INTO history (scope, key, old, new, changed_by, changed_at, reason) '
                        'VALUES (?, ?, ?, ?, ?, ?, ?)', (scope, key, old, new, by, at, reason))
    finally:
        con.close()
    _CACHE.clear()
    config.config.cache_clear()


def change(key, raw, reason):
    """Set `key` to `raw` (text read as YAML, as a call's key=value; None: unset it), with a one-line reason. A key
    with a dot is a laboratory default (<measure or query>.<parameter>), else a runtime setting. Returns the stored
    value (None when unset). SettingError says why a change is refused."""
    reason = ' '.join(str(reason or '').split())
    if not reason:
        raise SettingError('give the reason for the change in one line (--reason "...")')
    if '.' in key:
        name, param = key.split('.', 1)
        value = None if raw is None else parameter_value(name, param, raw)
        _write('parameter', key, value, reason)
    else:
        if key not in BY_KEY:
            known = ', '.join(BY_KEY)
            files = ', '.join(k for k, _ in FILE_ONLY)
            raise SettingError(f'no runtime setting {key!r}' + (f': {key} is set in the config file (hic setup config '
                               f'--set {key}=...) or its environment variable' if key in dict(FILE_ONLY) else '')
                               + f'. Settings: {known}; in the config file: {files}; a laboratory default is '
                               '<measure or query>.<parameter>')
        value = None if raw is None else typed(BY_KEY[key], raw)
        _write('runtime', key, value, reason)
    return value


# ------------------------------------------------------------------------------------------------- runtime settings

def typed(setting, raw):
    """A runtime setting's value from text (or a value already typed); SettingError when it does not fit."""
    value = yaml.safe_load(raw) if isinstance(raw, str) and raw.strip() else raw
    kind = setting.kind
    try:
        if kind == 'int':
            value = int(value)
            if value < 0:
                raise ValueError
        elif kind == 'bool':
            value = value if isinstance(value, bool) else str(value).strip().lower() in ('1', 'true', 'yes', 'on')
        elif kind == 'duration':
            value = str(value).strip()
            if not DURATION.fullmatch(value):
                raise ValueError
        else:
            value = '' if value is None else str(value).strip()
    except (TypeError, ValueError):
        what = {'int': 'a whole number (0 or more)', 'duration': 'a duration such as 90s, 9m or 1h'}.get(kind, kind)
        raise SettingError(f'{setting.key}: {raw!r} is not {what}') from None
    if setting.choices and value not in setting.choices:
        raise SettingError(f'{setting.key}: {value!r} is not one of {[c or "(empty: auto)" for c in setting.choices]}')
    return value


def _file_values():
    path = config.config_file()
    if not path or not Path(path).is_file():
        return path, {}
    return path, yaml.safe_load(Path(path).read_text()) or {}


def runtime_rows():
    """Every runtime setting with its value and where it comes from: [{key, value, source, detail, editable, help,
    env, default}], RUNTIME first, then the folders and switches set in the config file only."""
    path, loaded = _file_values()
    db = stored('runtime')
    rows = []
    for s in RUNTIME:
        if s.env and os.environ.get(s.env, '').strip():
            try:
                value = typed(s, os.environ[s.env])
            except SettingError:
                value = os.environ[s.env]
            source, detail = 'environment', s.env
        elif s.key in db:
            value, source = db[s.key]['value'], 'settings database'
            detail = f'{db[s.key]["by"]}, {db[s.key]["at"]}: {db[s.key]["reason"]}'
        elif loaded.get(s.key) not in (None, ''):
            value, source, detail = loaded[s.key], 'config file', path
        else:
            value, source, detail = s.default, 'default', ''
        rows.append({'key': s.key, 'value': value, 'source': source, 'detail': detail, 'editable': True,
                     'help': s.help, 'env': s.env, 'default': s.default, 'kind': s.kind, 'choices': s.choices})
    current = config.config()
    for key, env in FILE_ONLY:
        if os.environ.get(env, '').strip():
            source, detail, value = 'environment', env, os.environ[env]
        elif loaded.get(key) not in (None, ''):
            source, detail, value = 'config file', path, loaded[key]
        else:
            source, detail, value = 'default', '', current.get(key, '')
        if key == 'work':
            value = str(config.work())
        rows.append({'key': key, 'value': value, 'source': source, 'detail': detail, 'editable': False,
                     'help': 'set in the config file (hic setup config --set) or its environment variable', 'env': env,
                     'default': '', 'kind': 'path', 'choices': ()})
    return rows


def database_values():
    """{key: value} of the runtime settings stored in the database (config.config() lays them over the file)."""
    return {k: v['value'] for k, v in stored('runtime').items() if k in BY_KEY}


def get(key):
    """A runtime setting's value: the environment, else the settings database, else the config file, else the
    default."""
    s = BY_KEY[key]
    if s.env and os.environ.get(s.env, '').strip():
        return typed(s, os.environ[s.env])
    value = config.config().get(key)          # the file with the database laid over it
    return s.default if value in (None, '') else typed(s, value)


# ------------------------------------------------------------------------------------------ laboratory defaults

def _record(name):
    from hicrun import catalog
    try:
        kind, record = catalog.get(name)
    except KeyError as exc:
        raise SettingError(str(exc).strip('"')) from None
    if kind == 'method':
        raise SettingError(f'{name} is a method note: it has no parameters')
    return kind, record


def refusal(name, param, record):
    """Why a laboratory default of `name.param` is not taken ('' when it is)."""
    spec = record.get('parameters') or {}
    if param not in spec:
        return f'{name} has no parameter {param!r}; parameters: {", ".join(spec) or "none"}'
    entry = spec[param] if isinstance(spec[param], dict) else {}
    level = entry.get('level')
    if name in PREPARED:
        return (f'{name} is run by the runtime itself to prepare maps inside other calls; its parameters are not set '
                'by a laboratory default')
    if level == 'locked':
        return f'{name}.{param} is locked: it is part of what {name} measures, and no setting changes it'
    if level == 'question':
        return f'{name}.{param} is chosen for each question: give {param}= on the call'
    if level != 'convention':
        return f'{name}.{param} has no level, so it cannot be set here'
    return ''


def parameter_value(name, param, raw):
    """The typed value of a laboratory default, checked against the parameter's level, type and choices."""
    from hicrun import catalog
    from hicrun.definitions import MeasureError
    _, record = _record(name)
    why = refusal(name, param, record)
    if why:
        raise SettingError(why)
    entry = record['parameters'][param]
    value = yaml.safe_load(raw) if isinstance(raw, str) and raw.strip() else raw
    try:
        value = catalog.typed(entry, value)
        catalog._check_choice(name, param, entry, value)
    except (TypeError, ValueError, MeasureError) as exc:
        raise SettingError(str(exc)) from None
    if value == entry.get('default'):
        raise SettingError(f'{name}.{param}: {value!r} is the definition\'s default; unset the laboratory default '
                           'instead (hic settings unset)')
    return value


JOB_REASON = 'fixed for this run at submit'


def job_params():
    """[{target, param, value, by, at}]: the parameters fixed for this run (hic serve: HICRUN_JOB_PARAMS, JSON, set
    for the agent's process). They are read as laboratory defaults of this run, with the reason JOB_REASON, so a
    call, its Choices, the ledger and an export treat them exactly as a laboratory default. Empty when none."""
    raw = os.environ.get('HICRUN_JOB_PARAMS', '').strip()
    if not raw:
        return []
    try:
        items = json.loads(raw)
    except ValueError:
        return []
    return [i for i in items if isinstance(i, dict) and {'target', 'param', 'value'} <= set(i)]


def lab_defaults(record):
    """{param: {value, by, at, reason}}: the laboratory defaults of this measure or query that apply now (catalog.
    resolve_params and queries.evaluate read them for every call), and the parameters fixed for this run, which win."""
    name = record.get('name')
    mine = {k.split('.', 1)[1]: v for k, v in stored('parameter').items() if k.split('.', 1)[0] == name}
    for item in job_params():
        if item['target'] == name:
            mine[item['param']] = {'value': item['value'], 'by': item.get('by') or 'this run',
                                   'at': item.get('at') or '', 'reason': JOB_REASON}
    if not mine or name in PREPARED:
        return {}
    return {param: v for param, v in mine.items() if not _not_applied(name, param, record, v['value'])}


def _not_applied(name, param, record, value):
    from hicrun import catalog
    from hicrun.definitions import MeasureError
    why = refusal(name, param, record)
    if why:
        return why
    try:
        catalog._check_choice(name, param, record['parameters'][param], value)
    except MeasureError as exc:
        return str(exc)
    return ''


def lab_text(param, change):
    """How a laboratory default is shown beside its parameter (RESULT.md, CARD.md, the run log, hic describe)."""
    lab = change['lab_default']
    return (f'{param} = {change["value"]!r} (laboratory default, set by {lab["by"]} on {lab["at"][:10]}: '
            f'{lab["reason"]}; definition default {change["default"]!r})')


def parameter_rows(name=None):
    """The parameters of every measure and query (or of `name`) for the page and `hic settings parameters`:
    [{asset, kind, param, level, default, lab, state}]; state is 'adjustable', or why it is not (refusal). `lab`: the
    stored laboratory default with `not_applied` (why it is not taken now, '' when it is)."""
    from hicrun import catalog
    stored_now = stored('parameter')
    assets = [(name, *_record(name))] if name else \
        [(n, 'measure', r) for n, r in catalog.measures().items()] + [(n, 'query', r) for n, r in catalog.queries().items()]
    rows = []
    for asset, kind, record in sorted(assets, key=lambda x: x[0]):
        for param, entry in (record.get('parameters') or {}).items():
            entry = entry if isinstance(entry, dict) else {'default': entry}
            lab = stored_now.get(f'{asset}.{param}')
            if lab:
                lab = {**lab, 'not_applied': _not_applied(asset, param, record, lab['value'])}
            rows.append({'asset': asset, 'kind': kind, 'param': param, 'level': entry.get('level') or '',
                         'default': entry.get('default'), 'lab': lab,
                         'state': refusal(asset, param, record) or 'adjustable'})
    known = {f'{r["asset"]}.{r["param"]}' for r in rows}
    for key, lab in stored_now.items():       # stored for a parameter the asset set no longer has
        asset, param = key.split('.', 1)
        if key not in known and (not name or asset == name):
            rows.append({'asset': asset, 'kind': '', 'param': param, 'level': '', 'default': None,
                         'lab': {**lab, 'not_applied': f'the asset set has no {key}'}, 'state': 'gone'})
    return rows


# ------------------------------------------------------------------------------------------------------------ text

def _table(rows, keys):
    from hicrun.cli import _table as table
    return table([{k: ('' if r.get(k) is None else r[k]) for k in keys} for r in rows])


def _shown(value):
    return '(empty)' if value in ('', None) else value if isinstance(value, str) else json.dumps(value)


def order_text():
    return (f'First source that sets a value wins: {" > ".join(ORDER)}. Settings database: {db_path()}'
            + ('' if db_path().is_file() else ' (none yet)') + f'; config file: {config.config_file() or "none"}.')


def show_text():
    """`hic settings`: the runtime settings with their sources, then the laboratory defaults set."""
    rows = runtime_rows()
    out = ['Runtime settings', order_text(), '',
           _table([{**r, 'value': _shown(r['value']), 'from': r['source'] + (f' ({r["detail"]})' if r['detail'] else ''),
                    'set': 'here' if r['editable'] else 'config file'} for r in rows], ('key', 'value', 'from', 'set')),
           '']
    labs = [r for r in parameter_rows() if r['lab']]
    out.append('Laboratory defaults (replace a convention parameter\'s default in every call that does not give it)')
    if labs:
        out.append(_table([{'parameter': f'{r["asset"]}.{r["param"]}', 'value': _shown(r['lab']['value']),
                            'definition default': _shown(r['default']),
                            'set': f'{r["lab"]["by"]}, {r["lab"]["at"]}', 'reason': r['lab']['reason'],
                            'applied': 'NO: ' + r['lab']['not_applied'] if r['lab']['not_applied'] else 'yes'}
                           for r in labs],
                          ('parameter', 'value', 'definition default', 'set', 'reason', 'applied')))
    else:
        out.append('(none)')
    out += ['', 'hic settings parameters [<measure or query>] lists what a laboratory may set; hic settings set <key> '
            '<value> --reason "..."; hic settings history [<key>].']
    return '\n'.join(out) + '\n'


def parameters_text(name=None):
    """`hic settings parameters [name]`: each convention parameter as hic describe --detail prints it, with its
    laboratory default; locked and question parameters by name."""
    from hicrun import catalog
    from hicrun.describe import _param_lines
    rows = parameter_rows(name)
    if name and not rows:
        _record(name)
        return f'{name} has no parameters\n'
    if not name:
        counts = {}
        for r in rows:
            c = counts.setdefault(r['asset'], {'kind': r['kind'], 'convention': 0, 'locked': 0, 'question': 0, 'set': 0})
            if r['level'] in c:
                c[r['level']] += 1
            c['set'] += bool(r['lab'])
        out = ['Parameters a laboratory may set (level convention), by measure and query; hic settings parameters '
               '<name> prints each with its source and alternatives.', '',
               _table([{'name': k, 'kind': v['kind'], 'convention': v['convention'], 'locked': v['locked'],
                        'question': v['question'], 'laboratory defaults': v['set'] or ''}
                       for k, v in counts.items() if v['convention'] or v['set']],
                      ('name', 'kind', 'convention', 'locked', 'question', 'laboratory defaults'))]
        return '\n'.join(out) + '\n'
    _, record = catalog.get(name)
    spec = record.get('parameters') or {}
    adjustable = [r['param'] for r in rows if r['state'] == 'adjustable']
    out = [f'{name}: parameters a laboratory may set (level convention)', '']
    out += _param_lines(spec, adjustable, asset=name) if adjustable else ['  (none)']
    for level, said in (('locked', 'locked (part of what is measured; not set here)'),
                        ('question', 'set on the call for the question')):
        names = [r['param'] for r in rows if r['level'] == level]
        if names:
            out += ['', f'{said}: {", ".join(names)}']
    other = [r for r in rows if r['state'] not in ('adjustable',) and r['level'] not in ('locked', 'question')]
    for r in other:
        out += ['', f'{r["param"]}: {r["state"]}']
    return '\n'.join(out) + '\n'


def history_text(key=None):
    rows = history(key)
    if not rows:
        return f'No change of {key} recorded.\n' if key else f'No change recorded in {db_path()}.\n'
    return _table([{'when': r['at'], 'who': r['by'], 'key': r['key'],
                    'from': '(unset)' if r['old'] is None else _shown(r['old']),
                    'to': '(unset)' if r['new'] is None else _shown(r['new']), 'reason': r['reason']} for r in rows],
                  ('when', 'who', 'key', 'from', 'to', 'reason')) + '\n'


def sources_text():
    """hic doctor's table: each setting, its value and the source it comes from (a database value with who set it
    and when; the reason is in hic settings)."""
    rows = [{'setting': r['key'], 'value': _shown(r['value']),
             'from': r['source'] + (f' ({r["detail"].split(": ", 1)[0]})' if r['source'] == 'settings database' else
                                    f' ({r["detail"]})' if r['detail'] else '')} for r in runtime_rows()]
    labs = stored('parameter')
    rows += [{'setting': k, 'value': _shown(v['value']), 'from': f'settings database ({v["by"]}, {v["at"]}): laboratory '
              'default'} for k, v in labs.items()]
    return (f'Settings, first source wins: {" > ".join(ORDER)}\n'
            + '\n'.join('  ' + line for line in _table(rows, ('setting', 'value', 'from')).splitlines()) + '\n')


def doctor_row():
    """hic doctor's line: the database, what it holds, and the order."""
    labs = stored('parameter')
    runtime = stored('runtime')
    where = str(db_path()) + ('' if db_path().is_file() else ' (none yet)')
    return ('ok', 'Settings', f'{where}: {len(runtime)} runtime settings, {len(labs)} laboratory defaults; order '
            f'{" > ".join(ORDER)}', 'hic settings shows each value and where it comes from' if labs or runtime else '')


def main(argv=None):
    import argparse
    p = argparse.ArgumentParser(prog='hic settings', description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='action')
    sub.add_parser('show', help='runtime settings with their sources, and the laboratory defaults set (the default)')
    q = sub.add_parser('parameters', help='parameters a laboratory may set, or those of one measure or query')
    q.add_argument('name', nargs='?')
    q = sub.add_parser('set', help='set a runtime setting or a laboratory default (<measure or query>.<parameter>)')
    q.add_argument('key'); q.add_argument('value', help='read as YAML, as a call\'s key=value')
    q.add_argument('--reason', required=True, help='why, in one line (kept in the history)')
    q = sub.add_parser('unset', help='go back to the next source (config file or default)')
    q.add_argument('key'); q.add_argument('--reason', required=True, help='why, in one line')
    q = sub.add_parser('history', help='every change, newest first: when, who, from, to, why')
    q.add_argument('key', nargs='?')
    args = p.parse_args(argv)
    try:
        if args.action in (None, 'show'):
            print(show_text(), end='')
        elif args.action == 'parameters':
            print(parameters_text(args.name), end='')
        elif args.action == 'history':
            print(history_text(args.key), end='')
        else:
            value = change(args.key, None if args.action == 'unset' else args.value, args.reason)
            print(f'{args.key}: ' + ('unset' if value is None else f'set to {_shown(value)}') + f' ({db_path()})')
            if '.' in args.key:
                print('Calls that do not give it now use this value; each says so beside the parameter (RESULT.md, '
                      'CARD.md, the run log, the ledger). Jobs computed with another value are not reused for it.')
    except (SettingError, KeyError, OSError, sqlite3.Error) as exc:
        print(f'hic settings: {exc}', file=__import__('sys').stderr)
        return 2
    return 0
