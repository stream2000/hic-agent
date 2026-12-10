"""`hic methods [<session id>|<run log number>]`: a methods section for a paper, from the ledger of that run.

It says what the run did, not what a model remembers: the queries and measures as run with their parameters (the
caller's and the defaults, as each job recorded them), the hicrun and asset-set commits recorded by the run (not the
ones installed now), each image's identity (digest, where it came from, the tools it holds), and the references of
each asset used, from its `sources:` field (read at the run's asset commit when the asset set is a Git checkout that
has it). Without an argument: the last session or call (`hic history`). Markdown on stdout; `--bib` adds BibTeX for
the sources that carry a DOI.

The paragraph is a draft to check: the readings and their interpretation are the user's, from the result pages."""
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

import yaml

from hicrun import catalog, config, fetch

DOI = re.compile(r'\b(10\.\d{4,9}/[^\s;,()]+[^\s;,().])')


def _short(commit):
    return str(commit)[:10] if commit else 'not recorded'


def _value(v):
    """A parameter's value as the methods section gives it: a list whole; a dict (one value per chromosome, as
    map_draw's targets) by its count and, when its values are numbers, their range."""
    if isinstance(v, (list, tuple)):
        return '[' + ', '.join(map(str, v)) + ']'
    if isinstance(v, dict):
        numbers = [x for x in v.values() if isinstance(x, (int, float)) and not isinstance(x, bool)]
        return (f'{{{len(v)} entr{"y" if len(v) == 1 else "ies"}'
                + (f', {min(numbers):,} to {max(numbers):,}' if len(numbers) == len(v) and v else '') + '}')
    return str(v)


def run_rows(key=None, work=None):
    """(title, question, [top ledger rows], every ledger row of the run) for a session id, a run log number or the
    last session or call."""
    from hicrun import calls as calls_mod
    from hicrun.ui.history import History
    h = History(Path(work or config.work()))
    sessions = {s['id']: s for s in h.sessions}
    if key is None:
        found = calls_mod.items(work)
        if not found:
            raise ValueError('no session or call in this work folder yet')
        last = found[-1][1]
        m = re.search(r'  (session (\S+)|call (\d+):)', last)
        key = m.group(2) or m.group(3)
    if key in sessions:
        s = sessions[key]
        # a failed or stopped call made no result the answer reads: its jobs are not part of the methods
        tops, title, question = ([c['record'] for c in s['items'] if c.get('record') and c.get('status') != 'failed'],
                                 f'session {key}', s.get('question'))
        left = [str(c['number']) for c in s['items'] if c.get('status') == 'failed']
        if left:
            title += f' (failed or stopped call{"s" * (len(left) > 1)} {", ".join(left)} left out)'
        if s.get('ambiguous_calls'):
            title += ' (calls with ambiguous attribution omitted)'
    elif key.isdigit() and any(c['number'] == int(key) for c in h.calls):
        c = next(c for c in h.calls if c['number'] == int(key))
        tops, title, question = [c['record']] if c.get('record') else [], f'call {key} ({c["kind"]} {c["name"]})', ''
    else:
        raise ValueError(f'no session or run log number {key!r}: `hic history` lists them')
    tops = [t for t in tops if t]
    if not tops:
        raise ValueError(f'{title} has no ledger entry (a call that failed before it ran, or a plan-only call)')
    by_id = h.by_id
    rows, seen = [], set()

    def add(row):
        if row and row.get('id') not in seen:
            seen.add(row.get('id'))
            rows.append(row)

    for top in tops:
        add(top)
        if top.get('kind') == 'query':
            for r in h.ledger:
                caller = r.get('caller')
                if isinstance(caller, dict) and caller.get('id') == top.get('id'):
                    add(r)
    for r in list(rows):
        for job in r.get('jobs') or []:
            add(by_id.get(job))
        if r.get('kind') == 'compare':
            add(by_id.get(r.get('job')))
    return title, question, tops, rows, h.ledger


def _record_at(kind, name, commit):
    """An asset's record at the run's asset commit (git show), else the installed one; (record, 'at <commit>' or
    'installed now')."""
    try:
        record = catalog.get(name)[1]
    except (KeyError, ValueError):
        return {}, 'not in the installed asset set'
    root = config.assets().resolve()
    path = Path(record.get('_path', ''))
    from hicrun import provenance
    if commit and provenance.revision(root) == commit:
        return record, f'at {_short(commit)}'
    if commit and path.is_file():
        try:
            rel = path.resolve().relative_to(root)
            got = subprocess.run(['git', '-C', str(root), 'show', f'{commit}:{rel}'], capture_output=True, text=True,
                                 timeout=20)
            if got.returncode == 0:
                return yaml.safe_load(got.stdout) or {}, f'at {_short(commit)}'
        except (ValueError, OSError, subprocess.SubprocessError, yaml.YAMLError):
            pass
    return record, 'installed now'


