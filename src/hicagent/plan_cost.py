"""Plan-time wall observations. Estimates never change scheduling or reuse."""
import math

from .library.load import operator_of


def check_cost(name, spec):
    if 'cost' not in spec:
        return
    cost = spec['cost']

    def text(value):
        return isinstance(value, str) and bool(value.strip())

    def interval(value):
        return (isinstance(value, list) and len(value) == 2
                and all(type(v) in (int, float) and math.isfinite(v) for v in value)
                and 0 < value[0] <= value[1])

    where = f'{name}.cost'
    if not isinstance(cost, dict) or not text(cost.get('basis')):
        raise ValueError(f'{where}: expected a mapping with a basis explaining why this job is listed')
    if 'explicit_bin' in cost:
        trigger = cost['explicit_bin']
        if (not isinstance(trigger, dict) or not text(trigger.get('parameter'))
                or type(trigger.get('max_bp')) is not int or trigger['max_bp'] <= 0
                or not text(cost.get('parallelism'))):
            raise ValueError(f'{where}: explicit_bin needs a parameter, positive max_bp and parallelism text')
    observations = cost.get('observations', [])
    if not isinstance(observations, list):
        raise ValueError(f'{where}.observations: expected a list')
    for row in observations:
        if not isinstance(row, dict) or not all(text(row.get(k)) for k in ('source', 'host', 'workload')):
            raise ValueError(f'{where}.observations: each measurement needs a source, host and workload')
        cores = row.get('cores')
        if not interval(row.get('wall_s')) or (cores is not None and (type(cores) is not int or cores < 1)):
            raise ValueError(f'{where}.observations: expected a positive wall_s range and positive cores or null')
        match = row.get('input')
        if match is not None and (not isinstance(match, dict) or match.get('slot') not in spec.get('inputs', {})
                                  or type(match.get('bin_size')) is not int or not interval(match.get('bytes'))):
            raise ValueError(f'{where}.observations.input: expected an input slot, bin_size and bytes range')
        if (cores is None or row.get('lower_bound')) and not row.get('reference_only'):
            raise ValueError(f'{where}.observations: unknown cores and lower bounds are reference_only')


def _observation_ranges(row, step, compiled, store, cores, jobs):
    """Return per-job ranges for the direct inputs to which a rate can be applied."""
    from .compiler import bind_inputs, input_refs

    if row.get('reference_only') or row['cores'] != cores:
        return {}
    if 'input' not in row:
        return dict.fromkeys(range(jobs), row['wall_s'])
    match = row['input']
    slot = match['slot']
    bindings = compiled['inputs']
    if any(ref not in bindings for value in step['in'].values() for ref in input_refs(value)):
        return {}
    each = step['for_each']
    ranges = {}
    for index, obj in enumerate(bindings[each] if each else [None]):
        ids = bind_inputs(step, bindings, store, obj).get(slot, [])
        if len(ids) != 1:
            continue
        identity = store.get(ids[0])
        bin_size = identity.get('facts', {}).get('binning', {}).get('value', {}).get('bin_size')
        size = (identity.get('content', {}).get('external') or {}).get('size')
        lo, hi = match['bytes']
        if bin_size == match['bin_size'] and isinstance(size, int) and lo <= size <= hi:
            ranges[index] = row['wall_s']
    return ranges


def _estimate(observations, step, compiled, store, cores, jobs):
    per_job = {}
    matched = []
    for row in observations:
        ranges = _observation_ranges(row, step, compiled, store, cores, jobs)
        if ranges:
            matched.append(row)
        for index, (lo, hi) in ranges.items():
            previous_lo, previous_hi = per_job.get(index, (lo, hi))
            per_job[index] = (min(previous_lo, lo), max(previous_hi, hi))
    return per_job, matched


def _input_formats(step, compiled, store):
    from .compiler import input_refs

    ids = [obj for slot in ('matrix', 'hic') for ref in input_refs(step['in'].get(slot, []))
           for obj in compiled['inputs'].get(ref, [])]
    return {identity['facts'].get('matrix_format', {}).get('value')
            or ('juicer_hic' if identity['type'] == 'hic_file' else 'cooler')
            for identity in map(store.get, ids)}


