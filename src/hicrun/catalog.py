"""The asset catalog: measures (the semantic layer), verified queries and method notes (a decision that applies across
measures, written once: methods/), read from flat YAML, and the analysis keywords that group them (keywords.yaml).
An agent finds an asset in three steps: `hic list` (every asset by keyword, one line each), `hic describe`
(what tells a few candidates apart) and `hic describe --detail` (the rest of its definition). Nothing is compiled or ranked."""
import re
from functools import lru_cache
from pathlib import Path

import yaml

from hicrun import config
from hicrun.asset_rules import rule as asset_rule
from hicrun.definitions import AssetError, MeasureError, check_record

WORD = re.compile(r'\w+')
YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)      # libyaml's loader: the same language, about ten times faster


def _load(kind):
    root = config.assets() / kind
    if kind == 'measures' and not root.is_dir():
        raise FileNotFoundError(f'no asset set at {config.assets()}: it has no measures/ folder (HICRUN_ASSETS or the '
                                "config's assets: names the folder that holds measures/, queries/, recipes/ and images.yaml)")
    legacy = kind == 'measures' and not (root.parent / 'rules').is_dir()
    upgrade = asset_rule('legacy').upgrade if legacy else None
    out = {}
    for path in sorted(root.glob('*.yaml')):
        record = yaml.load(path.read_text(), Loader=YAML_LOADER)
        record['_path'] = str(path)
        if kind == 'measures':
            if upgrade:
                upgrade(record)
            check_record(record)      # readings, problems, decision, auto: a malformed field is refused by name
        out[record['name']] = record
    return out


@lru_cache(maxsize=None)
def measures():
    records = _load('measures')
    for record in records.values():
        spec = record.get('beside_input') or {}
        for source, rule in spec.get('sources', {}).items():
            path = f'{record["_path"]}: beside_input.sources.{source}'
            if source not in records:
                raise AssetError(f'{path}: unknown source measure')
            if rule['measure'] not in records:
                raise AssetError(f'{path}.measure: unknown companion measure {rule["measure"]}')
            params = records[source].get('parameters') or {}
            when = rule.get('when', {})
            for clause in when if isinstance(when, list) else [when]:
                for key in clause:
                    if key not in params:
                        raise AssetError(f'{path}.when: unknown parameter {key} of {source}')
            for key in spec['inherit']:
                if key not in params:
                    raise AssetError(f'{record["_path"]}: beside_input.inherit: unknown parameter {key} of {source}')
    return records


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


def resolve_keyword(given, known):
    """The keyword `given` names: itself, else the one keyword it is a prefix of or that it extends (singular or
    plural, `compartment` for `compartments`), case aside. Several or none: KeyError naming the keywords."""
    if given in known:
        return given
    low = given.lower()
    hits = [k for k in known if k.lower().startswith(low) or low.startswith(k.lower())]
    if len(hits) == 1:
        return hits[0]
    raise KeyError(f'no keyword {given!r}' + (f' (it could be {", ".join(hits)})' if hits else '')
                   + f'; keywords: {", ".join(known)}')


def _stem(word):
    """`boundaries` and `boundary`, `TADs` and `tad`, `loops` and `loop` compare equal."""
    w = word.lower()
    return w[:-3] + 'y' if w.endswith('ies') else w[:-1] if w.endswith('s') and not w.endswith('ss') else w


def _has(given, text):
    """Whether every word of `given` is part of a word of `text`, case aside: a prefix or any part of it (`boundar`,
    `insul`, `compartment` in `subcompartments`), a plural or singular (`boundary` in `boundaries`)."""
    words = re.findall(r'[a-z0-9]+', str(text or '').lower())
    words += [_stem(w) for w in words]
    return all(any(part in w or _stem(part) in w for w in words)
               for part in re.findall(r'[a-z0-9]+', str(given).lower()))


def list_groups(keyword=None):
    """(keyword, heading, entries) in catalog order, with (name, kind, title) for each entry. A word that is not a
    keyword (`TAD`, `boundar`, `insulation`) picks the keyword whose title or id has it (_has: as a part of a word,
    case aside), else the entries whose name or title has it."""
    kws = keywords()
    words = None
    if keyword is not None:
        try:
            keyword = resolve_keyword(keyword, [*kws, METHODS])
        except KeyError:
            hits = [k for k, title in kws.items() if _has(keyword, title) or _has(keyword, k.replace('_', ' '))]
            if len(hits) == 1:
                keyword = hits[0]
            else:
                words, keyword = keyword, None
    groups = {k: [] for k in kws}
    for kind, records in (('query', queries()), ('measure', measures())):
        for name, record in sorted(records.items()):
            for key in record.get('keywords') or ['(none)']:
                groups.setdefault(key, []).append((name, kind, _one(record.get('title'))))
    if keyword in (None, METHODS) and methods():
        groups[METHODS] = [(name, 'method note', _one(record.get('title')))
                           for name, record in sorted(methods().items())]
    titles = {**kws, METHODS: 'Method notes (a decision that applies across measures)'}
    if words is not None:
        groups = {k: [e for e in entries if _has(words, e[0].replace('_', ' ')) or _has(words, e[2])]
                  for k, entries in groups.items()}
        if not any(groups.values()):
            raise KeyError(f'no keyword, asset name or title has {words!r}; keywords: {", ".join([*kws, METHODS])}')
    return [(key, titles.get(key, key), entries) for key, entries in groups.items()
            if entries and keyword in (None, key)]


