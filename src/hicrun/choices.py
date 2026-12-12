"""Describe the parameter decisions a call made, including rules resolved from job facts."""
import re

from hicrun.definitions import num
from hicrun.result_values import g, is_number


def _facts_choices(jobs, param):
    """{chosen: {value: count}, of, table, jobs, notes} from the jobs' facts `choices[param]`, or from a plain
    facts[param] string (the value each job used), or None."""
    out = {'chosen': {}, 'of': '', 'total': 0, 'table': '', 'jobs': 0, 'notes': []}
    found = False
    for job in jobs:
        facts = getattr(job, 'facts', None) or {}
        spec = (facts.get('choices') or {}).get(param)
        if spec is None and isinstance(facts.get(param), str):
            spec = {'chosen': facts[param]}
        if spec is None:
            continue
        found = True
        out['jobs'] += 1
        chosen = spec.get('chosen')
        if isinstance(chosen, dict):
            for v, c in chosen.items():
                out['chosen'][str(v)] = out['chosen'].get(str(v), 0) + (num(c) or 0)
            out['total'] += num(spec.get('of')) or sum(num(c) or 0 for c in chosen.values())
        elif chosen is not None:
            out['chosen'][str(chosen)] = out['chosen'].get(str(chosen), 0) + 1
            out['total'] += 1
            out['of'] = out['of'] or 'samples'
        out['of'] = out['of'] or spec.get('unit') or (spec['of'] if isinstance(spec.get('of'), str) else '')
        for k in ('unranked_means', 'means'):
            if spec.get(k):
                out['notes'].append(f'{job.label}: {spec[k]}')
        out['table'] = out['table'] or spec.get('table') or ''
    return out if found else None


def _chosen_text(info):
    total = info['total'] or sum(info['chosen'].values())
    ranked = sorted(info['chosen'].items(), key=lambda kv: -kv[1])
    unit = info['of'] or ('samples' if info['jobs'] else '')
    if len(ranked) == 1:
        return f'{ranked[0][0]} in every one of {g(total)} {unit}'.strip()
    first, rest = ranked[0], ranked[1:]
    return (f'{first[0]} in {g(first[1])} of {g(total)} {unit}, ' + ', '.join(f'{v} in {g(c)}' for v, c in rest)).strip()


def rule_choices(record, params, given, jobs):
    """The choices of the parameters left at 'auto' with a rule (`auto:`): what the recipe chose, from the jobs'
    facts."""
    choices = []
    for name, entry in (record.get('parameters') or {}).items():
        if not isinstance(entry, dict) or name in given or params.get(name) != 'auto':
            continue
        auto = entry.get('auto') or {}
        info = _facts_choices(jobs, name)
        if info is None:
            continue
        rule = f' (rule: {auto["rule"]})' if auto.get('rule') else ''
        table = f'. Every one: {info["table"]}' if info['table'] else ''
        if info['notes']:
            table += '. ' + '; '.join(info['notes'][:3]) + (f'; +{len(info["notes"]) - 3} more' if len(info['notes']) > 3 else '')
        choices.append({'param': name, 'value': 'auto', 'how': 'rule', 'default': 'auto',
                        'text': f'{name} = auto: {_chosen_text(info)}{rule}{table}', **decision_of(entry)})
    return choices


NUMBER = re.compile(r'(?<![A-Za-z_\d.])[-+]?\d+(?:\.\d+)?(?:e[-+]?\d+)?(?![A-Za-z_\d])')


def same_text_merged(texts):
    """Texts that differ only in their numbers (one finding per sample, each with its own values) as one text, each
    number given as its range over them; texts of another form stay apart, in order. The numbers per sample stay in
    the tables and on the card."""
    groups = {}
    for text in texts:
        groups.setdefault(NUMBER.sub('#', text), []).append(text)
    out = []
    for form, members in groups.items():
        if len(set(members)) == 1:
            out.append(members[0])
            continue
        columns = list(zip(*[NUMBER.findall(t) for t in members]))
        pieces = form.split('#')
        text = pieces[0]
        for values, piece in zip(columns, pieces[1:]):
            nums = sorted(values, key=float)
            text += (nums[0] if nums[0] == nums[-1] else f'{nums[0]} to {nums[-1]}') + piece
        out.append(text)
    return out


def given_text(default):
    """How a value the caller set is shown beside it: a change of a default, or a value for a parameter that has none
    (default None: the question sets it, such as a layer or a flank)."""
    return 'your value; default None' if default is None else f'your change; default {default!r}'


def param_choices(record, params, changed, given, resolved, shown=(), why=None, jobs=()):
    """Choices of the caller and of the definition: changed parameters (the caller's, or set by hicrun), defaults
    resolved for this call, parameters left at 'auto' that hicrun resolved, parameters marked `decision:`. A parameter
    a job's recipe could not use (facts `not_read: {param: reason}`, e.g. the column it reads is not in the input)
    says so on its line: `; not read: <reason>`, with how many jobs when only some."""
    out = _param_choices(record, params, changed, given, resolved, shown, why)
    for choice in out:
        reasons = [str(((getattr(j, 'facts', None) or {}).get('not_read') or {}).get(choice['param']) or '') for j in jobs]
        hit = [r for r in reasons if r]
        if not hit:
            continue
        said = '; '.join(dict.fromkeys(hit))
        choice['not_read'] = said
        choice['text'] += f'; not read: {said}' + (f' (in {len(hit)} of {len(reasons)} jobs)' if len(hit) < len(reasons)
                                                   else '')
    return out


