"""Check registered measure tables against the possible layouts of their producing steps.

Inspect the graph and layouts without opening matrices or running operators. Optional
branches are included so their declarations are inspected even when off by default.
"""
from collections import defaultdict
from fnmatch import fnmatchcase
from functools import cache
from pathlib import Path
import re

from hicagent.compiler import include_bindings, input_refs, measure_registry, step_tables
from hicagent.planner.compose import Composer
from hicagent.delivery import result_table_base
from hicagent.library import load
from hicagent.value_expansion import replace_parameters, walk_steps
from tests.helpers.library import SET, code_files


def graph(library, query, bound=None, prefix=''):
    """Return candidate steps and the output aliases that can export each step port."""
    values = {name: spec.get('default', '$' + name) for name, spec in query.get('parameters', {}).items()}
    values.update(bound or {})
    steps, refs = [], defaultdict(set)
    for step in walk_steps(query.get('steps') or []):
        if child := library.queries.get(step.get('include')):
            bindings = include_bindings(step, child, {name: '$' + name for name in values})
            supplied = {name: replace_parameters(expr, values) for name, (expr, _) in bindings.items()}
            below, ports = graph(library, child, supplied, prefix + step['as'] + '.')
            steps.extend(below)
            for port, producers in ports.items():
                refs[f"{step['as']}.{port}"].update(producers)
        elif name := step.get('operator'):
            op = library.operators[name]
            params = {key: spec.get('default') for key, spec in op.spec.get('params', {}).items()
                      if isinstance(spec, dict) and 'default' in spec}
            params.update(replace_parameters(step.get('params', {}), values))
            sid = prefix + step['id']
            steps.append(dict(id=sid, operator=name, params=params))
            for port in op.for_params(params).spec['outputs']:
                refs[step['id']].add((sid, port))
                refs[f"{step['id']}.{port}"].add((sid, port))

    outputs = {name: {producer for ref in input_refs(spec['from']) for producer in refs[ref]}
               for name, spec in query.get('outputs', {}).items()}
    return steps, outputs


@cache
def writer_source(root, sources):
    return '\n'.join(path.read_text() for name in sources
                     if (path := root / 'operators' / name.partition(':')[0]).is_file())


def layouts(library, query):
    steps, outputs = graph(library, query)
    aliases = defaultdict(set)
    for alias, ports in outputs.items():
        for producer in ports:
            aliases[producer].add(alias)
    for step in steps:
        name, params = step['operator'], step['params']
        spec = library.operators[name].for_params(params).spec
        scopes = {name, step['id'], step['id'].split('.')[-1], params.get('result_key')}
        source = writer_source(library.root, (spec['impl'], *sorted(code_files(library, spec))))
        files = [(Path(path), port, scopes | aliases[step['id'], port])
                 for port, output in spec['outputs'].items() for path in output.get('files') or []]
        yield name, params.get('result_key'), source, files, step_tables(library, step) or set()


