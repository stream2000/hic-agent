"""The asset catalog: measures (the semantic layer), verified queries and method notes (a decision that applies across
measures, written once: methods/), read from flat YAML, and the analysis families that place them (families.yaml: the
standard sub-questions of one kind of analysis, and which query or measure answers each). Nothing is compiled."""
import re
from functools import lru_cache
from pathlib import Path

import yaml

from hicrun import config
from hicrun.result import check_record

WORD = re.compile(r'[a-z0-9]+')
STOP = {'the', 'a', 'an', 'and', 'or', 'of', 'in', 'on', 'to', 'is', 'are', 'how', 'do', 'does', 'what', 'which',
        'between', 'with', 'by', 'for', 'from', 'use', 'maps', 'map', 'data', 'hi', 'c', 'hic', 'their', 'there',
        'that', 'this', 'be', 'it', 'as', 'at', 'differ', 'difference', 'change', 'changes'}


def _load(kind):
    root = config.assets() / kind
    out = {}
    for path in sorted(root.glob('*.yaml')):
        record = yaml.safe_load(path.read_text())
        record['_path'] = str(path)
        if kind == 'measures':
            check_record(record)      # readings, problems, decision, auto: a malformed field is refused by name
        out[record['name']] = record
    return out


@lru_cache(maxsize=None)
def measures():
    return _load('measures')


@lru_cache(maxsize=None)
def queries():
    return _load('queries')


@lru_cache(maxsize=None)
def methods():
    """Method notes (`methods/*.yaml`): a cross-cutting decision the set has settled with its reason (the problem, the
    approach, the reading to report, when to deviate), named by every measure that applies it (`methods: [name]`)."""
    return _load('methods')


@lru_cache(maxsize=None)
def families():
    """Analysis families (`families.yaml` of the set): {name: {title, guide, source, aspects: {aspect: sub-question}}}.
    A query or measure joins one by its own fields: `family`, `aspect` (a query: the list of aspects it runs), `question`
    (the scientific question it answers and how it differs from its neighbours; `answers` is taken: a query's example
    questions), `not_for` (what it does not answer and which asset does), and at most one `also_in: <family>/<aspect>`.
    Assets without `family` are not placed yet. These fields do not enter find's word matching: the ranking stays."""
    path = config.assets() / 'families.yaml'
    return (yaml.safe_load(path.read_text()) or {}) if path.is_file() else {}


def placements(record):
    """[(family, aspect or [aspects])] of one record: its own family and its also_in."""
    out = []
    if record.get('family'):
        out.append((record['family'], record.get('aspect')))
    also = record.get('also_in')
    if also and '/' in str(also):
        fam, aspect = str(also).split('/', 1)
        out.append((fam, aspect))
    return out


def members(family):
    """{'queries': [(name, record, aspects)], 'aspects': {aspect: [(kind, name, record)]}} of one family, in the family's
    aspect order; a query's `aspects` are the ones it runs in this family (its own `aspect` list, or its `also_in`
    aspect); within an aspect, queries first."""
    order = list((families().get(family) or {}).get('aspects') or {})
    out = {'queries': [], 'aspects': {a: [] for a in order}}
    for kind, records in (('query', queries()), ('measure', measures())):
        for name, record in records.items():
            for fam, aspect in placements(record):
                if fam != family:
                    continue
                aspects = aspect if isinstance(aspect, list) else [aspect]
                if kind == 'query':
                    out['queries'].append((name, record, aspects))
                for a in aspects:
                    out['aspects'].setdefault(a, []).append((kind, name, record))
    return out


def _one(text):
    return ' '.join(str(text or '').split())


DECISION_LINE = 360        # characters of the forks line before it is cut
GIST = 60                  # characters of what one fork's other reading answers
FORK_GISTS = 1             # other readings shown for one fork before +N more


def _gist(text, n=GIST):
    """The first clause of a text (up to its first ';', ' (' or sentence end), cut at a word before n characters."""
    text = ' '.join(str(text or '').split())
    for stop in ('; ', ' (', '. '):
        i = text.find(stop)
        if i > 0:
            text = text[:i]
    text = text.rstrip(' .:,')
    return text if len(text) <= n else text[:n].rsplit(' ', 1)[0].rstrip(' ,:') + ' ...'


