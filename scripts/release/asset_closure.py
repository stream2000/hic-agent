#!/usr/bin/env python3
"""Trace the showcase roots through an asset set and report their dependencies.

Pass the portal's showcase.json as the root list. With --calls, recover any
additional formal-run compose measures using the portal's run ID convention.
The optional file list is used to copy the closure before editing shared YAML.
asset_dir is a library tree or the asset repository (its sets core and lab are assembled into one tree first).
"""
import argparse
import ast
from collections import defaultdict, deque
import csv
import json
from pathlib import Path
import posixpath
import re
import sys
import tempfile

import yaml


STRUCTURAL_TERMS = (
    'layer', 'kind', 'family', 'switch', 'dataset', 'provenance', 'verdict',
    'primary', 'secondary', 'not_primary', 'limits', 'bias',
    'baselines', 'term.preset', 'parameter_sets', 'reference_condition',
)
TOKEN = re.compile(r'[\w-]+')
RUNTIME_FILES = ('assetset.yaml', 'domains.py', 'operators/_common.py')
# One file per definition: the engine reads every file of these directories at load.
RUNTIME_DIRS = ('types', 'vocabulary', 'variants', 'glossary', 'references/assemblies', 'references/assembly_check')


def read_yaml(path):
    return yaml.safe_load(path.read_text(encoding='utf-8'))


