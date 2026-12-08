"""The asset catalog: measures (the semantic layer), verified queries and method notes (a decision that applies across
measures, written once: methods/), read from flat YAML, and the analysis keywords that group them (keywords.yaml).
An agent finds an asset in three steps: `hic list` (every asset by keyword, one line each), `hic describe`
(what tells a few candidates apart) and `hic describe --detail` (the rest of its definition). Nothing is compiled or ranked."""
import re
from functools import lru_cache
from pathlib import Path

import yaml

from hicrun import config
from hicrun.result import MeasureError, check_record

WORD = re.compile(r'\w+')


def _load(kind):
    root = config.assets() / kind
    if kind == 'measures' and not root.is_dir():
        raise FileNotFoundError(f'no asset set at {config.assets()}: it has no measures/ folder (HICRUN_ASSETS or the '
                                "config's assets: names the folder that holds measures/, queries/, recipes/ and images.yaml)")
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
def keywords():
    """The set's analysis keywords (`keywords.yaml`): {id: title}, in the file's order. A query or measure names one or
    two of them (`keywords: [main, second]`); `hic list` groups the assets by them."""
    path = config.assets() / 'keywords.yaml'
    return (yaml.safe_load(path.read_text()) or {}) if path.is_file() else {}


def _one(text):
    return ' '.join(str(text or '').split())


METHODS = 'methods'          # the id of the last group of hic list: the method notes


def list_text(keyword=None):
    """`hic list [keyword]`: every query and measure, one line each (`name: title`, a query marked `(query)`), grouped
    by analysis keyword in the keyword table's order; within a group the queries first, then the measures, each by
    name; an asset with two keywords is listed in both groups. The method notes come last, one line each. With a
    keyword (or `methods`), that group only."""
    kws = keywords()
    if keyword is not None and keyword not in kws and keyword != METHODS:
        raise KeyError(f'no keyword {keyword!r}; keywords: {", ".join([*kws, METHODS])}')
    groups = {k: [] for k in kws}
    for kind, records in (('query', queries()), ('measure', measures())):
        for name, record in sorted(records.items()):
            for k in record.get('keywords') or ['(none)']:
                groups.setdefault(k, []).append(f'{name}' + (' (query)' if kind == 'query' else '')
                                                + f': {_one(record.get("title"))}')
    out = []
    for k, lines in groups.items():
        if keyword in (None, k) and lines:
            out += [f'## {kws.get(k, k)}  [{k}]', *lines, '']
    if keyword in (None, METHODS) and methods():
        out += [f'## Method notes (a decision that applies across measures)  [{METHODS}]',
                *[f'{n} (method note): {_one(r.get("title"))}' for n, r in sorted(methods().items())], '']
    return '\n'.join(out).rstrip() + '\n'


def query_steps(record):
    """The measures a query runs, by name, in the order its `steps:` list first names them (and `compare`)."""
    known = set(measures()) | {'compare'}
    out = []
    for word in WORD.findall(' '.join(str(s) for s in record.get('steps') or [])):
        if word in known and word not in out:
            out.append(word)
    return out


def brief_text(names):
    """`hic describe a b ...`: what tells the candidates apart, per asset: `name [kind]: title`, what it answers
    (`question`) and what it does not (`not_for`); a query adds the measures it runs; a method note gives the reading to
    report. Forks, parameters and readings are on its page (hic describe <name> --detail)."""
    out = []
    for name in names:
        kind, r = get(name)
        out.append(f'{name} [{"method note" if kind == "method" else kind}]: {_one(r.get("title"))}')
        if kind == 'method':
            out.append(f'  Report: {_one(r.get("report"))}')
        else:
            out.append(f'  Answers: {_one(r.get("question") or r.get("says"))}')
            if r.get('not_for'):
                out.append(f'  Not for: {_one(r["not_for"])}')
            if kind == 'query':
                out.append(f'  Steps: {", ".join(query_steps(r))}')
        out.append('')
    return '\n'.join(out).rstrip() + '\n'


def applied_by(name):
    """The queries and measures that declare method note `name`."""
    return [n for records in (queries(), measures()) for n, r in records.items() if name in (r.get('methods') or [])]