def decision_line(record):
    """The forks of one measure or query in one line, for find and catalog, built from what the definition already
    declares (no field of its own): the parameters marked `decision:` or `auto:` (with their other values, or, for one
    the question sets, what the decision is about), then each fork reading (a beside reading with `differs_by`), named
    by what it differs by and followed by what it answers (its bracketed choices when it says nothing). A fork reading whose `differs_by` names a decision
    parameter (as its head or in its brackets), or whose column ends with one of its values, is that parameter's fork
    and is not written again;
    readings whose `differs_by` share a head ('background (a comparison set)', 'background (shifted positions)') are
    one fork with their answers side by side. A beside reading with no `differs_by` is not a fork. A query's readings
    come from `readings_by_aspect`. '' when the record declares no fork; cut at a fork past DECISION_LINE
    characters."""
    forks, params = [], {}
    for key, entry in (record.get('parameters') or {}).items():
        if not isinstance(entry, dict) or not (entry.get('decision') or entry.get('auto')):
            continue
        default = entry.get('default')
        others = [str(c) for c in entry.get('choices') or [] if str(c) != str(default)]
        if default is None:
            about = _gist(entry.get('decision') or (entry.get('auto') or {}).get('rule'))
            forks.append([f'{key} (you set it)' + (f': {about}' if about else ''), []])
        else:
            forks.append([f'{key} = {default}' + (f' (or {", ".join(others)})' if others else ''), []])
        params[key] = [str(c) for c in entry.get('choices') or []]
    if record.get('readings_by_aspect'):
        besides = [b for spec in record['readings_by_aspect'].values() for b in (spec or {}).get('beside') or []]
    else:
        besides = list((record.get('readings') or {}).get('beside') or [])
    heads = {}
    for b in besides:
        text = ' '.join(str(b.get('differs_by') or '').split())
        if not text:
            continue
        column = str(b.get('column') or '')
        head, _, rest = text.partition(' (')
        rest = rest[:-1] if rest.endswith(')') else rest
        if any(head == k or rest == k or ('_' in k and re.search(rf'\b{re.escape(k)}\b', rest))
               or any(column.endswith(f'_{c}') for c in choices) for k, choices in params.items()):
            continue                          # the fork of a decision parameter, written above
        if head not in heads:
            heads[head] = [head, []]
            forks.append(heads[head])
        gist = _gist(b.get('answers')) or rest
        if gist and gist not in heads[head][1]:
            heads[head][1].append(gist)
    if not forks:
        return ''
    readings = any(b.get('differs_by') for b in besides)
    tail = f' — hic describe {record.get("name")}' + (' gives each reading' if readings else ' says why')
    line = 'forks: '
    for i, (name, gists) in enumerate(forks):
        shown = gists[:FORK_GISTS] + ([f'+{len(gists) - FORK_GISTS} more'] if len(gists) > FORK_GISTS else [])
        piece = ('; ' if i else '') + name + (f': {" / ".join(shown)}' if gists else '')
        if len(line) + len(piece) > DECISION_LINE:
            line += '; ...' if i else piece[:DECISION_LINE - len(line)].rsplit(' ', 1)[0] + ' ...'
            break
        line += piece
    return line + tail


