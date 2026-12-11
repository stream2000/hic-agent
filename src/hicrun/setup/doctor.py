"""`hic doctor`: one screen, one line per thing hic needs, each line that is not ready ending with the one command that
fixes it. Exit code 1 when something blocks every run (Python, PyYAML, the analysis library, a container engine), else 0.

  ok    ready
  warn  works, but something is missing that a run may need later (made or pulled on first use), or an agent is not
        set up
  FAIL  no run can work until it is fixed

The engine and image lines come from hicrun.engine and hicrun.fetch. The folders show their free space; `--disk` adds
the space each one takes (it reads every file under them: minutes on a large work folder or shared store). Nothing is
sent over the network. With `--settings`, after the lines, every setting with its value and the source it comes from
(hicrun.settings: the environment, the settings database, the config file, the default; `hic settings` prints the same).

When nothing blocks a run, it ends with what to do next on this machine (start_lines; `hic doctor --next` prints only
that, as the installer's last screen does). It is read from the machine, not asked: the agents found here, an SSH
session, macOS, whether any map is registered. HiCAgent goes on the machine that holds the data, and the agent runs
there; an app on a laptop reaches it through `hic serve`."""
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

from hicrun import config, engine, fetch
from hicrun.fetch import _gb
from hicrun.setup import EXAMPLE, EXAMPLE_DATA, repo, run_text

APPTAINER_INSTALL = ('curl -fsSL https://raw.githubusercontent.com/apptainer/apptainer/v1.5.5/tools/'
                     'install-unprivileged.sh | bash -s - ~/.hicagent/apptainer && ln -sf ~/.hicagent/apptainer/bin/apptainer '
                     '~/.local/bin/   (needs rpm2cpio and cpio; or install Docker or Podman)')
# Claude Code's own installer (code.claude.com/docs/en/setup, checked 2026-12-10): no root, into ~/.local/bin
CLAUDE_INSTALL = 'curl -fsSL https://claude.ai/install.sh | bash'


def _free(path):
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return None


def version():
    """'hicrun <version> (<commit>)' of this checkout."""
    text = (repo() / 'pyproject.toml').read_text() if (repo() / 'pyproject.toml').is_file() else ''
    m = re.search(r'^version\s*=\s*"([^"]+)"', text, re.M)
    commit = run_text(['git', '-C', str(repo()), 'rev-parse', '--short', 'HEAD']) if (repo() / '.git').exists() else ''
    return f'hicrun {m.group(1) if m else "?"}' + (f' ({commit})' if re.fullmatch(r'[0-9a-f]{6,40}', commit) else '')


def check_python():
    v = sys.version_info
    state = 'ok' if v >= (3, 10) else 'fail'
    return state, 'Python', f'{v.major}.{v.minor}.{v.micro} {sys.executable}', \
        '' if state == 'ok' else 'rerun the installer: it makes a private Python 3.12 with uv'


def check_yaml():
    try:
        import yaml
    except ImportError:
        return 'fail', 'PyYAML', 'missing', f'{sys.executable} -m pip install --user pyyaml'
    return 'ok', 'PyYAML', yaml.__version__, ''


def check_config():
    path = config.config_file()
    if not path:
        return 'warn', 'Config', 'no config file: defaults and HICRUN_* variables only', 'hic setup config'
    try:
        config.config()
    except Exception as exc:      # a broken file stops every call
        return 'fail', 'Config', f'{path}: {exc}', f'fix or remove {path}, then hic setup config'
    return 'ok', 'Config', path, ''


def check_assets():
    root = config.assets()
    if not (root / 'images.yaml').is_file():
        return 'fail', 'Library', f'no analysis library at {root}', 'rerun the installer (it fetches the library)'
    n = {kind: len(list((root / kind).glob('*.yaml'))) for kind in ('measures', 'queries')}
    return 'ok', 'Library', f'{root}: {n["measures"]} analyses (hic measure), {n["queries"]} composite analyses ' \
        '(hic query)', ''


def engine_info():
    """{'name', 'version', 'path', 'others'} of the engine in use (hicrun.engine.detect), or name '' with 'why' when
    there is none."""
    found = engine.detect()     # {engine, version, path, chosen_by, others}
    if found.get('engine'):
        return {'name': found['engine'], 'version': found.get('version') or '', 'path': found.get('path') or '',
                'others': found.get('others', {})}
    return {'name': '', 'why': '; '.join(f'{k}: {v}' for k, v in found.get('others', {}).items())
            or 'no Apptainer, Docker or Podman on PATH'}


