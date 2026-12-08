"""Source revision identifiers shared by the ledger and replay."""
import json
import os
import re
import subprocess
from functools import lru_cache
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from hicrun import config

CORE = Path(__file__).resolve().parents[2]
COMMIT = re.compile(r'[0-9a-f]{40}')


@lru_cache(maxsize=16)
def revision(root):
    root = Path(root).resolve()
    if not root.is_dir():
        return None
    try:
        proc = subprocess.run(['git', '-C', str(root), 'rev-parse', '--show-toplevel', 'HEAD'],
                              capture_output=True, text=True, check=False)
        lines = proc.stdout.splitlines()
        if proc.returncode == 0 and len(lines) == 2 and Path(lines[0]).resolve() == root and COMMIT.fullmatch(lines[1]):
            return lines[1]
    except FileNotFoundError:
        pass
    for name in ('COMMIT', 'ASSETS_COMMIT'):
        receipt = root / name
        if receipt.is_file():
            parts = receipt.read_text().split()
            if parts and COMMIT.fullmatch(parts[0]):
                return parts[0]
    return None


def core():
    metadata = CORE / 'pyproject.toml'
    if metadata.is_file() and (match := re.search(r'^version\s*=\s*"([^"]+)"', metadata.read_text(), re.M)):
        release = match[1]
    else:
        try:
            release = version('hicagent')
        except PackageNotFoundError:
            release = None
    return {'core_commit': revision(CORE), 'hicrun_version': release}


def asset_content(description):
    match = re.search(r'content sha256 ([0-9a-f]{12})\)', description or '')
    return match[1] if match else None


def snapshot():
    assets = config.assets().resolve()
    description = config.assets_text()
    result = dict(core(), assets_commit=revision(assets))
    if digest := asset_content(description):
        result['assets_digest'] = digest
    if not result['assets_commit'] and assets == CORE / 'assets':
        # Installed archives may omit submodule Git metadata.
        try:
            proc = subprocess.run(['git', '-C', str(CORE), 'rev-parse', 'HEAD:assets'],
                                  capture_output=True, text=True, check=False)
            if proc.returncode == 0 and COMMIT.fullmatch(sha := proc.stdout.strip()):
                result['assets_commit'] = sha
        except FileNotFoundError:
            pass
    if pin := os.environ.get('HICRUN_ASSETS_COMMIT'):
        if result['assets_commit'] is None and COMMIT.fullmatch(pin):
            result['assets_commit'] = pin
    return result


def job_receipt(entry):
    """Keep replay inputs and artifact names in the ledger even if a job folder is later moved or pruned."""
    folder = Path(entry['folder'])
    try:
        descriptor = json.loads((folder / 'job.json').read_text())
        fields = ('inputs', 'params', 'references', 'nproc', 'files', 'image_sha256', 'image_digest', 'backend',
                  'nuclear_chromosomes', 'map_normalization', 'sources', 'input_chroms', 'input_groups', 'contig_base')
        entry['replay'] = {key: descriptor[key] for key in fields if key in descriptor}
        result = json.loads((folder / 'result.json').read_text())
        entry['artifacts'] = {key: result[key] for key in ('tables', 'files') if result.get(key)}
    except (OSError, ValueError):
        # Old cache entries can have no job description. Export reports any missing replay fields.
        pass