def family_block(family, shown=(), full=False, names_only=False):
    """The text of one family. In full: its title, guide and source, the verified queries that run it, then each
    sub-question with the assets that answer it. Assets under one sub-question are alternatives; the sub-questions
    complement each other. Each asset gets its `question` line unless it is in `shown` (find printed it above); `full`
    (hic catalog <family>) adds `not_for`. `names_only` (a further family on one find page, and the bare hic catalog)
    is the title line and one line of names per sub-question, queries first."""
    f = families().get(family) or {}
    m = members(family)
    lines = [f'== {f.get("title", family)} [family {family}; whole family: hic catalog {family}] ==']
    runs = {}
    for name, _, aspects in m['queries']:
        for a in aspects:
            runs.setdefault(a, []).append(name)
    if names_only:
        for i, (aspect, rows) in enumerate(m['aspects'].items(), 1):
            names = runs.get(aspect, []) + [n for k, n, _ in rows if k != 'query']
            lines.append(f'{i}. {aspect}: {", ".join(names) or "(no asset yet)"}')
        return '\n'.join(lines)
    if f.get('guide'):
        lines.append(_one(f['guide']))
    if f.get('source'):
        lines.append(f'Breakdown from: {_one(f["source"])}')
    for name, record, aspects in m['queries']:
        lines.append(f'Verified query {name} runs sub-questions {", ".join(str(a) for a in aspects)}'
                     + (' (above)' if name in shown else f': {_one(record.get("question"))}'))
        if full and name not in shown and decision_line(record):
            lines.append(f'  {decision_line(record)}')
    lines.append('Sub-questions (assets under one are alternatives; different sub-questions complement each other):')
    asked = (f.get('aspects') or {})
    for i, (aspect, rows) in enumerate(m['aspects'].items(), 1):
        lines.append(f'{i}. {aspect}: {_one(asked.get(aspect, ""))}'
                     + (f' [run by {", ".join(runs[aspect])}]' if aspect in runs else ''))
        rows = [x for x in rows if x[0] != 'query']
        if not rows and aspect not in runs:
            lines.append('   (no asset yet: compute it yourself and say so)')
        for kind, name, record in rows:
            if name in shown and not full:
                lines.append(f'   - {name} (above)')
                continue
            lines.append(f'   - {name}: {_one(record.get("question"))}')
            if full and record.get('not_for'):
                lines.append(f'     not for: {_one(record["not_for"])}')
            if full and decision_line(record):
                lines.append(f'     {decision_line(record)}')
    return '\n'.join(lines)


def catalog_text(family=None):
    """`hic catalog [family]`. With a family: that family in full (guide, source, each asset's question and not_for).
    Without: every family by its title and one line of names per sub-question, then the queries and measures not
    placed in a family yet, by name and title."""
    fams = families()
    if family is not None:
        if family not in fams:
            raise KeyError(f'no family {family!r}; families: {", ".join(fams) or "none yet"}')
        return family_block(family, full=True)
    out = []
    if fams:
        out.append('Analysis families: each sub-question with the queries and measures that answer it. hic catalog '
                   '<family> prints one in full: its guide, source and what each asset answers.\n')
    out += [family_block(f, names_only=True) + '\n' for f in fams]
    placed = {n for f in fams for n, _, _ in members(f)['queries']} | {
        n for f in fams for rows in members(f)['aspects'].values() for _, n, _ in rows}
    rest = [(k, n, r) for k, recs in (('query', queries()), ('measure', measures())) for n, r in recs.items()
            if n not in placed]
    if rest:
        out.append('Not placed in a family yet (hic find reaches them by words; hic describe <name> for the page):')
        out += [f'  [{k}] {n}: {_one(r.get("title"))}' for k, n, r in rest]
    return '\n'.join(out)


def applied_by(name):
    """The queries and measures that declare method note `name`."""
    return [n for records in (queries(), measures()) for n, r in records.items() if name in (r.get('methods') or [])]


@lru_cache(maxsize=None)
def shared_parameters():
    """The set's shared parameter definitions (`parameters.yaml`): {name: {says, source, alternatives}}, written once for
    a name that means the same in every measure; describe uses them where a measure has no text of its own."""
    path = config.assets() / 'parameters.yaml'
    return (yaml.safe_load(path.read_text()) or {}) if path.is_file() else {}


@lru_cache(maxsize=None)
def images():
    return yaml.safe_load((config.assets() / 'images.yaml').read_text())


def get(name):
    if name in queries():
        return 'query', queries()[name]
    if name in measures():
        return 'measure', measures()[name]
    if name in methods():
        return 'method', methods()[name]
    known = sorted(list(queries()) + list(measures()) + list(methods()))
    raise KeyError(f'no query, measure or method note {name!r}; known: {", ".join(known)} (hic find "<words>" searches them)')


# words that carry no topic, for matching a user phrase by its words (STOP also drops topic-light words such as
# 'change', which a phrase may need: "boundary changes")
FUNCTION = {'the', 'a', 'an', 'and', 'or', 'of', 'in', 'on', 'to', 'is', 'are', 'how', 'do', 'does', 'what', 'which',
            'with', 'by', 'for', 'from', 'their', 'there', 'that', 'this', 'be', 'it', 'as', 'at', 'hi', 'c'}


