"""Load a registered query, run its steps and merge their findings under the query's design."""
import hashlib
import importlib.util
import json

from hicrun import catalog, choices, config, ledger, page, problems, run, runlog
from hicrun.artifacts import atomic_text
from hicrun.call_result import CompareResult, MeasureResult, QueryResult
from hicrun.data import dataset as load_dataset
from hicrun.definitions import MeasureError
from hicrun.run import PlanOnly


def evaluate(name, ds, **params):
    kind, record = catalog.get(name)
    if kind != 'query':
        raise MeasureError(f'{name} is a measure: use measure({name!r}, ...)' if kind == 'measure' else
                           f'{name} is a method note: hic describe {name}')
    if isinstance(ds, str):
        ds = load_dataset(ds)
    spec = record.get('parameters') or {}
    catalog.check_params(name, spec, params, record.get('retired'))
    from hicrun import settings
    lab = settings.lab_defaults(record)     # a laboratory default of a query parameter the call does not give
    resolved = {k: params[k] if k in params else lab[k]['value'] if k in lab else v.get('default')
                for k, v in spec.items()}
    changed = {k: {'default': spec[k].get('default'), 'value': v} for k, v in params.items()
               if v != spec[k].get('default')}
    changed.update({k: {'default': spec[k].get('default'), 'value': lab[k]['value'],
                        'lab_default': {x: lab[k][x] for x in ('reason', 'by', 'at')}}
                    for k in lab if k not in params})
    path = catalog.query_code(record)
    module_spec = importlib.util.spec_from_file_location(f'hicrun_query_{name}', path)
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    import hicrun
    identity = [ds.name, getattr(ds, 'path', None), resolved]
    key = hashlib.sha256(json.dumps(identity, sort_keys=True, default=str).encode()).hexdigest()[:8]
    folder = config.work() / 'queries' / f'{run.path_name(name)}-{key}'
    folder.mkdir(parents=True, exist_ok=True)
    import fcntl
    query_id, outer = ledger.new_id(), ledger.caller()
    runlog.starting('query', name, lambda: 'each step that runs jobs prints a line here when it starts; the run log '
                                           'line comes when the query ends')
    with open(folder / '.lock', 'w') as lock:      # a second identical call waits, then reuses the jobs
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            with ledger.inside_query(name, query_id):
                out = module.run(hicrun, ds, resolved, folder)
        except PlanOnly as stop:
            stop.resolved = resolved                # the query's parameters, defaults included, for the plan record
            raise
        except Exception as exc:
            ledger.append(id=query_id, caller=outer, kind='query', query=name, folder=str(folder), params=resolved,
                          changed=changed, dataset=ds.name, assembly=ds.assembly, error=True, error_text=f'{type(exc).__name__}: {exc}'[-4000:])
            raise
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
    if isinstance(out, QueryResult):
        _query_findings(out, spec, params, resolved, changed)
        atomic_text(out.result_path, out.text)
    ledger.append(id=query_id, caller=outer, kind='query', query=name, folder=str(folder), params=resolved,
                  changed=changed, dataset=ds.name, assembly=ds.assembly, **({'problems': [{k: p[k] for k in ('kind', 'object', 'n', 'of')} for p in out.problems]}
                                     if isinstance(out, QueryResult) else {}))
    return out


