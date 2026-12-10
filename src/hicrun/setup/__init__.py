"""Setting HiCAgent up on a user's machine and starting it: the default config (`hic setup config`), `hic doctor`, the
coding agents' skills (`hic setup agents`), headless questions (`hic ask`) and `hic guide`.

Everything lives in the user's home: ~/.hicagent/ (the code, the config, images, references, registry, work folder,
installed-agents.json) and ~/.local/bin/hic. Nothing here needs root or edits a file it did not write."""
import subprocess
from pathlib import Path

from hicrun.fetch import MIRRORS

INSTALL_URL = 'https://hicagent.japaneast.cloudapp.azure.com/install.sh'  # the project home; the installer it serves installs from the tarball beside it
INSTALL_LINE = f'curl -fsSL {INSTALL_URL} | bash'
# the sentences a person says to start, shown by the installer's last screen, `hic doctor --next` and `hic` with no
# arguments: with maps of their own, and with the example maps (docs/your-data.md "Example data": two public Micro-C
# maps on the project site, the upstream copies on OSF as fallbacks)
EXAMPLE = ('My maps are in ~/data/hic (mm10): UT is untreated, IAA is after auxin, two independent replicates each. '
           'What changes after auxin?')
EXAMPLE_MAPS = tuple(copy for copy, _ in MIRRORS.values() if copy.endswith('.mcool'))   # their portal copies: UT, IAA
EXAMPLE_DATA = (f'Register the two example maps at {EXAMPLE_MAPS[0]} and {EXAMPLE_MAPS[1]} (RAD21 degron mouse ES '
                'cells, untreated UT and auxin IAA, mm10) as demo_rad21, then tell me what changes when cohesin is '
                'removed.')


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
