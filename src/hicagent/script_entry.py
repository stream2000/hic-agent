"""Script entries (D72): an operator's own script, run directly in the operator's registered image.

An operator registered with `impl: <file>` and `interpreter: [<argv>]` is not a Python function: each job runs
`<interpreter...> <file> <job.json>` in its environment (`apptainer exec` of the operator's image under the image
runner, the same argv on this machine under `runner: host`). The script reads the job file and writes the result file
the job names; the engine keeps everything around it (compile, facts, reuse keys, checks, delivery).

job.json:    {format: 1, run_id, output_dir, tmp, nproc, inputs: {slot: [{object_id, type, path, internal,
             facts}]}, params, references, result}
result.json: {files: {slot: path relative to output_dir}, facts: {slot: {...}}, stats: {...}}  or  {unavailable: reason}
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import socket
import subprocess
import time

from hicagent.container import APPTAINER, THREAD_LIMITS


def entry_of(name, spec, symbol, source):
    """The registered script entry of an operator spec that declares `interpreter`."""
    interpreter = spec['interpreter']
    if (symbol or spec.get('container') or not isinstance(interpreter, list) or not interpreter
            or not all(isinstance(arg, str) and arg for arg in interpreter)):
        raise ValueError(f'{name}: a script entry is `impl: <file>` (no :function) with `interpreter: [<argv>]`, and '
                         'runs in its own `environment:` (no `container:`)')
    return {'path': source, 'interpreter': list(interpreter)}


def job_document(job):
    context = job.context
    return {'format': 1, 'run_id': context['run_id'],
            'output_dir': str(context['staging']), 'tmp': str(context['tmp']), 'nproc': context['nproc'],
            'inputs': {slot: [{key: obj[key] for key in ('object_id', 'type', 'path', 'internal', 'facts')}
                              for obj in items] for slot, items in job.inputs.items()},
            'params': job.params, 'references': context['references'],
            'result': str(Path(context['tmp']) / 'result.json')}


def argv(job, read=(), write=()):
    """The command of one job: in the operator's image, or on this machine under runner: host."""
    command = [*job.interpreter, str(job.source), str(Path(job.context['tmp']) / 'job.json')]
    environment = job.environment
    if environment['mode'] == 'host':
        return command
    binds = []
    for mode, paths in (('ro', sorted(set(read) - set(write))), ('rw', sorted(write))):
        for path in paths:
            binds += ['-B', f'{path}:{path}:{mode}']
    return [APPTAINER, 'exec', '--containall', '--no-home', '--no-mount', 'hostfs,bind-paths,cwd', *binds,
            '--pwd', str(job.context['tmp']), '--env', ','.join(f'{name}=1' for name in THREAD_LIMITS),
            environment['path'], *command]


def _tail(log, lines=20):
    try:
        return '\n'.join(Path(log).read_text(errors='replace').splitlines()[-lines:])
    except OSError:
        return ''


def _output(job, result):
    staging = Path(job.context['staging'])
    files = {}
    for slot, name in (result.get('files') or {}).items():
        path = staging / name
        if not path.resolve().is_relative_to(staging.resolve()) or not path.is_file():
            raise ValueError(f'result.json names {name!r} for {slot}, which is not a file in output_dir')
        files[slot] = path
    return {'files': files, 'facts': result.get('facts') or {}, 'stats': result.get('stats') or {}}


def run(job, read=(), write=(), launch=subprocess.run, env=None):
    """Run one job of a script entry; returns hicagent.step.StepResult (output or error, trace)."""
    from hicagent.step import StepResult, now
    started, wall = time.monotonic(), now()
    tmp = Path(job.context['tmp'])
    log = tmp / 'entry.log'
    output = error = None
    command = argv(job, read, write)
    try:
        if hashlib.sha256(Path(job.source).read_bytes()).hexdigest() != job.source_sha256:
            raise ValueError(f'Step source changed after dispatch: {job.source}')
        (tmp / 'job.json').write_text(json.dumps(job_document(job), default=str, allow_nan=False))
        with log.open('w') as stream:
            code = launch(command, stdout=stream, stderr=subprocess.STDOUT, cwd=tmp, env=env).returncode
        if code:
            raise RuntimeError(f'script {Path(job.source).name} exited with code {code}')
        result_path = tmp / 'result.json'
        if not result_path.is_file():
            raise RuntimeError(f'script {Path(job.source).name} wrote no result.json')
        result = json.loads(result_path.read_text())
        if 'unavailable' in result:
            error = {'unavailable': str(result['unavailable'])}
        else:
            output = _output(job, result)
    except Exception as exc:
        error = f'{type(exc).__name__}: {exc}'.replace('\n', ' ')[:240]
        if tail := _tail(log):
            error += ' | log tail:\n' + tail
    trace = {'started_at': wall, 'finished_at': now(), 'host': socket.gethostname(), 'entry': 'script',
             'environment': job.environment}
    return StepResult(output, error, time.monotonic() - started, trace)