def list_text(keyword=None):
    """The CLI view of the catalog. Each asset can appear under more than one keyword."""
    lines = []
    for key, title, entries in list_groups(keyword):
        lines.append(f'## {title}  [{key}]')
        for name, kind, description in entries:
            label = name if kind == 'measure' else f'{name} ({kind})'
            lines.append(f'{label}: {description}')
        lines.append('')
    return '\n'.join(lines).rstrip() + '\n'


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
def shared_parameters(*, display=False):
    """The set's shared parameter definitions (`parameters.yaml`): guidance and display metadata, written once for
    a name that means the same in every measure; describe uses them where a measure has no text of its own."""
    path = config.assets() / 'parameters.yaml'
    if not display:
        return (yaml.safe_load(path.read_text()) or {}) if path.is_file() else {}
    # Older sets had no display metadata. Keep their guidance separate from bundled formatting defaults.
    local = shared_parameters()
    fallback = config.rule_root().parent / 'parameters.yaml'
    if fallback == path or not fallback.is_file():
        return local
    defaults = yaml.safe_load(fallback.read_text()) or {}
    return {key: {**defaults.get(key, {}), **local.get(key, {})} for key in defaults.keys() | local.keys()}


@lru_cache(maxsize=None)
def shared_columns():
    """The set's shared column meanings (`columns.yaml`): {key: text}, a key naming one column or several joined by
    '/', `<x>` standing for any column name; describe prints them for the columns a table does not describe itself."""
    path = config.assets() / 'columns.yaml'
    return (yaml.safe_load(path.read_text()) or {}) if path.is_file() else {}


def _column_names(key):
    """The column names a `columns:` key gives: one, or several joined by '/', where a part with no underscore after a
    first part with one replaces its last piece (gc_rho_E1/E2/E3 = gc_rho_E1, gc_rho_E2, gc_rho_E3)."""
    parts = [p.strip() for p in str(key).split('/')]
    stem = parts[0].rsplit('_', 1)[0] + '_' if '_' in parts[0] else ''
    return [parts[0]] + [p if '_' in p or not stem else stem + p for p in parts[1:]]


def column_meaning(column, own=None, record=None):
    """The meaning of `column`: its table's own text (`own`: the table's `columns:`, keys read by _column_names), else
    the text the name has in another table of the measure (`record`), else the shared one (shared_columns), else None.
    A name is matched exactly first, then as a pattern (`<...>` or `*` for any text; `<x>` in the text is filled in)."""
    import re
    others = [spec.get('columns') or {} for spec in ((record or {}).get('outputs') or {}).values() if isinstance(spec, dict)]
    tables = [t for t in (own or {}, *others, shared_columns()) if t]
    for table in tables:
        for key, text in table.items():
            if text is not None and column in _column_names(key):
                return str(text)
    for table in tables:
        for key, text in table.items():
            for one in _column_names(key):
                if text is None or not ('<' in one or '*' in one):
                    continue
                found = re.fullmatch(re.sub(r'<[^>]+>|\\\*', '(.+)', re.escape(one)), column)
                if found:
                    return str(text).replace('<x>', found.group(1)) if '<x>' in one else str(text)
    return None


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


def check_params(name, spec, given, retired=None):
    """Refuse a parameter the measure or query does not have, and a value outside a parameter's choices. A name the
    definition lists under `retired:` is refused with its one line (what replaced it)."""
    unknown = sorted(set(given) - set(spec))
    gone = [k for k in unknown if k in (retired or {})]
    if gone:
        raise MeasureError(f'{name}: ' + '; '.join(f'{k} is retired: {retired[k]}' for k in gone))
    if unknown:
        kept = [f'{k}={v!r}' for k, v in given.items() if k in spec]
        raise MeasureError(f'{name}: unknown parameter(s) {unknown}; parameters are: '
                           + '; '.join(f'{k} (default {v.get("default")!r})' for k, v in spec.items())
                           + f'. Without {", ".join(unknown)} the parameters of this call are valid'
                           + (f' ({", ".join(kept)})' if kept else '')
                           + f'; what each one sets is on hic describe {name} --detail.')
    for key, value in given.items():
        _check_choice(name, key, spec[key], value)


def typed(entry, value):
    """A parameter's value typed as defined (int, float, bool); 'finest', 'coarsest' and 'nearest' stay words."""
    if entry.get('type') == 'int' and value is not None and value not in ('finest', 'coarsest', 'nearest'):
        value = int(value)
    if entry.get('type') == 'float' and value is not None:
        value = float(value)
    if entry.get('type') == 'bool' and isinstance(value, str):
        value = value.strip().lower() in ('1', 'true', 'yes', 'on')
    return value


def resolve_params(record, given):
    """(params, changed) of a call: every parameter of the record, the caller's value, else the laboratory default
    (settings.lab_defaults: a `convention` parameter's default set for this laboratory), else the definition's
    default, typed as defined (int, float, bool); changed: those the caller set to a value other than the default, and
    those a laboratory default set ({default, value, lab_default: {reason, by, at}}). A parameter the record does not
    have, or a value outside its choices, is refused (MeasureError)."""
    from hicrun import settings
    spec = record.get('parameters') or {}
    check_params(record['name'], spec, given, record.get('retired'))
    lab = settings.lab_defaults(record)
    resolved, changed = {}, {}
    for key, entry in spec.items():
        base = entry.get('default')
        value = typed(entry, given[key] if key in given else lab[key]['value'] if key in lab else base)
        resolved[key] = value
        if key in given:
            if given[key] != base:
                changed[key] = {'default': base, 'value': value}
        elif key in lab and value != base:
            changed[key] = {'default': base, 'value': value,
                            'lab_default': {k: lab[key][k] for k in ('reason', 'by', 'at')}}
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
