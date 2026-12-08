"""Read session records, the run log and ledger from a work folder."""
import json
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from hicrun import runlog


def when(value):
    # the ledger writes the offset as +0900, which datetime.fromisoformat reads only from Python 3.11 on
    text = re.sub(r'([+-]\d\d)(\d\d)$', r'\1:\2', str(value).replace('Z', '+00:00'))
    try:
        value = datetime.fromisoformat(text)
        return value.replace(tzinfo=value.tzinfo or timezone.utc).astimezone(timezone.utc)
    except ValueError:
        return None


def read_text(path):
    return path.read_text(encoding='utf-8', errors='replace') if path and path.is_file() else ''


def local(root, value, *, moved=False):
    """Resolve a recorded file or directory, including old absolute call paths in a copied work folder."""
    if not value:
        return None
    path = Path(value)
    candidates = [root / path]
    if moved:
        candidates.extend(root.joinpath(*path.parts[i:]) for i in range(1, len(path.parts) - 1))
    for candidate in candidates:
        found = candidate.resolve()
        if found.is_relative_to(root) and found.exists():
            return found
    return None


def ledger_rows(work):
    text = read_text(work / 'ledger.jsonl')
    rows = []
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            if index < len(lines) - 1 or text.endswith('\n'):
                raise
    return rows


def _call_paths(work, calls):
    for call in calls:
        path = call.get('result')
        if path and Path(path).name == 'RESULT.md':
            call['path'] = local(work, path, moved=True)
        else:
            call['path'] = None


def _clock(value):
    return datetime.strptime(value, '%H:%M:%S').time()


class History:
    def __init__(self, work, artifact_root=None):
        self.work = Path(work).resolve()
        self.artifact_root = Path(artifact_root).resolve() if artifact_root else self.work
        self.ledger = ledger_rows(self.work)
        self.by_id = {row['id']: row for row in self.ledger if 'id' in row}
        self.calls = runlog.entries(self.work)
        self.sessions = []
        self.outside = []
        _call_paths(self.work, self.calls)
        details = {row['call']: row for row in runlog.calls_of(self.work)}
        indexed = {row.get('id'): (index, row) for index, row in enumerate(self.ledger) if row.get('id')}
        by_result = defaultdict(list)
        for index, row in enumerate(self.ledger):
            if row.get('kind') in {'measure', 'query', 'compare'} and row.get('caller', 'direct') == 'direct':
                if row.get('folder'):
                    by_result[str(Path(row['folder']) / 'RESULT.md')].append((index, row))
        previous = None
        for call in self.calls:
            call['detail'] = details.get(call['number'], {})
            detail = call['detail']
            if 'ledger_id' in detail:
                match = indexed.get(detail['ledger_id'])
            else:
                entries = by_result[call['result']]
                match = next((pair for pair in entries
                              if when(pair[1].get('time')) and when(pair[1]['time']).time() == _clock(call['time'])), None)
                match = match or (entries[0] if entries else None)
                if match:
                    entries.remove(match)
                elif call['status'] == 'failed':
                    match = next((pair for pairs in by_result.values() for pair in pairs
                                  if pair[1].get('error') and pair[1].get(call['kind']) == call['name']
                                  and when(pair[1].get('time')) and when(pair[1]['time']).time() == _clock(call['time'])),
                                 None)
            call['index'], call['record'] = match if match else (None, {})
            if 'session_id' in detail or 'session_id' in call['record']:
                call['session_id'] = detail.get('session_id', call['record'].get('session_id'))
            moment = when(call['record'].get('time'))
            if moment is None and previous:
                moment = datetime.combine(previous.date(), _clock(call['time']), timezone.utc)
                if previous - moment > timedelta(hours=12):
                    moment += timedelta(days=1)
            call['when'] = moment
            previous = moment or previous
        self._sessions()

    def _sessions(self):
        root = self.work / 'sessions'
        if root.resolve().is_relative_to(self.work):
            for path in sorted(root.glob('*/session.json')):
                if not local(self.work, path):
                    continue
                session = json.loads(read_text(path))
                session.update(directory=path.parent.resolve(), id=str(session.get('id') or path.parent.name))
                session['items'] = self._session_calls(session)
                self.sessions.append(session)
        earliest = datetime.min.replace(tzinfo=timezone.utc)
        self.sessions.sort(key=lambda item: when(item.get('started')) or earliest, reverse=True)
        owners = defaultdict(int)
        for session in self.sessions:
            for call in session['items']:
                if 'session_id' not in call:
                    owners[call['number']] += 1
        for session in self.sessions:
            ambiguous = {call['number'] for call in session['items'] if owners[call['number']] > 1}
            if ambiguous:
                session['ambiguous_calls'] = sorted(ambiguous)
                session['items'] = [call for call in session['items'] if call['number'] not in ambiguous]
        claimed = {call['number'] for session in self.sessions for call in session['items']}
        previous = None
        previous_clock = None
        for call in self.calls:
            if call['number'] in claimed:
                previous = previous_clock = None
                continue
            moment = call['when']
            current_clock = datetime.combine(datetime.min.date(), _clock(call['time']))
            if previous and moment:
                gap = moment - previous
            elif previous_clock:
                gap = timedelta(seconds=(current_clock - previous_clock).seconds)
            else:
                gap = timedelta(hours=1)
            if not self.outside or gap >= timedelta(hours=1):
                self.outside.append([])
            self.outside[-1].append(call)
            previous, previous_clock = moment, current_clock
        self.outside.reverse()

    def _session_calls(self, session):
        if session.get('call_attribution') == 'session_id':
            return [call for call in self.calls if call.get('session_id') == session['id']]
        start, end = when(session.get('started')), when(session.get('ended'))
        # The recorded bounds are physical, one-based lines of RUNLOG.md.
        first, last = session.get('runlog_from'), session.get('runlog_to')
        lines = read_text(self.work / 'RUNLOG.md').splitlines()
        selected = set()
        ranged = isinstance(first, int) and isinstance(last, int)
        if ranged:
            for line in lines[max(0, first - 1):last]:
                match = runlog.NUMBER.match(line)
                if match:
                    selected.add(int(match[1]))
        paths = {p / 'RESULT.md' if p.is_dir() else p
                 for value in session.get('calls') or [] if (p := local(self.work, value, moved=True))}
        items = []
        for call in self.calls:
            if 'session_id' in call:
                if call['session_id'] == session['id']:
                    items.append(call)
                continue
            moment = call['when']
            in_time = moment and start and start.replace(microsecond=0) <= moment and (not end or moment <= end)
            if ranged:     # the run log lines the session added decide: a reused call folder is shared by sessions
                if call['number'] in selected and (not moment or not start or in_time):
                    items.append(call)
            elif call['path'] in paths:
                items.append(call)
            elif not paths and first is None and last is None and in_time:
                items.append(call)
        return items

    def answer(self, session):
        return read_text(local(session['directory'], session.get('answer') or 'answer.md'))