def match_table(table, layout):
    operator, result_key, source, files, tables = layout
    if len(table.parts) == 2 and table.parts[0] == operator and table.name in tables:
        return True

    parquet = table.with_suffix('.parquet')
    # Older specs name a result directory. Check the concrete filename in its source,
    # or a quoted table name where the writer appends the extension for several outputs.
    basename = re.search(r'(?<![\w-])(?:' + re.escape(table.name) + '|' + re.escape(parquet.name) + r')(?![\w-])',
                         source)
    named_output = (re.search(r"['\"]" + re.escape(table.stem) + r"['\"]", source)
                    and ('.parquet' in source or '.tsv' in source))
    for file, port, scopes in files:
        in_result = file.parts[0] == 'result'
        if file.suffix in ('.tsv', '.parquet'):
            pattern = re.sub(r'<[^>]+>', '*', file.with_suffix('.tsv').as_posix())
            if in_result and len(table.parts) > 2:
                stage_path = pattern.removeprefix('result/')
                if fnmatchcase(table.as_posix(), stage_path):
                    return result_table_base(table, {table.as_posix()}) / table.name == table
            if len(table.parts) == 2 and fnmatchcase(table.name, Path(pattern).name):
                if table.parts[0] in scopes or (in_result and table.parts[0] == file.parts[1]):
                    return True
        elif in_result and len(file.parts) > 1:
            stage = file.parts[1]
            if len(table.parts) == 3 and table.parts[:2] == (stage, result_key) and basename:
                # For an exact nested declaration, project the named staged table through
                # the delivery layout, including namespace preservation.
                return result_table_base(table, {table.as_posix()}) / table.name == table
            if len(table.parts) != 2 or table.parts[0] not in scopes | {stage}:
                continue
            if basename or named_output:
                return True
            # Directory registrations also cover writers that name each file for the
            # step's result_key or for one of the operator's output ports.
            prefix = re.escape(f'result/{stage}/')
            if table.stem == result_key and re.search(prefix + r'''.*params\[['"]result_key['"]\].*\.(?:parquet|tsv)''', source):
                return True
            if table.stem == port and re.search(prefix + r'\{\w+\}\.(?:parquet|tsv)', source):
                return True

    # A stage can also write a side file alongside its declared primary port.
    if len(table.parts) == 2 and basename:
        stage = re.escape(table.parts[0])
        joined = r'''Path\(['"]result['"]\)\s*/\s*['"]''' + stage + r'''['"]'''
        literal = r'\bresult/' + stage + r'[/\x27"]'
        return bool(re.search(literal + '|' + joined, source))
    # ... or into a named subfolder of the stage: the writer names '<subfolder>/<file>' literally.
    if len(table.parts) == 3 and basename and table.parts[0] == operator:
        return bool(re.search(r'''['"]''' + re.escape(table.parts[1]) + '/(?:' + re.escape(table.name) + '|'
                              + re.escape(parquet.name) + r''')['"]''', source))
    return False


def layout_problems(library):
    render = Composer(library)
    for name, measure in measure_registry(library).items():
        pending = {Path(item['table']) for item in measure.get('delivers') or []}
        if not pending:
            continue
        fragments = {measure.get('fragment'), *(item.get('fragment') for item in measure.get('secondary_outputs') or [])}
        for fragment in sorted(f for f in fragments if f):
            candidates = list(layouts(library, library.queries[fragment]))
            pending = {table for table in pending if not any(match_table(table, layout) for layout in candidates)}
        if pending:
            # The family can add writers outside the default fragment, or rename the exports.
            request = dict(name='audit-' + name, question=name, measures=[name])
            composed = render.compose(request)
            assert composed.get('query'), (name, composed.get('problems'))
            candidates = list(layouts(library, composed['query']))
            pending = {table for table in pending if not any(match_table(table, layout) for layout in candidates)}
        for table in sorted(pending):
            yield name, table.as_posix()


def test_registered_deliveries_have_producing_step_layouts():
    unresolved = list(layout_problems(load(SET)))
    assert not unresolved, 'Measure tables without a producing step layout:\n' + '\n'.join(
        f'{measure}: {table}' for measure, table in unresolved)


def test_registered_card_links_have_delivery_declarations():
    registry = measure_registry(load(SET))
    declared = {name: {item['table'] for item in measure.get('delivers') or []}
                for name, measure in registry.items()}
    available = set().union(*(declared[name] for name, m in registry.items() if m.get('output')))
    table_path = r'(?:[\w.-]+/)+[\w.-]+\.tsv\b'

    def references(value):
        if isinstance(value, list):
            for item in value:
                yield from references(item)
        elif isinstance(value, dict):
            for key, item in value.items():
                if key == 'table' and isinstance(item, str):
                    yield item, available
                else:
                    yield from references(item)

    problems = set()
    for name, measure in registry.items():
        for field, value in measure.items():
            if field != 'delivers':
                problems.update((name, field, path) for path, allowed in references(value) if path not in allowed)
        # The card prints e1_used.says verbatim apart from track substitutions.
        # A different measure's declaration cannot guarantee an unconditional path here.
        says = (measure.get('e1_used') or {}).get('says', '')
        problems.update((name, 'e1_used.says', path) for path in re.findall(table_path, says)
                        if path not in declared[name])
    assert not problems, 'Card links without a delivery declaration:\n' + '\n'.join(
        f'{name} {field}: {path}' for name, field, path in sorted(problems))
