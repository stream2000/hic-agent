"""The Apptainer sandbox an agent runs its own code in: a private root with the host's /usr, the agent's binary, a home
of its own and only the folders bound into it, so the agent can run anything (permissions skipped) and reach nothing
else. The evaluation's launcher (eval/run.py) and `hic ask` (hicrun.setup.ask, for `hic serve` too) build theirs with
these functions, so the agent `hic ask` gives the user is the agent the evaluation measures.

A bind is (source on the host, target inside, 'ro' or 'rw').

  available()                          True when Apptainer can run a sandbox here (the binary and /dev/fuse)
  host_binds()                         the host's /usr and the few files of /etc a program needs, read-only
  engine_binds()                       what Apptainer needs inside, so a job image can start in the sandbox
  agent_launch(agent)                  the agent's program at /opt/agent (a launcher script: the program it runs)
  agent_binds(agent, home)             agent_launch's binds and the agent's login in the sandbox's home
  build(root, binds)                   the private root: a mount point for each bind, /etc/passwd and /etc/group
  command(root, binds, env, pwd, ...)  the `apptainer exec` argv, ending in `env -i <env>`: the agent's argv follows

The login file is bound read-write so a token refresh inside reaches the user's own file; the callers keep it out of
what they archive (agent_binds returns its path in the home as a secret)."""
import os
import platform
import re
import shutil
from pathlib import Path

CA_FILE = Path('/etc/ssl/certs/ca-certificates.crt')
HOST_FILES = ('/usr/bin', '/usr/lib', '/usr/lib64', '/usr/libexec', '/usr/sbin', '/usr/share', str(CA_FILE),
              '/etc/ld.so.cache', '/etc/resolv.conf', '/etc/hosts', '/etc/nsswitch.conf')
FUSE = Path('/dev/fuse')
AGENT_DIR = '/opt/agent'


def available():
    """True when an Apptainer sandbox can run here: `apptainer` on PATH and /dev/fuse (for the job images inside)."""
    return bool(shutil.which('apptainer')) and FUSE.exists()


def host_binds():
    return [(Path(p), p, 'ro') for p in HOST_FILES if Path(p).exists()]


def engine_binds():
    """Apptainer's configuration and /dev/fuse, and its install folder when the host binds do not hold it (/usr/local
    on some hosts, an unprivileged install in a home), so `apptainer exec <image>` works inside the sandbox."""
    binds = [(Path('/etc/apptainer'), '/etc/apptainer', 'ro'), (Path('/var/lib/apptainer'), '/var/lib/apptainer', 'ro'),
             (FUSE, str(FUSE), 'rw')]
    found = shutil.which('apptainer')
    if found:
        binary = Path(found).resolve()
        if not any(binary.is_relative_to(p) for p in HOST_FILES):      # /usr/local/bin, ~/apptainer/bin: its tree
            prefix = binary.parent.parent
            binds.append((prefix, str(prefix), 'ro'))
    return binds


ELF_MACHINE = {'x86_64': 62, 'amd64': 62, 'aarch64': 183, 'arm64': 183}       # e_machine of this machine's programs


def _elf_machine(path):
    """The e_machine of an ELF program (62 x86-64, 183 aarch64), or None for anything else (a script)."""
    try:
        with open(path, 'rb') as handle:
            head = handle.read(20)
    except OSError:
        return None
    if len(head) < 20 or head[:4] != b'\x7fELF':
        return None
    return int.from_bytes(head[18:20], 'little' if head[5] == 1 else 'big')


def _node_script(path):
    """True for a Node.js launcher: a .js, .cjs or .mjs file, or one whose first line runs node."""
    if path.suffix in ('.js', '.cjs', '.mjs'):
        return True
    try:
        with open(path, 'rb') as handle:
            first = handle.readline(200)
    except OSError:
        return False
    return first.startswith(b'#!') and b'node' in first


def launched(path, name):
    """The file a command really runs. `path` itself when it is a program; a launcher script (npm's codex.js, which
    execs the native program of its platform package; an old Claude Code cli.js) is followed to the program named
    `name` (or `name`.exe) built for this machine inside its package, else inside the node_modules folder that holds
    the package. When there is none, the script itself (agent_launch runs it with node)."""
    if _elf_machine(path) is not None or not _node_script(path):
        return path
    package = next((p for p in path.parents if (p / 'package.json').is_file()), None)
    if package is None:
        return path
    machine = ELF_MACHINE.get(platform.machine().lower())
    tree = next((p for p in package.parents if p.name == 'node_modules'), None)
    for place in [package] + ([tree] if tree else []):
        found = sorted((p for p in place.rglob('*') if p.name in (name, f'{name}.exe') and p.is_file()
                        and os.access(p, os.X_OK) and _elf_machine(p) == machine), key=lambda p: (len(p.parts), str(p)))
        if found:
            return found[0]
    return path


def agent_binary(agent):
    """The program the agent's command runs (launched), or None when it is not on PATH."""
    found = shutil.which(agent)
    return launched(Path(found).resolve(), agent) if found else None


