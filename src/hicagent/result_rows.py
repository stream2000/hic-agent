"""Bounded, human-readable rows for a query's declared table outputs."""
import csv
import io
import json
from pathlib import Path

ROW_BUDGET = 4000
METHOD_BUDGET = 2500


def table_rows(path):
    """Return columns, a bounded prefix, and the complete row count."""
    path = Path(path)
    if path.suffix == '.parquet':
        import pyarrow.parquet as pq
        table = pq.ParquetFile(path)
        rows = []
        for batch in table.iter_batches(batch_size=64):
            rows.extend(batch.to_pylist())
            if len(rows) >= ROW_BUDGET:
                break
        columns = table.schema_arrow.names
        return columns, [[r[c] for c in columns] for r in rows[:ROW_BUDGET]], table.metadata.num_rows
    if path.suffix == '.tsv':
        with path.open(newline='') as handle:
            reader = csv.reader(handle, delimiter='\t')
            columns = next(reader)
            rows, total = [], 0
            for row in reader:
                total += 1
                if len(rows) < ROW_BUDGET:
                    rows.append(row)
        return columns, rows, total
    if path.suffix == '.json':
        data = json.loads(path.read_text())
        if isinstance(data, dict) and all(not isinstance(v, (dict, list)) for v in data.values()):
            data = [data]
        if isinstance(data, list) and data and all(isinstance(r, dict) for r in data):
            columns = list(dict.fromkeys(c for r in data for c in r))
            return columns, [[r.get(c) for c in columns] for r in data[:ROW_BUDGET]], len(data)
    return None


def _line(values):
    def rounded(value):
        if isinstance(value, float):
            return float(format(value, '.6g'))
        if isinstance(value, dict):
            return {k: rounded(v) for k, v in value.items()}
        if isinstance(value, list):
            return [rounded(v) for v in value]
        return value

    def cell(value):
        if isinstance(value, float):
            return format(value, '.6g')
        if isinstance(value, (dict, list)):
            return json.dumps(rounded(value), ensure_ascii=False, separators=(',', ':'))
        return '' if value is None else str(value)
    out = io.StringIO()
    csv.writer(out, delimiter='\t', lineterminator='\n').writerow([cell(v) for v in values])
    return out.getvalue()


def attach_rows(tables):
    """Share one text budget across declared outputs; retain complete-row boundaries."""
    remaining = ROW_BUDGET
    for index, (output, table, path) in enumerate(tables):
        columns, rows, total = table
        budget = remaining // (len(tables) - index)
        footer = f'{total} rows in all; full table in {path}'
        text = _line(columns)
        shown = 0
        for row in rows:
            line = _line(row)
            if len(text) + len(line) + len(footer) + 1 > budget:
                break
            text += line
            shown += 1
        if shown < total:
            text += footer + '\n'
        # An unusually wide header may itself exceed the available text budget.
        if len(text) > budget:
            text = footer + '\n'
            shown = 0
        if len(text) > budget:
            text = ''
        output['table'] = dict(text=text, total_rows=total, shown_rows=shown if text else 0,
                               truncated=shown < total or not text, path=str(path))
        remaining -= len(text)


def method_sentence(spec, params):
    """Use the first matching parameter description in declaration order."""
    for name, declaration in spec.get('params', {}).items():
        if name not in params or not isinstance(declaration, dict):
            continue
        value = params[name]
        descriptions = declaration.get('does_by_value', ())
        if isinstance(descriptions, dict):
            descriptions = descriptions.items()
        for choice, sentence in descriptions:
            if value == choice and isinstance(value, bool) == isinstance(choice, bool):
                return sentence
    return spec.get('does')


def job_method_sentence(spec, job):
    """Describe a completed job using the values it used."""
    params = job.get('params', {})
    if job.get('effective_params') or job.get('unused_params'):
        params = {**params, **job.get('effective_params', {})}
        for name in job.get('unused_params', {}):
            params.pop(name, None)
    return method_sentence(spec, params)


def _used_methods(steps, jobs, *, by_sentence=False):
    """Collect registered operators actually completed, including reused jobs."""
    specs = {step['id']: step for step in steps if 'operator' in step or step.get('method')}
    used = {}
    for job in jobs:
        if job['status'] != 'completed' or job['id'] not in specs:
            continue
        step = specs[job['id']]
        name = step.get('operator', step['id'])
        spec = step['spec'] if 'operator' in step else {**step['method'], 'params': step.get('parameters', {})}
        sentence = job_method_sentence(spec, job) if by_sentence else None
        key = (name, sentence) if by_sentence else name
        entry = used.setdefault(key, {'spec': spec, 'params': []})
        params = job['params']
        if params not in entry['params']:
            entry['params'].append(params)
    return used


def library_settings(steps, jobs):
    """{(operator, value, reason): [step ids]}: values completed jobs actually passed to a library that
    differ from its default or are derived from other settings, with the registered default
    and the reason (first sentence of the registered basis). Settings registered without a library
    default (default —: descriptions such as which map an E1 came from) are only in parameters.tsv."""
    specs = {step['id']: step for step in steps if step.get('spec', {}).get('settings')}
    values = {}
    for job in jobs:
        if job['status'] == 'completed' and job['id'] in specs:
            for key, value in job.get('settings', {}).items():
                if specs[job['id']]['spec']['settings'][key]['default'] == '—':
                    continue
                seen = values.setdefault((job['id'], key), [])
                if value not in seen:
                    seen.append(value)
    lines = {}
    for (sid, key), seen in values.items():
        step = specs[sid]
        spec = step['spec']['settings'][key]
        shown = ' / '.join(v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, separators=(',', ':'))
                           for v in seen)
        from .delivery_summary import first_sentence
        reason = first_sentence(spec['basis'])
        lines.setdefault((step['operator'], f"{key}={shown} (library default {spec['default']})", reason), []).append(sid)
    return lines


def method_cards(steps, jobs):
    """Full registered definitions and resolved parameters for methods.json."""
    used = _used_methods(steps, jobs, by_sentence=True)
    settings = library_settings(steps, jobs)
    cards = []
    compact = lambda v: json.dumps(v, ensure_ascii=False, separators=(',', ':'))
    for (name, sentence), entry in used.items():
        spec = entry['spec']
        reference = spec.get('reference', {})
        source = {k: reference[k] for k in ('source', 'script', 'lines', 'same', 'differs', 'basis') if k in reference}
        library = [value + ': ' + reason for (operator, value, reason) in settings if operator == name]
        if sentence is None:
            sentence = 'the registration states no definition, direction, unit or handling of missing values'
        cards.append(f"{name}: {sentence} actual_params={compact(entry['params'])}\n"
                     + (f"library_settings={compact(library)}\n" if library else '')
                     + f"reference={compact(source)}")
    return cards


def method_summaries(steps, jobs):
    """One line per completed operator: actual deviations and source basename."""
    lines = []
    for name, entry in _used_methods(steps, jobs).items():
        spec = entry['spec']
        declarations = spec.get('params', {})
        variants = []
        for params in entry['params']:
            changed = {key: value for key, value in params.items()
                       if key not in declarations or 'default' not in declarations[key]
                       or value != declarations[key]['default']}
            if changed not in variants:
                variants.append(changed)
        params = 'defaults' if variants == [{}] else json.dumps(
            variants[0] if len(variants) == 1 else variants,
            ensure_ascii=False, separators=(',', ':'))
        script = Path(spec.get('reference', {}).get('script') or '').name or 'no matching script'
        lines.append(f'{name}: {params}; {script}')
    return lines
