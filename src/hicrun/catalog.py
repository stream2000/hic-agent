"""The asset catalog: measures (the semantic layer) and verified queries, read from flat YAML. Nothing is compiled."""
import re
from functools import lru_cache
from pathlib import Path

import yaml

from hicrun import config

WORD = re.compile(r'[a-z0-9]+')
LOCUS = re.compile(r'\bchr[0-9a-z_]+\s*:\s*[0-9]', re.I)    # a named region, chr5:157-160 Mb
STOP = {'the', 'a', 'an', 'and', 'or', 'of', 'in', 'on', 'to', 'is', 'are', 'how', 'do', 'does', 'what', 'which',
        'between', 'with', 'by', 'for', 'from', 'use', 'maps', 'map', 'data', 'hi', 'c', 'hic', 'their', 'there',
        'that', 'this', 'be', 'it', 'as', 'at', 'differ', 'difference', 'change', 'changes'}


def _load(kind):
    root = config.assets() / kind
    out = {}
    for path in sorted(root.glob('*.yaml')):
        record = yaml.safe_load(path.read_text())
        record['_path'] = str(path)
        out[record['name']] = record
    return out


@lru_cache(maxsize=None)
def measures():
    return _load('measures')


@lru_cache(maxsize=None)
def queries():
    return _load('queries')


@lru_cache(maxsize=None)
def images():
    return yaml.safe_load((config.assets() / 'images.yaml').read_text())


def get(name):
    if name in queries():
        return 'query', queries()[name]
    if name in measures():
        return 'measure', measures()[name]
    known = sorted(list(queries()) + list(measures()))
    raise KeyError(f'no query or measure {name!r}; known: {", ".join(known)} (hic find "<words>" searches them)')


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
    """Queries and measures ranked by word overlap with `text` (title, says, user phrases). A user phrase found in
    `text` adds 2; a phrase of two or more words whose words all occur in `text` (plurals folded, in any order, other
    words between) adds 1, at most 2 per record. A text naming a region (chr5:157-160 Mb) adds 2 to every measure that
    takes a region. Verified queries first at equal score: they answer a whole
    question type with verified steps."""
    want = set(_words(text))
    lowered = ' '.join(str(text).lower().split())
    words = _content(text)
    locus = bool(LOCUS.search(str(text)))
    rows = []
    for kind, records in (('query', queries()), ('measure', measures())):
        for name, record in records.items():
            have = _words(_text(record))
            phrases = [' '.join(p.lower().split()) for p in (record.get('user_says') or []) + (record.get('answers') or [])]
            exact = sum(2 for p in phrases if p and p in lowered)
            loose = sum(1 for p in phrases if p and p not in lowered and len(_content(p)) >= 2 and _content(p) <= words)
            score = len(want & set(have)) + exact + min(2, loose)
            if locus and 'region' in (record.get('parameters') or {}):
                score += 2      # the text names a region: measures that take one (region=) draw or count it
            if score:
                rows.append((score + (0.5 if kind == 'query' else 0), kind, name, record))
    rows.sort(key=lambda r: -r[0])
    return [{'kind': k, 'name': n, 'title': r.get('title', ''), 'score': round(s, 1),
             'says': ' '.join(str(r.get('says', '')).split())[:300], 'definition': r['_path']}
            for s, k, n, r in rows[:limit]]


def recipe_path(record):
    return config.assets() / 'recipes' / record['recipe']


def query_code(record):
    return config.assets() / 'queries' / record['code']