def fields(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key, item
            yield from fields(item)
    elif isinstance(value, list):
        for item in value:
            yield from fields(item)


def strings(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)
    elif isinstance(value, str):
        yield value


def renderer(root):
    """The engine's composer over the set at `root` (it reads the registry, the families and the completion of a measure list)."""
    from hicagent.library import load
    from hicagent.planner.compose import Composer
    return Composer(load(root))


def build_graph(root, showcase, calls=None):
    graph = defaultdict(set)
    files = defaultdict(set)
    content = {}
    source_paths = {p.relative_to(root).as_posix() for p in root.rglob('*')
                    if p.is_file() and '__pycache__' not in p.parts}

    runtime_files = sorted(
        {*RUNTIME_FILES, *(p for p in source_paths if p.startswith(tuple(d + '/' for d in RUNTIME_DIRS)) and p.endswith('.yaml'))})

    def node(kind, name, file=None, data=None):
        entry = kind, name
        if file is not None:
            files[entry].add(file)
        if data is not None:
            content[entry] = data
        return entry

    def edge(parent, kind, name):
        graph[parent].add((kind, name))

    def file_edge(parent, path):
        path = str(path)
        if path not in source_paths:
            raise ValueError(f'{parent} references missing file {path}')
        edge(parent, 'file', path)
        node('file', path, path)

    for kind, glob in [('query', 'queries/*/query.yaml'), ('fragment', 'fragments/*/fragment.yaml'),
                       ('measure', 'measures/*.yaml'), ('check', 'checks/*/check.yaml')]:
        for path in sorted(root.glob(glob)):
            relative = path.relative_to(root).as_posix()
            data = read_yaml(path)
            name = data.get('measure') if kind == 'measure' else path.parent.name
            entry = node(kind, name, relative, data)
            if kind != 'measure':
                for sibling in path.parent.rglob('*'):
                    if sibling.is_file() and '__pycache__' not in sibling.parts:
                        # Run/review records describe the frozen checkout.
                        if sibling.name not in {'ran.yaml', 'review.yaml'}:
                            file_edge(entry, sibling.relative_to(root))
    for path in sorted(root.glob('operators/*.yaml')):
        doc = read_yaml(path)
        operators = doc.get('operators', doc)
        if isinstance(operators, list):
            operators = {row['name']: row for row in operators}
        for name, data in operators.items():
            node('operator', name, path.relative_to(root).as_posix(), data)
    for kind, folder in [('type', 'types'), ('image', 'references/images'), ('paper', 'references/papers')]:
        for path in sorted((root / folder).glob('*.yaml')):
            node(kind, path.stem, f'{folder}/{path.name}', read_yaml(path))

    # vocabulary/<section>/<name>.yaml: {section: [entry, ...]} in file-name order, each with its file
    vocab, vocab_files = {}, {}
    for path in sorted((root / 'vocabulary').glob('*/*.yaml')):
        row = read_yaml(path)
        vocab.setdefault(path.parent.name, []).append(row)
        vocab_files[id(row)] = path.relative_to(root).as_posix()
    # variants/<name>.yaml (D95; formerly vocabulary/parameter_sets): one value per override of each block
    for path in sorted((root / 'variants').glob('*.yaml')):
        doc = read_yaml(path)
        row = {'name': doc['name'], 'values': [
            {'family': block.get('group', ''), **({'only_with': block['measures']} if block.get('measures') else {})}
            for block in doc.get('extends') or [] for _ in block.get('overrides') or {}]}
        vocab.setdefault('parameter_sets', []).append(row)
        vocab_files[id(row)] = path.relative_to(root).as_posix()
    concepts = {}
    for section, kind in [('concepts', 'concept'), ('labels', 'label'), ('inputs', 'input'), ('scales', 'scale')]:
        for row in vocab.get(section, ()):
            entry = node(kind, row['name'], vocab_files[id(row)], row)
            for name in (row['name'], row.get('list')):
                if name:
                    concepts.setdefault(name, []).append(entry)
    for row in vocab.get('parameter_sets', ()):
        node('parameter_set', row['name'], vocab_files[id(row)], row)
    for row in vocab.get('group_classes', ()):
        node('group_class', row['name'], vocab_files[id(row)], row)
    glossary = []
    for path in sorted((root / 'glossary').glob('*.yaml')):
        row = read_yaml(path)
        glossary.append(row)
        node('term', row['key'], f'glossary/{path.name}', row)

    render = renderer(root)
    measures = render.registry()
    references = defaultdict(list)
    for name, data in content.items():
        if name[0] == 'check':
            for operator in data.get('ops', ()):
                references[operator].append(name)
    for entry, data in list(content.items()):
        kind, name = entry
        for key, value in fields(data):
            if key in {'operator', 'include', 'fragment', 'measure', 'image'} and isinstance(value, str):
                target_kind = 'fragment' if key == 'include' else key
                if target_kind != 'measure' or (target_kind, value) in content:
                    edge(entry, target_kind, value)
            if key in {'checks', 'combine_checks'} and isinstance(value, list):
                for check in value or ():
                    edge(entry, 'check', check if isinstance(check, str) else check['check'])
            if key == 'type' and isinstance(value, str) and ('type', value) in content:
                edge(entry, 'type', value)
        if kind in {'query', 'fragment', 'measure', 'operator', 'concept', 'scale', 'input', 'label'}:
            tokens = set(TOKEN.findall(' '.join(strings(data))))
            for token in tokens & concepts.keys():
                graph[entry].update(concepts[token])
        if kind == 'query':
            for path in runtime_files:
                file_edge(entry, path)
            if data.get('standard_roles'):
                graph[entry].update(e for e in content if e[0] == 'group_class')
        elif kind == 'operator':
            graph[entry].update(references[name])
            if reference_set := data.get('reference_set'):
                for manifest in (root / 'references' / reference_set['name']).glob('*.yaml'):
                    file_edge(entry, manifest.relative_to(root))
            from hicagent.library.load import registration_files
            for source in registration_files(data):
                file_edge(entry, posixpath.normpath('operators/' + source.partition(':')[0]))
        elif kind == 'measure':
            for paper in data.get('source', {}).get('paper', ()):
                edge(entry, 'paper', paper)
            for dependency in data.get('depends', ()):
                target_kind = next((k for k in ('measure', 'fragment', 'operator') if (k, dependency) in content), None)
                if target_kind is not None:
                    edge(entry, target_kind, dependency)
            if render._verdicts(data.get('verdict')):
                edge(entry, 'measure', 'replicate_rule')
            reading = data.get('equal_depth_definition', {}).get('reads')
            if reading:
                edge(entry, 'measure', reading)
            for qualifier in render.qualifier_names(data):
                if qualifier in measures:
                    edge(entry, 'measure', qualifier)
            for key in ('alongside', 'side_evidence'):
                for measure in data.get(key, ()):
                    edge(entry, 'measure', measure)
            from hicagent.planner.compose.consts import NO_FAMILY, UNIMPLEMENTED
            if data.get('status') != UNIMPLEMENTED and render._family_of_measure(name, measures) != NO_FAMILY:
                families = render.families_of({'measures': [{'measure': name}]}, measures)
                for family in families:
                    scale = next(row for row in vocab['scales'] if row['family'] == family)
                    edge(entry, 'scale', scale['name'])
                entries, _, problems = render.complete([name], measures)
                if problems:
                    raise ValueError(problems)
                for added in entries:
                    if added['measure'] != name:
                        edge(entry, 'measure', added['measure'])
        elif kind == 'scale':
            edge(entry, 'fragment', data['family'])

    manifest = read_yaml(root / 'assetset.yaml')
    for key in ('environment', 'build', 'composition', 'cards', 'response'):
        file_edge(('file', 'assetset.yaml'), manifest[key].partition(':')[0])
    # Registered engine resources and tool modules loaded by file path.
    owners = {
        'references/assemblies/hg38.yaml': ['references/hg38/arms.tsv'],
    }
    owners.update({p: [] for p in runtime_files if p.startswith('references/') and p not in owners})
    for owner, paths in owners.items():
        if owner.startswith('references'):
            for key, value in fields(read_yaml(root / owner)):
                if key in {'path', 'tss'} and isinstance(value, str) and f'references/{value}' in source_paths:
                    paths.append(f'references/{value}')
                if key == 'image':
                    edge(('file', owner), 'image', value)
        for path in paths:
            file_edge(('file', owner), path)

    # Python sources use both relative imports and explicit paths to library files.
    for path in sorted(source_paths):
        if not path.endswith('.py'):
            continue
        parsed = ast.parse((root / path).read_text(encoding='utf-8'), filename=path)
        entry = 'file', path
        parent = Path(path).parent
        for item in ast.walk(parsed):
            if isinstance(item, ast.ImportFrom):
                if item.level:
                    base = parent.parents[item.level - 2] if item.level > 1 else parent
                    modules = [item.module] if item.module else [alias.name for alias in item.names]
                elif item.module and item.module.startswith('assets.'):
                    base, modules = Path('.'), [item.module.removeprefix('assets.')]
                else:
                    continue
                for module in modules:
                    target = (base / (module.replace('.', '/') + '.py')).as_posix()
                    if target in source_paths:
                        file_edge(entry, target)
            if isinstance(item, ast.Constant) and isinstance(item.value, str):
                for candidate in (item.value, f'tools/{item.value}', f'references/{item.value}'):
                    if candidate in source_paths and candidate != path:
                        file_edge(entry, candidate)

    extras = {name: {'formal-run compose'} for name in showcase['extra_measures']}
    for name, rows in (calls or {}).get('m', {}).items():
        for run in showcase.get('formal_runs', ()):
            if any(row[0].startswith(f'quick__{run}-r') for row in rows):
                extras.setdefault(name, set()).add(run)
    roots = {('query', name): name for name in showcase['queries']}
    roots.update({('measure', name): 'showcase → ' + ', '.join(sorted(runs)) + ' → ' + name
                  for name, runs in extras.items()})
    return graph, files, content, roots, glossary, vocab


def trace(graph, roots, files):
    paths = defaultdict(dict)
    for origin, label in roots.items():
        todo = deque([(origin, label)])
        while todo:
            entry, chain = todo.popleft()
            if origin in paths[entry]:
                continue
            if entry not in files:
                raise ValueError(f'Missing dependency: {chain}')
            paths[entry][origin] = chain
            for target in sorted(graph[entry]):
                todo.append((target, f'{chain} → {target[0]} {target[1]}'))
    return paths


def closure(root, showcase, calls=None):
    graph, files, content, roots, glossary, vocab = build_graph(root, showcase, calls)
    reached = trace(graph, roots, files)
    corpus = {entry: ' '.join(strings(content[entry])).lower() for entry in reached if entry in content}
    for term in glossary:
        key = term['key']
        if key.startswith(STRUCTURAL_TERMS):
            for query in showcase['queries']:
                edge = ('term', key)
                graph['query', query].add(edge)
            continue
        aliases = [key.split('.')[-1], term['en'].split(' (')[0], *term.get('aliases', [])]
        pattern = re.compile(r'(?<!\w)(?:' + '|'.join(re.escape(alias.lower()) for alias in aliases if len(alias) > 2) + r')(?:s|es)?(?!\w)')
        for entry, text in corpus.items():
            if pattern.search(text.replace('_', ' ').replace('-', ' ')) or key in text:
                graph[entry].add(('term', key))
    for preset in vocab.get('parameter_sets', ()):
        for value in preset['values']:
            family = ('fragment', value['family'])
            if family in reached and all(('measure', m) in reached for m in value.get('only_with', ())):
                graph[family].add(('parameter_set', preset['name']))
    reached = trace(graph, roots, files)
    return reached, sorted({f for entry in reached for f in files[entry]})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('asset_dir', type=Path)
    parser.add_argument('showcase', type=Path)
    parser.add_argument('--calls', type=Path)
    parser.add_argument('--files', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='asset-closure-') as tmp:
        asset_dir = args.asset_dir
        if (asset_dir / 'sets').is_dir():      # an asset repository: trace the library of its sets core and lab
            sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
            from hicagent.library.sets import assemble_sources
            asset_dir = assemble_sources(asset_dir, ['lab'], Path(tmp) / 'assets')
        paths, files = closure(asset_dir, json.loads(args.showcase.read_text()),
                               json.loads(args.calls.read_text()) if args.calls else None)
    with args.output.open('w', encoding='utf-8', newline='') as out:
        writer = csv.writer(out, delimiter='\t', lineterminator='\n')
        writer.writerow(['entry', 'kind', 'why included'])
        for (kind, entry), sources in sorted(paths.items()):
            writer.writerow([entry, kind, ' | '.join(sources.values())])
    if args.files:
        args.files.write_text('\n'.join(files) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