def docker_store(path):
    """'containerd' when Docker keeps images in the containerd image store (Docker Engine 29 and Docker Desktop by
    default: `docker info` reports driver-type io.containerd.snapshotter.v1), else its storage driver, or ''."""
    out = run_text([path, 'info', '--format', '{{.Driver}} {{json .DriverStatus}}'], timeout=20)
    driver, _, status = out.partition(' ')
    return 'containerd' if 'io.containerd.snapshotter' in status else driver if re.fullmatch(r'[\w.-]+', driver) else ''


def check_engine():
    info = engine_info()
    if not info.get('name'):
        return 'fail', 'Engine', info.get('why') or 'no container engine', APPTAINER_INSTALL
    text = f'{info["name"]} {info.get("version", "")} {info.get("path", "")}'.strip()
    if info['name'] == 'docker' and docker_store(info['path']) == 'containerd':
        # hic finds an image loaded there by the ID the load gave it (fetch: .<name>.oci-loaded.json)
        text += '; containerd image store (handled: nothing to change)'
    if info['name'] == 'docker' and 'colima' in run_text([info['path'], 'context', 'show'], timeout=20).lower():
        text += '; Colima'
        if platform.system() == 'Darwin' and platform.machine() in ('arm64', 'aarch64'):
            # the registered images are linux/amd64: on Apple silicon they run under emulation unless Rosetta is on
            text += ' (images are linux/amd64; if runs are slow: colima stop && colima start --vm-type vz --vz-rosetta)'
    return 'ok', 'Engine', text, ''


def check_docker_config():
    """A Docker client config whose credsStore or credHelpers name a helper that is not on PATH (a Docker Desktop left
    behind: credsStore "desktop"): every `docker pull` then fails with "error getting credentials"."""
    if engine.detect().get('engine') != 'docker':
        return None
    path = Path(os.environ.get('DOCKER_CONFIG') or Path.home() / '.docker') / 'config.json'
    try:
        conf = json.loads(path.read_text())
    except OSError:
        return None
    except ValueError as exc:
        return 'warn', 'Docker config', f'{path} is not JSON ({exc}): docker may refuse to start', \
            f'fix {path}, or move it away (mv {path} {path}.bak)'
    helpers = ([('credsStore', conf['credsStore'])] if conf.get('credsStore') else []) + \
        [(f'credHelpers {host}', name) for host, name in (conf.get('credHelpers') or {}).items()]
    missing = [(key, name) for key, name in helpers if not shutil.which(f'docker-credential-{name}')]
    if not missing:
        return None
    said = ', '.join(f'{key}: "{name}"' for key, name in missing)
    return ('warn', 'Docker config', f'{path} names a credential helper that is not on PATH ({said}, looked for '
            f'docker-credential-{missing[0][1]}): docker pull fails with "error getting credentials"',
            f'cp {path} {path}.bak, then delete from {path} '
            + ', '.join(f'the "{key}" entry' if key == 'credsStore' else f'"{key.split()[1]}" inside "credHelpers"'
                        for key, _ in missing) + ' (hic does not edit it)')


def check_images():
    from hicrun import catalog
    try:
        images = catalog.images()
    except OSError:
        return None
    present = {name: fetch.image_status(name).get('present') for name in images}
    have = sum(map(bool, present.values()))
    missing = sum(images[n].get('size') or 0 for n, ok in present.items() if not ok)
    where = f'{config.images()}: {have} of {len(images)} present'
    if have == len(images):
        return 'ok', 'Images', where, ''
    free = _free(config.images())
    room = f'{_gb(free)} free' if free is not None else 'free space unknown'
    return ('warn', 'Images', f'{where}; the rest ({_gb(missing)}) are pulled on first use; {room}',
            'hic setup images --all   (optional: pull them all now)')


