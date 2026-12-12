"""Optional outputs of an outermost call, after its scientific result and run log entry exist.

A section returns Markdown for the end of RESULT.md. A collector reads the finished files.
Both receive a Call, with paths and job references, never the live analysis result. Extensions
run in the caller's Python process. Pick them explicitly for a scope, for example:

    import hicrun as hic
    from hicrun import outputs
    with outputs.use(collectors=(outputs.session_files, my_export)):
        result = hic.measure(...)
    with outputs.use(sections=(), collectors=()):
        result = hic.measure(...)  # only the core files and run records
"""
from __future__ import annotations

import sys
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from hicrun import config, runlog
from hicrun.readings import primary_at_equal_depth
from hicrun.artifacts import atomic_text
from hicrun.call_result import CompareResult, MeasureResult, QueryResult


@dataclass(frozen=True)
class Source:
    """One successful job with tables, including jobs reached through a query or comparison."""
    measure: str
    folder: Path
    label: str
    table_dir: Path
    ledger_id: str
    params: dict
    depth: str = ''

    def reference(self):
        """Information beyond the job ledger row needed to reconstruct the same reading later."""
        return {'job': self.ledger_id, 'folder': self.folder.name, **({'depth': self.depth} if self.depth else {})}


@dataclass(frozen=True)
class Section:
    """A section can expose named files to Python callers, indexed by the source table directory."""
    text: str
    files: dict


@dataclass(frozen=True)
class Call:
    kind: str
    name: str
    number: int
    status: str
    result_path: Path
    work: Path
    session_id: str | None
    sources: tuple[Source, ...]
    measured_folder: Path | None
    reference: str | None = None


def _measures(result):
    if isinstance(result, QueryResult):
        for step in result.results.values():
            yield from _measures(step)
    elif isinstance(result, CompareResult):
        yield from _measures(result.measured)
    elif isinstance(result, MeasureResult):
        yield result


def sources(result):
    """Select the tables of the primary reading. Multiple draws stay separate, never pooled as replicates."""
    selected = []
    with _optional(sources):
        for measure in _measures(result):
            branches = measure.equal_depth if primary_at_equal_depth(measure.record) else []
            for i, branch in enumerate(branches or [measure], 1):
                depth = f'equal depth, draw {i} of {len(branches)}' if branches else ''
                params = deepcopy(branch.params)
                for job in branch.jobs.values():
                    if getattr(job, 'tables', None) and not job.error:
                        selected.append(Source(measure.name, measure.folder, job.label,
                                               Path(next(iter(job.tables.values()))).parent,
                                               getattr(job, 'ledger_id', ''), params, depth))
    return tuple(selected)


def _attach_files(result, files):
    """Keep job.files available on returned objects without writing to shared computation folders."""
    for measure in _measures(result):
        for branch in [measure, *measure.equal_depth]:
            for job in branch.jobs.values():
                if job.tables:
                    folder = Path(next(iter(job.tables.values()))).parent
                    if folder in files:
                        job.files = {**job.files, **files[folder]}


def figures(call):
    """Draw the registered figures and name their files on the page."""
    try:
        from hicrun import figures as drawing
        entries = drawing.draw_call(call)
        files = {}
        for entry in entries:
            if entry.get('job_file'):
                folder = Path(entry['jobs'][0])
                files.setdefault(folder, {})[entry['job_file']] = str(call.result_path.parent / 'figures' / entry['file'])
        return Section('\n'.join(drawing.result_lines(entries)), files)
    except Exception as error:
        return f'## Figures\n- not drawn: {type(error).__name__}: {error}\n'


def session_files(call):
    """Place the final page, figures and tables in the call's session, when it has one."""
    if call.session_id:
        from hicrun import session_folder
        session_folder.collect(call.work, call.session_id, {'number': call.number, 'path': call.result_path},
                               listed_figures_only=True)


_ACTIVE = ContextVar('hicrun_outputs', default=((figures,), (session_files,)))


@contextmanager
def use(*, sections=None, collectors=None):
    """Replace either list for this scope. An omitted list inherits the enclosing selection."""
    current_sections, current_collectors = _ACTIVE.get()
    token = _ACTIVE.set((current_sections if sections is None else tuple(sections),
                         current_collectors if collectors is None else tuple(collectors)))
    try:
        yield
    finally:
        _ACTIVE.reset(token)


@contextmanager
def _optional(handler):
    try:
        yield
    except Exception as error:
        print(f'hic: optional output {getattr(handler, "__name__", type(handler).__name__)} failed: '
              f'{type(error).__name__}: {error}', file=sys.stderr)


def publish(kind, name, result, selected=None):
    """Append optional sections atomically, then offer the same finished page to every collector."""
    sections, collectors = _ACTIVE.get()
    if not sections and not collectors:
        return result.text
    work = config.work().expanduser().resolve()
    running = runlog.running()
    sid = running.record['session_id'] if running else runlog.session_id(work)
    if selected is None:
        selected = sources(result)
    measured = result.measured if isinstance(result, CompareResult) else None
    call = Call(kind, name, result.entry, result.status, result.result_path, work, sid, selected,
                measured.folder if measured else None, result.design.get('reference') if measured else None)
    text = result.text
    for section in sections:
        with _optional(section):
            extra = section(call)
            if isinstance(extra, Section):
                if extra.files and not isinstance(result, CompareResult):
                    _attach_files(result, extra.files)
                extra = extra.text
            if extra is not None and not isinstance(extra, str):
                raise TypeError('a section must return Markdown text or None')
            if extra:
                text = text.rstrip('\n') + '\n\n' + extra.rstrip('\n') + '\n'
    published = result.text
    if text != published:
        with _optional(atomic_text):
            atomic_text(call.result_path, text)
            published = text
    for collect in collectors:
        with _optional(collect):
            collect(call)
    return published