@lru_cache(maxsize=None)
def shared_parameters():
    """The set's shared parameter definitions (`parameters.yaml`): {name: {says, source, alternatives}}, written once for
    a name that means the same in every measure; describe uses them where a measure has no text of its own."""
    path = config.assets() / 'parameters.yaml'
    return (yaml.safe_load(path.read_text()) or {}) if path.is_file() else {}


def param_entry(key, entry):
    """One parameter as describe prints it: the measure's own definition, with the shared definition of the name
    (catalog.shared_parameters) filling what the measure leaves empty: its meaning (`says`), its source, and the text of
    each value it accepts (`choices` other than the default, and `alternatives` keys written with no text). A locked
    parameter is printed as defined. A number among the choices with no text is left to the choices list. Returns the
    entry with `alternatives` as a list of (value, text or None)."""
    entry = dict(entry) if isinstance(entry, dict) else {'default': entry}
    own = entry.get('alternatives') or {}
    shared = {} if entry.get('level') == 'locked' else (shared_parameters().get(key) or {})
    told = {str(k): v for k, v in (shared.get('alternatives') or {}).items()}
    for field in ('says', 'source'):
        entry[field] = entry.get(field) or shared.get(field)
    values = list(own) + [c for c in entry.get('choices') or [] if str(c) not in {str(v) for v in own}
                          and str(c) != str(entry.get('default'))]
    texts = [(v, own.get(v) or told.get(str(v))) for v in values]
    entry['alternatives'] = [(v, t) for v, t in texts if t or v in own or isinstance(v, bool) or not isinstance(v, (int, float))]
    return entry


def _check_choice(name, key, entry, value):
    """Refuse a value outside the parameter's choices (a list passes: it names chromosomes or several values), with
    the default and each value's when-to-use text as describe prints them."""
    choices = entry.get('choices') if isinstance(entry, dict) else None
    if not choices or value in choices or isinstance(value, list):
        return
    told = param_entry(key, entry)
    raise MeasureError(f'{name}: {key}={value!r} is not one of {choices}. '
                       + '; '.join([f'{entry.get("default")!r} (default): {told.get("source") or ""}'.rstrip(': ')]
                                   + [f'{v!r}: {t}' for v, t in told['alternatives'] if t]))


def check_params(name, spec, given):
    """Refuse a parameter the measure or query does not have, and a value outside a parameter's choices."""
    unknown = sorted(set(given) - set(spec))
    if unknown:
        kept = [f'{k}={v!r}' for k, v in given.items() if k in spec]
        raise MeasureError(f'{name}: unknown parameter(s) {unknown}; parameters are: '
                           + '; '.join(f'{k} (default {v.get("default")!r})' for k, v in spec.items())
                           + f'. Without {", ".join(unknown)} the parameters of this call are valid'
                           + (f' ({", ".join(kept)})' if kept else '')
                           + f'; what each one sets is on hic describe {name} --detail.')
    for key, value in given.items():
        _check_choice(name, key, spec[key], value)


def resolve_params(record, given):
    """(params, changed) of a call: every parameter of the record, the caller's value or else the default, typed as
    defined (int, float, bool); changed: those the caller set to a value other than the default. A parameter the
    record does not have, or a value outside its choices, is refused (MeasureError)."""
    spec = record.get('parameters') or {}
    check_params(record['name'], spec, given)
    resolved, changed = {}, {}
    for key, entry in spec.items():
        value = given.get(key, entry.get('default'))
        if entry.get('type') == 'int' and value is not None and value not in ('finest', 'coarsest', 'nearest'):
            value = int(value)
        if entry.get('type') == 'float' and value is not None:
            value = float(value)
        if entry.get('type') == 'bool' and isinstance(value, str):
            value = value.strip().lower() in ('1', 'true', 'yes', 'on')
        resolved[key] = value
        if key in given and given[key] != entry.get('default'):
            changed[key] = {'default': entry.get('default'), 'value': value}
    return resolved, changed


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
    import difflib
    near = difflib.get_close_matches(name, [*queries(), *measures(), *methods()], n=3)
    raise KeyError(f'no query, measure or method note {name!r}' + (f' (close: {", ".join(near)})' if near else '')
                   + '; hic list names them all')


def recipe_path(record):
    return config.assets() / 'recipes' / record['recipe']


def query_code(record):
    return config.assets() / 'queries' / record['code']