def check_light_images():
    """The edition, i.e. the prefer_light_images setting (the installer's --edition): light, where a small image stands
    in for the one an analysis names, or full, the images the analyses name."""
    from hicrun import catalog
    try:
        pairs = [(name, rec['same_results_as']['image'], rec['same_results_as'].get('measures') or ())
                 for name, rec in catalog.images().items() if rec.get('same_results_as')]
    except (OSError, KeyError, TypeError):
        return None
    if not pairs:
        return None
    def counted(listed):
        n = len(set(listed) - {'compare'})
        return f'{n} analys{"i" if n == 1 else "e"}s' + (' and the comparison step' if 'compare' in listed else '')
    said = '; '.join(f'{name} for {counted(listed)} of {donor}' for name, donor, listed in pairs)
    where = config.config_file() or str(config.user_config())
    if config.prefer_light_images():
        return ('ok', 'Edition', f'light (prefer_light_images on): {said}, registered as giving the same outputs',
                f'full edition, the images the analyses name: prefer_light_images: '
                f'false in {where}, or HICRUN_PREFER_LIGHT_IMAGES=0')
    return ('ok', 'Edition', 'full (prefer_light_images off): every analysis runs in the image it names',
            f'light edition: prefer_light_images: true in {where} runs {said} instead')


def check_references():
    root = config.references()
    have = sorted(p.name for p in root.iterdir() if p.is_dir() and not p.name.startswith(('_', '.'))) \
        if root.is_dir() else []
    if have:
        shown = ', '.join(have[:8]) + (f' and {len(have) - 8} more' if len(have) > 8 else '')
        return 'ok', 'References', f'{root}: {shown}', ''
    return 'warn', 'References', f'none at {root}; made for an assembly when an analysis first needs it', \
        'hic setup references hg38   (optional: prepare one now)'


def check_registry():
    from hicrun import data
    roots = config.registry_roots()
    if not roots:
        return 'warn', 'Registry', 'no registry folder configured', 'hic setup config'
    try:
        names = sorted(data.datasets())
    except Exception as exc:
        return 'fail', 'Registry', f'{":".join(map(str, roots))}: {exc}', 'fix the registration named above'
    shown = ', '.join(names[:6]) + (f' and {len(names) - 6} more' if len(names) > 6 else '')
    return 'ok', 'Registry', f'{":".join(map(str, roots))}: {len(names)} dataset(s){": " + shown if names else ""}', \
        '' if names else 'tell your agent where your maps are: it registers them (hic register)'


def check_work():
    work = config.work()
    probe = work if work.exists() else next((p for p in work.parents if p.exists()), None)
    if probe is None or not os.access(probe, os.W_OK):
        return 'fail', 'Work folder', f'{work}: not writable', 'set work: in the config to a folder you can write'
    free = _free(work)
    return 'ok', 'Work folder', f'{work} ({_gb(free)} free)' if free is not None else str(work), ''


def check_agents():
    from hicrun.setup import agents
    found = agents.detect()
    if not found:
        return [('warn', 'Agents', 'no coding agent on PATH (claude, codex, agy, gemini): hic works alone; '
                 '`hic ask` and the agents\' chats need one', 'install Claude Code or Codex, then hic setup agents')]
    skills = agents.status()
    rows = []
    for a in found:
        skill = skills.get(a['name'], 'missing')
        login = a['logged_in'] or 'not logged in'
        text = f'{a["version"] or a["path"]}; {login}; skill {skill}'
        skill_fix = '' if skill == 'installed' else 'hic setup agents' if skill in ('missing', 'outdated') else \
            f'{agents.link_path(a["name"])} is not hic\'s: move it away, then hic setup agents'
        if a['name'] == 'codex':          # the rules file that lets Codex run hic outside its sandbox (agents.py)
            rules = agents.codex_rules_state()
            text += ('; hic\'s analysis commands run without approval, outside its sandbox (rules)' if rules == 'installed'
                     else f'; rules {rules}: hic\'s commands stay in its sandbox, where they cannot write ./hic')
            if rules != 'installed' and not skill_fix:
                skill_fix = 'hic setup agents' if rules != 'other' else \
                    f'{agents.codex_rules_path()} is not hic\'s: move it away, then hic setup agents'
        if not a['logged_in']:            # the agent says so itself (agents.detect asks it): its run cannot start
            from hicrun.setup import start
            blocker = start.logged_out(a['name']) if a['name'] in ('claude', 'codex') else None
            also = f', and {skill_fix}' if skill_fix else ''
            fix = f'{blocker.fix}{also}; then {start.THEN_DOCTOR}' if blocker else a['login_command'] + also
            rows.append(('warn', a['name'], f'{a["version"] or a["path"]}; not logged in (its login has expired, or '
                         f'was never made); skill {skill}', fix))
        elif skill_fix:
            rows.append(('warn', a['name'], text, skill_fix))
        else:
            rows.append(('ok', a['name'], text, ''))
    return rows


