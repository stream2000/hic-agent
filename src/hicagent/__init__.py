"""HiCAgent: find, run and inspect a dataset's durable analysis queries."""
__version__ = '0.1.0'


def engine_commit():
    """The commit of the engine code that runs: the COMMIT file beside src/ (a copy made from a commit, as labrun's),
    else the git checkout's HEAD ("+changes" when src/ has uncommitted edits), else HICAGENT_COMMIT, else "unknown".
    The version alone does not pin an engine between releases; the citable version names both."""
    import os
    import subprocess
    from pathlib import Path
    global _COMMIT
    if _COMMIT is None:
        root = Path(__file__).resolve().parents[2]
        stamp = root / 'COMMIT'
        found = stamp.read_text().strip() if stamp.is_file() else ''
        if not found and (root / '.git').exists():
            try:
                git = lambda *a: subprocess.run(['git', '-C', str(root), *a], capture_output=True, text=True,
                                                timeout=10, check=True).stdout.strip()
                found = git('rev-parse', 'HEAD') + ('+changes' if git('status', '--porcelain', '--', 'src') else '')
            except (OSError, subprocess.SubprocessError):
                found = ''
        _COMMIT = found or os.environ.get('HICAGENT_COMMIT') or 'unknown'
    return _COMMIT


_COMMIT = None
from .api import open_workspace