def _stem(word):
    """Plural to singular, so 'boundaries' meets 'boundary' and 'losses' meets 'loss' (a plain suffix rule)."""
    if len(word) > 4 and word.endswith('ies'):
        return word[:-3] + 'y'
    if len(word) > 4 and word.endswith(('sses', 'shes', 'ches', 'xes')):
        return word[:-2]
    if len(word) > 3 and word.endswith('s') and not word.endswith(('ss', 'us', 'is')):
        return word[:-1]
    return word


def _words(text):
    return [w for w in WORD.findall(str(text).lower()) if w not in STOP]


def _content(text):
    return {_stem(x) for x in WORD.findall(str(text).lower()) if x not in FUNCTION}


def _text(record):
    parts = [record.get('name', '').replace('_', ' '), record.get('title', ''), record.get('says', ''),
             ' '.join(record.get('user_says', []) or []), ' '.join(record.get('answers', []) or [])]
    return ' '.join(parts)


def find(text, limit=8):
    """Queries, measures and method notes ranked by word overlap with `text` (title, says, user phrases; a method note
    by its name, title and user phrases only, so it does not crowd out the measures on an analysis question). A user phrase found in
    `text` adds 2; a phrase of two or more words whose words all occur in `text` (plurals folded, in any order, other
    words between) adds 1, at most 2 per record. Verified queries first at equal score: they answer a whole question
    type with verified steps; method notes last. The family table find_text appends lists what the cut leaves out."""
    want = set(_words(text))
    lowered = ' '.join(str(text).lower().split())
    words = _content(text)
    rows = []
    for kind, records in (('query', queries()), ('measure', measures()), ('method', methods())):
        for name, record in records.items():
            have = _words(_text(record if kind != 'method' else {k: v for k, v in record.items() if k != 'says'}))
            phrases = [' '.join(p.lower().split()) for p in (record.get('user_says') or []) + (record.get('answers') or [])]
            exact = sum(2 for p in phrases if p and p in lowered)
            loose = sum(1 for p in phrases if p and p not in lowered and len(_content(p)) >= 2 and _content(p) <= words)
            score = len(want & set(have)) + exact + min(2, loose)
            if score:
                rows.append((score + {'query': 0.5, 'measure': 0, 'method': -0.25}[kind], kind, name, record))
    rows.sort(key=lambda r: -r[0])
    return [{'kind': k, 'name': n, 'title': r.get('title', ''), 'score': round(s, 1),
             'says': ' '.join(str(r.get('says', '')).split())[:300], 'definition': r['_path'],
             'decisions': decision_line(r) if k != 'method' else '',
             **({'question': _one(r['question']), 'not_for': _one(r.get('not_for')),
                 'family': r.get('family') if r.get('family') in families() else None,
                 'aspect': r.get('aspect')} if r.get('question') else {})}
            for s, k, n, r in rows[:limit]]


def find_text(text, limit=8):
    """What `hic find` prints: the ranked rows (a placed asset by its `question` and `not_for` lines, uncut; any other by
    the first 300 characters of `says`), then the sub-question table of the family most shown rows belong to (their own `family`; `also_in` lists an
    asset in a second family's table without appending that table), and of any other family by names only, so an asset that answers another part of the same
    analysis is listed even when no word of `text` matches it."""
    rows = find(text, limit)
    lines, fams = [], []
    for row in rows:
        lines.append(f'[{row["kind"]}] {row["name"]} (score {row["score"]}): {row["title"]}')
        if row.get('question'):
            lines.append(f'    answers: {row["question"]}')
            if row.get('not_for'):
                lines.append(f'    not for: {row["not_for"]}')
            if row.get('family') and row['family'] not in fams:
                fams.append(row['family'])
        else:
            lines.append(f'    {row["says"]}')
        if row.get('decisions'):
            lines.append(f'    {row["decisions"]}')
        lines.append('')
    if not rows:
        lines.append('(no match: try the words of the analysis, e.g. "boundary change between conditions"; '
                     'hic catalog lists the families)')
    shown = {r['name'] for r in rows}
    hits = [r.get('family') for r in rows]
    fams.sort(key=lambda f: -hits.count(f))      # stable: at equal count, the family of the better-ranked row first
    for i, f in enumerate(fams):      # the family with the most rows shown in full, any other by names
        lines += [family_block(f, shown, names_only=i > 0), '']
    return '\n'.join(lines).rstrip() + '\n'



def recipe_path(record):
    return config.assets() / 'recipes' / record['recipe']


def query_code(record):
    return config.assets() / 'queries' / record['code']