def check_engine_disk():
    found = engine.detect()
    kind = found.get('engine')
    if kind not in ('docker', 'podman'):
        return None
    try:
        args = [found['path'], 'system', 'df', '--format', 'json']
        got = subprocess.run(args, capture_output=True, text=True, timeout=10, check=True)
        if kind == 'docker':
            sizes = {row['Type']: row['Size'] for row in map(json.loads, got.stdout.splitlines())}
        else:
            sizes = {row['Type']: row['RawSize'] for row in json.loads(got.stdout)}
            sizes = {name: _gb(int(size)) for name, size in sizes.items()}
        text = ', '.join(f'{category} {sizes[category]}' for category in ('Images', 'Build Cache') if category in sizes)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        text = ''
    return 'ok', f'{kind.capitalize()} disk', text or 'size unavailable', ''


def check_disk():
    """The space each folder takes, and the engine's own store: read file by file, so only with --disk."""
    from hicrun.clean import disk_size
    rows = []
    for label, path in (('Image files', config.images()), ('Reference files', config.references()),
                        ('Work files', config.work()), ('Cache', config.cache()), ('Heavy store', config.heavy_store())):
        text = f'{path}: {_gb(disk_size(path))} on disk' if path else 'unconfigured'
        rows.append(('ok', label, text, ''))
    return rows + [check_engine_disk()]


def check_own_code():
    """How headless Claude Code and Codex (hic ask, hic serve) run code of their own here (hicrun.setup.ask.decide, the
    rule each run follows), each started once as a run would start it (hicrun.setup.start.check: `--version`). Rows: the agents that start, then one warn row a blocker with its fix (a
    login is said on the agent's own line)."""
    from hicrun.setup import agents, ask, start
    eng = engine_info().get('name')
    installed = {a['name'] for a in agents.detect()}
    said, rows = {}, []
    for agent, label in (('claude', 'Claude Code'), ('codex', 'Codex')):
        access = ask.decide(agent, eng, cli=True)
        found = [b for b in start.check(agent, max_age=600, cli=True) if b.kind not in ('login', 'installed')] \
            if agent in installed else [b for b in [access.blocker] if b]
        if found:
            rows += [('warn', 'Own code', f'headless {label}: {b.reason}', f'{b.fix}; then {start.THEN_DOCTOR}')
                     for b in found]
        else:
            said.setdefault(access.note + ('' if agent in installed else ' (not installed)'), []).append(label)
    if said:
        rows.insert(0, ('ok', 'Own code', '; '.join(f'headless {" and ".join(who)}: {note}'
                                                    for note, who in said.items()), ''))
    return rows


def checks(disk=False):
    rows = [check_python(), check_yaml(), check_config(), check_assets()]
    if rows[-1][0] == 'ok':
        rows += [check_engine(), check_docker_config(), check_images(), check_light_images(), check_references(),
                 check_registry(), check_work()]
    else:
        rows += [check_engine(), check_docker_config(), check_work()]
    if disk:
        rows += check_disk()
    rows.append(('ok', 'CPU budget', config.cores_text(), ''))
    rows += check_own_code()
    from hicrun import settings
    rows.append(settings.doctor_row())
    return [r for r in rows + check_agents() if r]