def plan_costs(library, compiled, store, memory):
    from .executor import declared_cores, process_budget

    out = []
    budget = process_budget()
    over_limit = {row['step'] for row in memory['over_limit']} if memory['admission'] == 'on' else set()
    caller_params = {row['name']: row for row in compiled.get('how', {}).get('params', [])
                     if row['from'] == 'caller' and row.get('given_as') != 'bin_size' and not row.get('unused')}
    aliases = compiled.get('query', {}).get('parameter_aliases', {})
    for step in compiled['steps']:
        operator = step.get('operator')
        if not operator:
            continue
        cost = operator_of(library, step).spec.get('cost')
        if not cost or any(step['params'].get(k) != v for k, v in cost.get('when', {}).items()):
            continue
        if cost.get('input_formats') and not set(cost['input_formats']) & _input_formats(step, compiled, store):
            continue
        if trigger := cost.get('explicit_bin'):
            parameter = trigger['parameter']
            slot = aliases.get(parameter, parameter)
            row = caller_params.get(slot, {})
            bin_size = row.get('value') if slot != 'bin_size' or row.get('given_as') else None
            if type(bin_size) is not int or not 0 < bin_size <= trigger['max_bp']:
                continue
        reuse = step['reuse']
        if not reuse['total']:
            continue
        jobs = reuse['total']
        cached = reuse['reused'] + reuse.get('restored', 0)
        cap = declared_cores(step)
        max_cores = min(cap, budget) if isinstance(cap, int) else budget
        exact_cores = max_cores if cap == 'all' or max_cores == 1 else None
        observations = cost.get('observations', [])
        measured_cores = sorted({r['cores'] for r in observations if not r.get('reference_only')
                                 and r['cores'] <= max_cores})
        per_job, matched = {}, []
        estimate_cores = None
        for grant in ([exact_cores] if exact_cores is not None else measured_cores):
            ranges, applicable = _estimate(observations, step, compiled, store, grant, jobs)
            if len(ranges) > len(per_job):
                per_job, matched, estimate_cores = ranges, applicable, grant
            if len(per_job) == jobs:
                break
        record = dict(step=step['id'], operator=operator, jobs=jobs, cached=cached, basis=cost['basis'],
                      cores_max=max_cores, cores_exact=exact_cores, observations=matched or observations,
                      basis_jobs=len(per_job), memory_over_limit=step['id'] in over_limit)
        if trigger:
            record.update(explicit_bin={'parameter': parameter, 'value': bin_size},
                          parallelism=cost['parallelism'])
        if len(per_job) == jobs:
            record['estimate_cores'] = estimate_cores
            record['wall_s_per_job'] = [min(lo for lo, _ in per_job.values()), max(hi for _, hi in per_job.values())]
            record['wall_s_total'] = [sum(lo for lo, _ in per_job.values()), sum(hi for _, hi in per_job.values())]
        switches = compiled['cost_switches'].get(step['id'], {})
        # a row triggered by an explicit parameter offers its alternative on that parameter (it is no measure switch)
        alternatives = [a for a in cost.get('alternatives', [])
                        if a['parameter'] in switches or (trigger and a['parameter'] == trigger['parameter'])]
        named = {a['parameter'] for a in alternatives}
        alternatives.extend(dict(parameter=k, value=v) for k, v in switches.items() if k not in named)
        record['alternatives'] = alternatives
        out.append(record)
    return out


def _wall(bounds):
    lo, hi = bounds
    scale, unit = (3600, 'h') if hi >= 3600 else (60, 'min')
    low, high = f'{lo / scale:.2g}', f'{hi / scale:.2g}'
    return f'{low}{f"–{high}" if high != low else ""} {unit}'


def _give(option):
    what = f"omit {option['parameter']}" if option.get('omit') else f"{option['parameter']}={option['value']!r}"
    return what + (f" ({option['effect']})" if option.get('effect') else '')


def cost_lines(value):
    lines = []
    for row in value.get('plan_costs', []):
        exact = row['cores_exact']
        cores = f'{exact} core(s)/job' if exact is not None else f'up to {row["cores_max"]} cores/job, scheduler grants vary'
        cached = f', {row["cached"]} already reusable or restorable' if row['cached'] else ''
        line = f'- {row["step"]} ({row["operator"]}, {row["jobs"]} jobs{cached}, {row.get("parallelism", cores)})'
        if explicit := row.get('explicit_bin'):
            line += (f' — The call explicitly sets {explicit["parameter"]}={explicit["value"]} bp. '
                     f'{row["basis"]}')
        elif row.get('wall_s_total'):
            assumption = f' at {row["estimate_cores"]} core(s)/job' if exact is None else ''
            line += (f' — about {_wall(row["wall_s_per_job"])} per job, '
                     f'{_wall(row["wall_s_total"])} summed job wall if all compute{assumption}.')
        else:
            line += f' — no measured rate for this plan. {row["basis"]}'
        if row['memory_over_limit']:
            line += " A job is over the plan's memory limit."
        for obs in row['observations']:
            grant = f'{obs["cores"]} core(s)' if obs.get('cores') else 'core grant unavailable'
            prefix = 'at least ' if obs.get('lower_bound') else ''
            line += f' Observed {prefix}{_wall(obs["wall_s"])} on {obs["host"]} ({grant}, {obs["workload"]}). Source: {obs["source"]}.'
        if row['alternatives']:
            line += ' Change the plan with ' + ', '.join(map(_give, row['alternatives'])) + '.'
        lines.append(line)
    heading = ('Expected cost of long steps:' if any(row.get('explicit_bin') for row in value.get('plan_costs', []))
               else 'Expected cost of long steps (summed job wall, concurrent jobs can overlap):')
    return [heading, *lines] if lines else []