def agent_launch(agent, binary=None):
    """(binds, argv inside) of the agent's program: a program at /opt/agent (Codex: its folder, for the helpers beside
    it; Claude Code: the file, at /opt/agent/claude); a script with no program beside it (launched): node at
    /opt/agent/node and the script's package at its own path, run as node <script>. ValueError when nothing runs."""
    program = launched(Path(binary), agent) if binary else agent_binary(agent)
    if program is None:
        raise ValueError(f'no `{agent}` on PATH: the sandbox binds the agent\'s own program')
    if not _node_script(program):
        if agent == 'codex':
            return [(program.parent, AGENT_DIR, 'ro')], [f'{AGENT_DIR}/{program.name}']
        return [(program, f'{AGENT_DIR}/{agent}', 'ro')], [f'{AGENT_DIR}/{agent}']
    node = shutil.which('node')
    if not node:
        raise ValueError(f'{program} is a Node.js script with no program of this machine beside it, and node is not on '
                         'PATH')
    package = next((p for p in program.parents if (p / 'package.json').is_file()), program.parent)
    return ([(Path(node).resolve(), f'{AGENT_DIR}/node', 'ro'), (package, str(package), 'ro')],
            [f'{AGENT_DIR}/node', str(program)])


def agent_binds(agent, home, binary=None, env=None):
    """(the program's binds, login binds, secrets) for the agent: agent_launch's binds; its login file inside `home`
    (the host folder that is the sandbox's home), bound read-write, and Codex's config.toml read-only with the model
    catalog it names (model_catalog_json) at its own path: bound after the home. The login is found from `env`
    (CODEX_HOME, CLAUDE_CONFIG_DIR; default this process's environment). `secrets` are those files' paths relative to
    `home`."""
    env = os.environ if env is None else env
    own, _ = agent_launch(agent, binary)
    binds, secrets = [], []
    if agent == 'codex':
        login = Path(env.get('CODEX_HOME') or '~/.codex').expanduser()
        (home / '.codex').mkdir(mode=0o700, exist_ok=True)
        for name in ('auth.json', 'config.toml'):
            if (login / name).is_file():
                (home / '.codex' / name).touch(mode=0o600)
                binds.append((login / name, f'/home/agent/.codex/{name}', 'rw' if name == 'auth.json' else 'ro'))
                secrets.append(f'.codex/{name}')
        named = re.search(r'^model_catalog_json\s*=\s*"([^"]+)"', (login / 'config.toml').read_text(), re.M) \
            if (login / 'config.toml').is_file() else None
        if named and Path(named[1]).is_file():
            binds.append((Path(named[1]), named[1], 'ro'))
    else:
        credentials = Path(env.get('CLAUDE_CONFIG_DIR') or '~/.claude').expanduser() / '.credentials.json'
        (home / '.claude').mkdir(mode=0o700, exist_ok=True)
        if credentials.is_file():
            (home / '.claude/.credentials.json').touch(mode=0o600)
            binds.append((credentials, '/home/agent/.claude/.credentials.json', 'rw'))
            secrets.append('.claude/.credentials.json')
    return own, binds, secrets


def build(root, binds):
    """Make the private root at `root`: /bin, /lib, ... as links into /usr, a mount point for every bind, and an
    /etc/passwd and /etc/group naming the user `agent` (this user's ids)."""
    root.mkdir(parents=True, exist_ok=True)
    for link in ('bin', 'lib', 'lib64', 'sbin'):
        if not (root / link).is_symlink():
            (root / link).symlink_to('usr/' + link)
    folders = [(Path(t), s) for s, t, _ in binds if s.is_dir()]
    for source, target, _ in binds:
        # the mount point in the root, and in the source of a folder bound above it (a work folder under /tmp, which
        # is a folder of the sandbox's own): that folder's mount hides the root's
        places = [root / target.lstrip('/')] + [outer / Path(target).relative_to(above) for above, outer in folders
                                                  if Path(target) != above and Path(target).is_relative_to(above)]
        for place in places:
            if place.exists():
                continue
            place.parent.mkdir(parents=True, exist_ok=True)
            if source.is_dir():
                place.mkdir(exist_ok=True)
            elif source != FUSE:
                place.touch()
    for path in ('proc', 'sys', 'dev', 'run'):
        (root / path).mkdir(exist_ok=True)
    (root / 'dev/fuse').touch()
    (root / 'etc').mkdir(exist_ok=True)
    (root / 'etc/passwd').write_text(f'root:x:0:0::/root:/bin/false\nagent:x:{os.getuid()}:{os.getgid()}:Agent:'
                                     '/home/agent:/bin/bash\n')
    (root / 'etc/group').write_text(f'root:x:0:\nagent:x:{os.getgid()}:\n')
    return root


def command(root, binds, env, pwd, gpu=False, own_pids=True):
    """The argv that runs a program in the sandbox: `apptainer exec` with only the given binds (no home, no host
    folders), then `env -i` with `env` (a list of KEY=VALUE); append the program's argv. `own_pids` gives the sandbox
    its own process ids (--containall); without it (--contain --cleanenv --ipc) the processes inside keep the host's
    ids, so a call record written inside can be read and stopped from outside (hicrun.detach)."""
    flags = ['--containall'] if own_pids else ['--contain', '--cleanenv', '--ipc']
    argv = ['apptainer', 'exec', *flags, '--no-home', '--no-mount', 'hostfs,bind-paths', '--pwd', pwd]
    if gpu:
        argv.insert(2, '--nv')
    for source, target, mode in binds:
        argv += ['-B', f'{source}:{target}:{mode}']
    return argv + [str(root), '/usr/bin/env', '-i', *env]