def codex_sandbox_starts():
    """Whether Codex's own sandbox can start on this machine (None when it cannot be told): Codex runs each command in
    bubblewrap, which needs unprivileged user namespaces, and some hosts do not allow them (Ubuntu 24.04's AppArmor
    rule, a sysctl). Tested as bubblewrap uses them: a user namespace with the caller mapped to root."""
    unshare = shutil.which('unshare')
    if not sys.platform.startswith('linux') or not unshare:
        return None
    try:
        return subprocess.run([unshare, '--user', '--map-root-user', 'true'], capture_output=True,
                              timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return None


def start_lines(registered=None):
    """The one next step on this machine, read from it: start the agent here (with the skill) and the sentence to say
    (the example maps' when no dataset is registered), else install one in the home, or keep it on the laptop."""
    from hicrun.setup import agents
    found = [a['name'] for a in agents.detect()]
    if registered is None:
        from hicrun import data
        try:
            registered = bool(data.datasets())
        except Exception:
            registered = False
    say = EXAMPLE if registered else EXAMPLE_DATA
    if found:
        linked = [n for n in found if agents.status().get(n) == 'installed']
        run = found[0] + (f' (or {", ".join(found[1:])})' if len(found) > 1 else '')
        codex = ('. Codex\'s own sandbox cannot start on this machine (it needs user namespaces): hic\'s commands run, '
                 'its other commands fail, so start it with codex --sandbox danger-full-access'
                 if 'codex' in found and codex_sandbox_starts() is False else '')
        return [('' if linked else 'Link the HiCAgent skill into your agents (hic setup agents); then ') +
                f'cd to your project folder, run {run} and say what you want, e.g. "{say}"{codex}']
    if os.environ.get('SSH_CONNECTION') or os.environ.get('SSH_CLIENT'):
        return [f'No coding agent here: install Claude Code in your home (no root: {CLAUDE_INSTALL}), run hic setup '
                'agents, then run claude in your project folder (from your laptop, VS Code or Cursor Remote-SSH runs '
                'it here); or keep the agent on your laptop: hic serve --print-mcp-config']
    return [f'No coding agent here: install Claude Code ({CLAUDE_INSTALL}) or Codex, then hic setup agents']


def render(rows, color=False):
    mark = {'ok': 'ok  ', 'warn': 'warn', 'fail': 'FAIL'}
    paint = {'ok': '\033[32m', 'warn': '\033[33m', 'fail': '\033[31;1m'} if color else {}
    width = max(len(r[1]) for r in rows)
    end = '\033[0m' if color else ''
    lines = []
    for state, label, text, fix in rows:
        m = f'{paint.get(state, "")}{mark[state]}{end}'
        lines.append(f'  {m}  {label:<{width}}  {text}' + (f'\n  {"":4}  {"":<{width}}  -> {fix}' if fix else ''))
    return '\n'.join(lines)


def main(argv=None):
    import argparse
    p = argparse.ArgumentParser(prog='hic doctor', description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--missing', action='store_true', help='only the lines that are not ok')
    p.add_argument('--disk', action='store_true', help='also the space each folder takes (reads every file; slow on '
                   'large folders); hic clean --dry-run shows what can be freed')
    p.add_argument('--next', action='store_true', help='only what to do next on this machine (the installer\'s last '
                   'screen)')
    p.add_argument('--settings', action='store_true', help='also every runtime setting with where its value comes from '
                   '(the same table as hic settings)')
    args = p.parse_args(argv)
    if args.next:
        print('\n'.join(f'    {line}' for line in start_lines()))
        return 0
    rows = checks(args.disk)
    shown = [r for r in rows if r[0] != 'ok'] if args.missing else rows
    print(f'HiCAgent doctor: {version()} at {repo()}' + (f' ({len(rows) - len(shown)} items ok)' if args.missing else ''))
    if shown:
        print(render(shown, color=sys.stdout.isatty() and not os.environ.get('NO_COLOR')))
    if args.settings:
        from hicrun import settings
        print('\n' + settings.sources_text(), end='')
    blocking = [r[1] for r in rows if r[0] == 'fail']
    if blocking:
        print(f'\n{len(blocking)} blocking: {", ".join(blocking)}')
        return 1
    from hicrun.setup import agents
    act = list(dict.fromkeys(r[1] for r in rows if r[0] == 'warn' and (r[1] in agents.AGENTS or r[1] == 'Own code')))
    if act:          # the library runs; an agent's run (hic ask, hic serve) waits for these
        print(f'\nReady for analyses. Before an agent runs here (hic ask, hic serve), act on: {", ".join(act)} (above).')
    else:
        print('\nReady: nothing blocks a run.')
    if not args.missing:          # the installer runs --missing, then prints the next steps itself (--next)
        registered = not any(r[1] == 'Registry' and r[3] for r in rows)
        print('Next:\n' + '\n'.join(f'    {line}' for line in start_lines(registered)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