def _param_choices(record, params, changed, given, resolved, shown=(), why=None):
    out = []
    spec = record.get('parameters') or {}
    for name, c in changed.items():
        if c.get('lab_default'):         # a laboratory default (hicrun.settings): said beside the parameter, with why
            from hicrun.settings import lab_text
            out.append({'param': name, 'value': c['value'], 'how': 'lab', 'default': c['default'],
                        'text': lab_text(name, c),
                        'decision': f'a laboratory default (hic settings history {record["name"]}.{name})'})
            continue
        how = 'changed' if name in given else 'hicrun'
        reason = (why or {}).get(name)
        text = (f'{name} = {c["value"]!r} ({given_text(c["default"])})' if how == 'changed' else
                f'{name} = {c["value"]!r} (set by hicrun' + (f': {reason}' if reason else '') + f'; default {c["default"]!r})')
        out.append({'param': name, 'value': c['value'], 'how': how, 'default': c['default'], 'text': text,
                    **decision_of(spec.get(name), how == 'changed')})
    for line in resolved or []:
        out.append({'param': str(line).split(' ', 1)[0], 'value': None, 'how': 'resolved', 'default': None,
                    'text': str(line)})
    named = {c['param'] for c in out} | set(shown)
    for name, entry in spec.items():
        if not isinstance(entry, dict) or name in named:
            continue
        if name in given:
            if entry.get('decision'):        # given at its default: still a decision this call took
                out.append({'param': name, 'value': params.get(name), 'how': 'default', 'default': entry.get('default'),
                            'text': f'{name} = {params.get(name)!r} (your value, the default; a decision: hic describe '
                                    f'{record["name"]} --detail)', **decision_of(entry)})
            continue
        if entry.get('default') == 'auto' and params.get(name) not in ('auto', None):
            out.append({'param': name, 'value': params[name], 'how': 'resolved', 'default': 'auto',
                        'text': f'{name} = auto -> {params[name]!r}'})
        elif entry.get('decision'):
            out.append({'param': name, 'value': params.get(name), 'how': 'default', 'default': entry.get('default'),
                        'text': f'{name} = {params.get(name)!r} (default; a decision: hic describe {record["name"]} --detail)',
                        **decision_of(entry)})
    return out


def first_sentence(text):
    """A definition's text up to its first full stop outside parentheses."""
    text, depth = ' '.join(str(text or '').split()), 0
    for i, ch in enumerate(text):
        depth += (ch == '(') - (ch == ')')
        if depth == 0 and ch == '.' and text[i + 1:i + 2] in (' ', ''):
            return text[:i + 1]
    return text


def decision_of(entry, wanted=True):
    """{'decision': <the first sentence of a parameter's `decision:`>} for a choice of a parameter marked as a decision
    (PROBLEMS.md lists these choices), else {}."""
    if not wanted or not isinstance(entry, dict) or not entry.get('decision'):
        return {}
    return {'decision': first_sentence(entry['decision'])}


def is_decision(choice):
    """A choice PROBLEMS.md lists under the decisions the claims rest on: a parameter marked `decision:` (at its default
    or changed by the caller), a library decision with its reason, an `auto` rule's choice, a full-depth reading the
    data put in question (depth_check_choice). Defaults resolved for the call and the runtime's own settings are not."""
    return bool(choice.get('decision')) or choice.get('how') in ('rule', 'data')


def depth_check_choice(check, ratio, param, value, default, on, what='', of=''):
    """The Choices record of a reading made at full depth (`param` at `value`, its full-depth value) when the compared
    maps differ in depth by at least the ratio its definition checks from: `check: {ratio, source}`, under a measure's
    depth_sensitive or on a query's depth parameter, where the library has measured from which depth ratio the reading
    moves with depth. Settled by the data: the line prints the ratio and the call that reads at equal depth. `what`
    says which maps the ratio sets against each other when it is not the call's deepest over its shallowest; `of`
    names the measure or query whose definition page holds the check's source. None below that ratio, or without a
    check."""
    if not check or not is_number(ratio) or float(ratio) <= 1 or float(ratio) < float(check.get('ratio') or 1):
        return None
    fact = (f'maps differ in depth: {g(ratio, 2)}×' + (f' ({what})' if what else '')
            + f'; rerun with {param}={on} to read at equal depth')
    mine = value != default
    return {'param': param, 'value': value, 'how': 'changed' if mine else 'data', 'default': default, 'fact': fact,
            'text': f'{param} = {value!r} (' + (given_text(default) if mine else 'default') + '; the data decide): '
                    f'the compared maps differ {g(ratio, 2)}× in depth' + (f' ({what})' if what else '')
                    + f', at or over the {g(check.get("ratio"))}× from which this reading moves with depth '
                    f'(the evidence: hic describe {of or "<name>"} --detail); {param}={on} reads it at equal depth',
            'decision': f'read at full depth although the compared maps differ {g(ratio, 2)}× in depth, at or over the '
                        f'{g(check.get("ratio"))}× from which this reading moves with depth.'}