def _query_findings(out, spec, given, resolved, changed=None):
    """The query's changed parameters, laboratory defaults and decisions, then its page (_page_findings)."""
    from hicrun.settings import lab_text
    steps = [(k, v) for k, v in (out.results or {}).items() if isinstance(v, (MeasureResult, CompareResult))]
    out.choices = [{'param': k, 'value': v, 'how': 'changed', 'default': spec[k].get('default'),
                    'text': f'{k} = {v!r} ({choices.given_text(spec[k].get("default"))})', **choices.decision_of(spec[k])}
                   for k, v in given.items() if v != spec[k].get('default')]
    out.choices += [{'param': k, 'value': c['value'], 'how': 'lab', 'default': c['default'], 'text': lab_text(k, c),
                     'decision': f'a laboratory default (hic settings history {out.name}.{k})'}
                    for k, c in (changed or {}).items() if c.get('lab_default')]
    given = {**given, **{k: c['value'] for k, c in (changed or {}).items() if c.get('lab_default')}}
    # a parameter marked decision: at its default is a key decision of this call too, as on a measure
    out.choices += [{'param': k, 'value': resolved.get(k), 'how': 'default', 'default': e.get('default'),
                     'text': f'{k} = {resolved.get(k)!r} (default; a decision: hic describe {out.name} --detail)',
                     **choices.decision_of(e)}
                    for k, e in spec.items() if isinstance(e, dict) and e.get('decision')
                    and (k not in given or given[k] == e.get('default'))]
    # a depth parameter whose definition checks from a depth ratio (`check: {ratio, rerun, source}`), left at a value that
    # reads full depth, while the maps the query compares differ by at least that ratio (out.depth): the data decide
    for k, e in spec.items():
        check = e.get('check') if isinstance(e, dict) else None
        if not check or resolved.get(k) == check.get('rerun'):
            continue
        choice = choices.depth_check_choice(check, (out.depth or {}).get('ratio'), k, resolved.get(k), e.get('default'),
                                       check.get('rerun'), (out.depth or {}).get('what', ''), of=out.name)
        if choice:
            out.choices = [c for c in out.choices if c['param'] != k] + [choice]
    _page_findings(out, steps)


def _replaced(problem, replaces):
    """Whether a step's problem is one the query's own design replaces (QueryResult.replaces): same kind and object,
    and every item it names among the declared items (no declared items: any). A query that runs a step on a part of
    its design (TADCompare on one map pair) declares the step's 'one unit a condition' for the conditions its own test
    reads over two units or more; the same gate of a step over a condition the query does not test that way stays."""
    for r in replaces or []:
        if (problem.get('kind'), problem.get('object')) == (r.get('kind'), r.get('object')) and \
                (not r.get('items') or set(problem.get('items') or []) <= set(r['items'])):
            return True
    return False


def _page_findings(out, steps):
    """The decision page of a query: its own gates and every hard problem of its steps (naming the step) as gates, its
    readings, and the forks it declares that are on the page (page.shown). Then RESULT.md (hicrun.page.page),
    REPORT.md (page.report) and steps.tsv."""
    gates = [{**p, 'from': [], 'items': list(p.get('items') or []), 'via': []} for p in out.gates or []]
    rows = []
    for key, step in steps:
        name = step.name if isinstance(step, MeasureResult) else 'compare'
        src = f'step {key} ({name})'
        gates += [{**p, 'from': [src], 'items': list(p.get('items') or []), 'via': []}
                  for p in step.problems if not _replaced(p, out.replaces)]
        rows.append({'step': key, 'measure': name, 'status': step.status, 'problems': len(step.problems),
                     'result': str(step.result_path)})
    out.gates = problems.merge(gates)
    out.readings, out.forks = page.finalize(out.readings or [], out.forks or [])
    atomic_text(out.folder / 'steps.tsv', page.steps_tsv(rows))
    failed = any(p['kind'] == 'failed jobs' for p in out.gates)
    line2 = (f'{out.subject.rstrip(".")}. ' if out.subject else '') + f'{len(steps)} step' + ('s' if len(steps) != 1 else '') + ('' if failed else ' ok') \
        + f'. Folder: {out.folder}'
    title = f'query {out.name}' + (f': {out.subject.rstrip(".")}' if out.subject else '')
    atomic_text(out.folder / 'REPORT.md', page.report(title, line2, out.gates, out.choices, out.design,
                                                       out.readings, out.forks, rows, out.detail, out.columns))
    more = [('REPORT.md', 'every line in full, the steps, every table')]
    if (out.folder / 'values.tsv').exists():
        more.append(('values.tsv', 'one row per sample'))
    more += [tuple(m) for m in out.more or []]
    more.append(('steps.tsv', f'{len(steps)} step' + ('s' if len(steps) != 1 else '') + ', each with its result file'))
    out.text = page.page('query', out.name, line2, out.gates, out.choices, out.design, out.readings, out.forks,
                         more, out.columns)