def _image(job, ledger_rows):
    """(name, identity, source, engine, the image it stood in for) of a job's image; a reused job takes them from the
    run that computed it."""
    if not job.get('image'):
        job = next((r for r in ledger_rows if r.get('kind') == 'job' and r.get('key') == job.get('key')
                    and r.get('image')), job)
    return job.get('image'), job.get('image_digest') or job.get('image_sha256'), job.get('image_source'), \
        job.get('engine'), job.get('substitute_for')


def methods(key=None, work=None, bib=False):
    title, question, tops, rows, everything = run_rows(key, work)
    prov = next((r['provenance'] for r in tops + rows if r.get('provenance')), {})
    jobs = [r for r in rows if r.get('kind') == 'job' and not r.get('error')]      # a failed job computed nothing
    # the parameters a measure call did not read, by its jobs: those that make an input given to it (reference_loops'
    # calling settings when calls= is given; api._made records them in the call's params)
    not_read = {job: set((r.get('params') or {}).get('_not_read') or []) for r in rows if r.get('kind') == 'measure'
                for job in r.get('jobs') or []}
    params, images, recipes = {}, {}, {}
    for j in jobs:
        m = j.get('measure')
        for k, v in (j.get('params') or {}).items():
            if not k.startswith('_') and k not in not_read.get(j.get('id'), ()):
                params.setdefault(m, {}).setdefault(k, [])
                if _value(v) not in params[m][k]:
                    params[m][k].append(_value(v))
        name, ident, source, eng, stands_for = _image(j, everything)
        if name:
            images.setdefault(name, {'id': ident, 'source': source, 'engine': eng, 'measures': set(),
                                     'for': stands_for})['measures'].add(m)
        if j.get('recipe'):
            recipes[m] = j['recipe']
    changed = {}
    for r in rows:
        if r.get('kind') == 'measure':
            changed.setdefault(r.get('measure'), set()).update((r.get('changed') or {}).keys())
    queries = [r for r in rows if r.get('kind') == 'query']
    measures = list(dict.fromkeys(j.get('measure') for j in jobs if j.get('measure')))
    commit = prov.get('assets_commit')
    known = catalog.images() if images else {}

    out = [f'# Methods: {question or title}', '']
    if question:
        out += [f'From {title} of {config.work()}.', '']
    # the paragraph
    words = []
    datasets = {}
    for row in rows:
        if name := row.get('dataset'):
            assemblies, selections = datasets.setdefault(name, (set(), {}))
            if assembly := row.get('assembly'):
                assemblies.add(assembly)
            for sample, condition in (row.get('samples') or {}).items():
                selections.setdefault(sample, set()).add(condition)
    data = []
    for name, (assemblies, selections) in datasets.items():
        details = sorted(assemblies)
        if selections and all(len(labels) == 1 and None not in labels for labels in selections.values()):
            counts = Counter(next(iter(labels)) for labels in selections.values())
            details.extend(f'{condition} {count} map{"s" if count != 1 else ""}'
                           for condition, count in sorted(counts.items()))
        data.append(f'{name} ({", ".join(details)})' if details else name)
    words.append(f'Contact maps of dataset{"s" * (len(data) > 1)} {"; ".join(data) or "(not recorded)"} were '
                 'analysed with hicrun '
                 f'{prov.get("hicrun_version") or ""} (HiCAgent; commit {_short(prov.get("core_commit"))}) and its '
                 f'asset set (commit {_short(commit)}'
                 + (f', content {prov["assets_digest"]}' if prov.get('assets_digest') else '') + ').')
    for q in queries:
        spec = (_record_at('query', q.get('query'), commit)[0].get('parameters') or {})
        default = {k: (v or {}).get('default') if isinstance(v, dict) else v for k, v in spec.items()}
        values = {k: v for k, v in (q.get('params') or {}).items() if v not in (None, '')}
        given = ', '.join(f'{k}={_value(v)}' for k, v in values.items() if k not in default or v != default[k])
        rest = ', '.join(f'{k}={_value(v)}' for k, v in values.items() if k in default and v == default[k])
        words.append(f'The registered query {q.get("query")} ran with {given or "its defaults"}'
                     + (f' (the other parameters at their defaults: {rest})' if given and rest else '') + '.')
    if measures:
        new, reused = sum(1 for j in jobs if not j.get('reused')), sum(1 for j in jobs if j.get('reused'))
        words.append(f'It ran the measures {", ".join(measures)}: {len(jobs)} jobs ({new} computed, {reused} reused '
                     'from earlier identical jobs), each the measure\'s registered recipe in a container image')
        words[-1] += (' (' + '; '.join(f'{n}: {_tools(known.get(n))}' for n in images) + ').') if images else '.'
    words.append('Parameters not set by the call took the defaults recorded in the asset set, with the sources given '
                 'below.')
    out += [' '.join(' '.join(w.split()) for w in words), '']
    if params:
        out += ['## Parameters as run', '', '`*`: set by the call; the others are the measure\'s defaults.', '']
        for m in measures:
            items = [f'{k}={"|".join(v)}' + ('*' if k in changed.get(m, ()) else '') for k, v in params[m].items()]
            out.append(f'- **{m}**' + (f' (recipe {recipes[m]})' if m in recipes else '') + ': ' + ', '.join(items))
        out.append('')
    out += ['## Software', '',
            f'- hicrun {prov.get("hicrun_version") or "(version not recorded)"}, commit '
            f'{prov.get("core_commit") or "not recorded"}',
            f'- asset set, commit {commit or "not recorded"}'
            + (f' (content sha256 {prov["assets_digest"]})' if prov.get('assets_digest') else '')]
    for name, it in images.items():
        src = it['source'] or _source(known.get(name))
        out.append(f'- image {name}: {it["id"] or "identity not recorded"}' + (f'; from {src}' if src else '')
                   + (f'; run with {it["engine"]}' if it.get('engine') else '')
                   + (f'; holds {known[name]["contains"]}' if (known.get(name) or {}).get('contains') else '')
                   + (f'; {fetch.substitute_text(name, it["for"])}' if it.get('for') else ''))
    out.append('')
    refs, where = {}, {}
    for kind, names in (('query', [q.get('query') for q in queries]), ('measure', measures)):
        for name in names:
            record, at = _record_at(kind, name, commit)
            if not record:
                continue          # hicrun's own steps (compare) are not assets
            where.setdefault(at, []).append(name)
            for s in record.get('sources') or []:
                base, note = _citation(s)
                notes = refs.setdefault(base, [])
                if note and note not in notes:
                    notes.append(note)
    said = '; '.join(f'{", ".join(n)} {a}' if len(where) > 1 else f'each {a}' for a, n in where.items())
    out += ['## References', '', f'From the `sources:` field of each query and measure used ({said}), one line per '
            'work, with what each asset cites it for:', '']
    out += [f'{i}. {b}' + (f' ({"; ".join(n)})' if n else '') for i, (b, n) in enumerate(refs.items(), 1)] \
        or ['(no sources recorded)']
    refs = list(refs)
    dois = [(s, DOI.search(s).group(1)) for s in refs if DOI.search(s)]
    if bib:
        out += ['', '## BibTeX', '']
        if dois:
            out += ['```bibtex'] + [f'@misc{{ref{i},\n  doi = {{{d}}},\n  note = {{{s}}}\n}}' for i, (s, d)
                                    in enumerate(dois, 1)] + ['```']
        else:
            out.append('No source carries a DOI: the plain list above is what the assets record.')
    return '\n'.join(out).rstrip() + '\n'


