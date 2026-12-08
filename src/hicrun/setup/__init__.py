"""Setting HiCAgent up on a user's machine and starting it: the default config (`hic setup config`), `hic doctor`, the
coding agents' skills (`hic setup agents`), headless questions (`hic ask`), the demo (`hic demo`) and `hic guide`.

Everything lives in the user's home: ~/.hicagent/ (the code, the config, images, references, registry, work folder,
installed-agents.json) and ~/.local/bin/hic. Nothing here needs root or edits a file it did not write."""
import subprocess
from pathlib import Path

INSTALL_URL = 'https://hicagent.japaneast.cloudapp.azure.com/install.sh'  # the project home; the installer it serves installs from the tarball beside it
INSTALL_LINE = f'curl -fsSL {INSTALL_URL} | bash'


def home():
    """~/.hicagent (read at each call: a session that sets HOME gets its own)."""
    return Path.home() / '.hicagent'


def repo():
    """The checkout this hicrun runs from (src/hicrun/setup -> the repository root)."""
    return Path(__file__).resolve().parents[3]


def usage_path():
    return Path(__file__).resolve().parents[1] / 'USAGE.md'


def run_text(argv, timeout=15):
    """stdout+stderr of a short command, stripped, or '' when it cannot run."""
    try:
        out = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return ''
    return (out.stdout + out.stderr).strip()


def say(*args, **kwargs):
    """print, flushed: progress shows as it happens also when stdout is a file or a pipe."""
    print(*args, **kwargs, flush=True)