WORK = re.compile(r'^(.+?\b(?:19|20)\d\d\b.*?\d+:[\w.-]*\d)(.*)$')


def _citation(source):
    """(the work, the note) of a sources: entry: 'Crane E. et al. 2015, Nature 523:240-244 (insulation)' gives the
    work up to its pages and the rest as the note. YAML reads an unquoted 'x (tool: y)' as a mapping: joined back."""
    if isinstance(source, dict):
        source = '; '.join(f'{k}: {v}' for k, v in source.items())
    text = ' '.join(str(source).split())
    m = WORK.match(text)
    if not m:
        return text, ''
    note = m.group(2).strip(' ,;')
    if note.startswith('(') and note.endswith(')'):
        note = note[1:-1]
    return m.group(1), note


def _tools(record):
    contains = (record or {}).get('contains') or ''
    return contains.split(' (')[0] if contains else 'tools not listed'


def _source(record):
    src = (record or {}).get('source') or {}
    return src.get('docker') or src.get('url') or ''


def main(argv):
    import argparse
    p = argparse.ArgumentParser(prog='hic methods', description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('run', nargs='?', help='a session id or a run log number (default: the last; hic history lists them)')
    p.add_argument('--bib', action='store_true', help='add BibTeX for the sources that carry a DOI')
    args = p.parse_args(argv)
    try:
        print(methods(args.run, bib=args.bib), end='')
    except (ValueError, OSError) as exc:
        print(f'hic methods: {exc}', file=sys.stderr)
        return 2
    return 0
