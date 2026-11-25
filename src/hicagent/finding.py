"""Catalog and named authoring pages."""
from pathlib import Path
import hashlib
import importlib
import inspect
import json
import re
import yaml
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from .compiler import _optional, _refs, binding_text, compile_query
from .importing import ADAPTERS, FILE_ADAPTERS, SIGNAL_ADAPTERS, adapter_types, default_type, signal_declaration_example
from .workspace.store import Store

FORMAT = Path(__file__).with_name('FORMAT.md')
OUTPUT_COUNT = 'one object per output slot per job; for_each collects a list'


class _PreflightStore:
    """Compile against an identity overlay; catalog reads do not register matrices."""
    def __init__(self, parent):
        self.parent, self.identities, self.hits = parent, {}, {}

    @property
    def root(self):
        return self.parent.root

    def get(self, oid):
        if oid not in self.identities:
            self.identities[oid] = self.parent.get(oid)
        return self.identities[oid]

    def register(self, identity, staged_dir=None):
        oid = identity['object_id']
        self.identities[oid] = identity
        if staged_dir is not None:
            self.parent.register(identity, staged_dir)
        return oid

    def resolve(self, oid):
        if self.get(oid)['content'].get('external'):
            return Store.resolve(self, oid)
        return self.parent.resolve(oid)

    def reuse(self, key):
        if key not in self.hits:
            self.hits[key] = self.parent.reuse(key)
        return self.hits[key]

    def read_history(self):
        return self.parent.read_history()

    def read_receipt(self, run_id):
        return self.parent.read_receipt(run_id)


def _include(q, name):
    return {'include': name, 'as': 'part',
            'bind': {k: '<parent input or step>' if not _optional(spec) else '<parent input or step, or []>'
                     for k, spec in q['inputs'].items() if 'replaces' not in spec},
            'params': {k: '$' + k for k in q.get('parameters', {})}}


def _brief(value):
    # A contiguous chromosome list has an exact, shorter display spelling.
    if isinstance(value, list) and len(value) > 2:
        first, last = str(value[0]), str(value[-1])
        if first.startswith('chr') and first[3:].isdigit() and last.startswith('chr') and last[3:].isdigit():
            if value == [f'chr{i}' for i in range(int(first[3:]), int(last[3:]) + 1)]:
                return first + '…' + last
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def type_text(kind):
    """A slot's type as shown: several accepted types joined by a vertical bar."""
    return ' | '.join(kind) if isinstance(kind, list) else kind


def _input_text(spec):
    text = type_text(spec['type'])
    if 'replaces' in spec or _optional(spec):
        text += ' (optional)'
    if spec.get('count'):
        count = spec['count']
        if isinstance(count, int):
            text += f' ×{count}'
        elif count.get('min') == count.get('max'):
            text += f" ×{count['min']}"
        else:
            text += f" ×{count.get('min', 0)}…{count.get('max', 'n')}"
    if spec.get('select'):
        text += ' ' + ','.join(k + '=' + _brief(v) for k, v in spec['select'].items())
    return text


def _compiler(lib, dataset, store, name):
    """compile_with(params): compile `name` into the given store, or into a throwaway one."""
    def compile_with(params):
        if store is None:
            with TemporaryDirectory(prefix='.find-', dir=lib.root.parent) as directory:
                return compile_query(lib, dataset, Store(directory), name, params)
        return compile_query(lib, dataset, store, name, params)
    return compile_with


def query_info(lib, dataset, name, store=None):
    q = lib.queries[name]
    cases = lib.query_dir(name) / 'tests/cases.yaml'
    saved_params = yaml.safe_load(cases.read_text())[-1]['params'] if cases.exists() else {}
    compile_with = _compiler(lib, dataset, store, name)
    # The card shows what run(query=name) with no params compiles to: same resolver, same values.
    bare = compile_with({})
    parameters, example = {}, dict(saved_params)
    for key, spec in q.get('parameters', {}).items():
        options = [] if isinstance(spec['type'], list) else dataset.options(spec.get('suggest', spec['type']))
        source = bare['param_sources'].get(key, 'caller')
        value = bare['params'].get(key) if source != 'caller' else None
        if value is None and spec.get('suggest') == 'condition_groups':
            source = 'data'
        parameters[key] = {**spec, 'options': options, 'value': value, 'from': source}
        if value is None and options:
            value = next((x for x in options if x != dataset.defaults.get('reference_condition')), options[0])
            value = [value] if spec['type'].startswith('list[') else value
        if source == 'caller' and key not in saved_params:
            example[key] = f"{spec['type']}: {spec.get('basis', 'set by the caller.')}" if value is None else value
    # Caller-only choices remain needs; to list what else is missing, compile once more with the
    # registered conditions and their members filled in. Saved examples are not dataset defaults.
    compiled, probe = bare, {}
    if bare['needs']:
        if 'conditions' in q.get('parameters', {}):
            probe['conditions'] = [c for c in dataset.conditions if c != dataset.defaults.get('reference_condition')]
        reference = dataset.defaults.get('reference_condition')
        if reference:
            for key in ('confirmed_groups', 'groups'):
                if key in q.get('parameters', {}) and parameters[key]['from'] == 'caller':
                    probe[key] = {c: dataset.members(c) for c in [reference, *probe.get('conditions', [])]}
        compiled = compile_with(probe)
    missing = [e['where'] + ': ' + e['what'] + ('; ' + e['hint'] if e.get('hint') else '')
               for e in compiled['errors']]
    missing.extend('required parameter ' + n['param'] if 'param' in n else 'required input ' + n['input']
                   for n in compiled['needs'])
    missing.extend(c['check'] + ': ' + c['line'] for c in compiled['checks']
                   if c['result'] == 'mismatch' and not c.get('accepted'))
    missing = list(dict.fromkeys(missing))
    row = {'name': name, 'question': q['question'], 'status': lib.query_status(name), 'runnable': not missing, 'missing': missing,
           **({'local': 'writable layer of this workspace (a flow that ran through or a template added by hand; not in the asset library)'}
              if name in lib.local_names else {}),
           'run': {'query': name, 'dataset': dataset.name, 'params': example}}
    if compiled.get('unavailable_components'):
        row['unavailable_components'] = compiled['unavailable_components']
    if any(_refs({k: v for k, v in spec.get('select', {}).items() if k in ('conditions', 'samples')})
           & q.get('parameters', {}).keys() for spec in q['inputs'].values()):
        row['run_help'] = 'Other conditions: change conditions (and groups)'
    if q.get('examples'):
        examples = [({**example, 'flow': str((lib.query_dir(name) / example['flow']).resolve())}
                     if 'flow' in example else example) for example in q['examples']]
        direct = next((e for e in examples if e.get('query') == name and e['dataset'] == dataset.name), None)
        if direct:
            row['run'] = direct
            row['run_help'] = ('A complete example call for this dataset; replace the groups, selections and locked with what the user '
                               'confirmed this time. run delivers the result/ files by itself.')
    if switches(q):
        row['switches'] = switches(q)
    row.update(parameters=parameters, limits=q.get('limits', []))
    if q.get('run_help'):
        row['run_help'] = row.get('run_help', '') + '. ' + q['run_help']
    return row


# Usage card vs provenance: a `basis` or `does` text says how to
# use the value up to its first sentence end (a full stop or a period before a capital); everything after it is the
# evidence, shown only on request.
SENTENCE_END = re.compile(r'。|\.(?=\s+[A-Z])')
PROVENANCE = ('reference', 'references', 'sources', 'impl', 'reads_facts', 'checks', 'combine_checks', 'report', 'implementation', 'container')


def _first(text):
    text = str(text or '')
    end = SENTENCE_END.search(text)
    return text[:end.end()] if end else text


def _rest(text):
    text = str(text or '')
    end = SENTENCE_END.search(text)
    return text[end.end():].strip() if end else ''


def delivers_line(item, path=None):
    """One declared quantity (query.yaml `delivers:`): what it is, the table (path inside the run folder, or the
    delivered path), its columns and the rows to take (the where of detail(section="table")), and the note."""
    where = item.get('where') or {}
    return (f"{item['quantity']}" + (f" [{item['measure']}]" if item.get('measure') else '') + f": {path or item['table']}"
            + (f" · columns {', '.join(item['columns'])}" if item.get('columns') else '')
            + (' · ' + ', '.join(f"{k}={'|'.join(map(str, v)) if isinstance(v, list) else v}" for k, v in where.items())
               if where else '')
            + (f" | {item['note']}" if item.get('note') else '')
            + (f" (only with {item['when']} on)" if item.get('when') and path is None else ''))


def usage_card(lib, dataset, name, store=None):
    """What decides whether the template fits and how to fill it: no method provenance."""
    row = query_info(lib, dataset, name, store=store)
    q = lib.queries[name]
    keep = ('name', 'question', 'status', 'local', 'runnable', 'missing', 'unavailable_components',
            'run', 'run_help', 'switches', 'limits')
    card = {k: row[k] for k in keep if row.get(k) not in (None, '', [])}
    module = listing_module(lib)
    if module is not None and hasattr(module, 'use_lines') and name in lib.requests():
        # how to use it once it matches (the list only screens): the call that plans it, values, switches, refusals
        card.pop('run', None)
        card = {'name': card.pop('name', name), 'how_to_use': module.use_lines(lib, dataset, name), **card}
    card['inputs'] = {k: _input_text(spec) for k, spec in q['inputs'].items()}
    if not q.get('delivers'):
        # a template that declares its deliveries has them (and its outputs) in the :delivers section
        card['outputs'] = {k: v['type'] for k, v in q['outputs'].items()}
    card['parameters'] = {k: {key: value for key, value in (('type', p['type']), ('value', p['value']), ('from', p['from']),
                                                             ('options', p['options']), ('basis', _first(p.get('basis'))))
                              if value not in (None, '', [])}
                          for k, p in row['parameters'].items()}
    if q.get('delivers'):
        # what it delivers, one line per measure; the tables with their columns and rows are the :delivers section
        # (interaction iteration 3: 114 table lines made a many-measure comparison query's card 110k, so every describe
        # naming it went to a file and the measures beside it were asked for again)
        card['delivers'] = delivers_summary(q['delivers'], name)
    card['more'] = (f'What it delivers, every table with its columns and rows, and the outputs: describe(names=["{name}:delivers"]); '
                    f'the flow outline for composing: describe(names=["{name}:outline"]); '
                    f'the include interface: describe(names=["{name}:include"]).')
    return card


def delivers_summary(items, name):
    """One line per measure (or quantity without one) of a template's `delivers:`: how many distinct tables and which.
    A condition is said on the line only when every entry has the same one; entries under different or partial
    conditions point to the :delivers page, which gives each its own (review 3: a table under a second switch read as
    coming with the first)."""
    groups = {}
    for item in items:
        groups.setdefault(item.get('measure') or item['quantity'], []).append(item)
    lines = []
    for key, rows in groups.items():
        tables = list(dict.fromkeys(r['table'] for r in rows))
        whens = {r.get('when') or None for r in rows}
        line = f"{key}: {len(tables)} table{'s' if len(tables) > 1 else ''} ({', '.join(tables)})"
        if whens == {next(iter(whens))} and next(iter(whens)):
            line += f" (only with {next(iter(whens))} on)"
        elif any(whens):
            line += f' (some only under conditions: describe(names=["{name}:delivers"]))'
        lines.append(line)
    return lines


def verb_usage(lib, name):
    spec = lib.operators[name].spec
    return {'name': name, 'does': _first(spec['does']),
            'inputs': {k: _input_text(v) for k, v in spec['inputs'].items()},
            'outputs': {k: v['type'] for k, v in spec['outputs'].items()},
            'params': {k: {key: value for key, value in (('type', p['type']), ('default', p.get('default')), ('unit', p.get('unit')), ('enum', p.get('enum')),
                                                         ('basis', _first(p.get('basis')))) if value not in (None, '', [])}
                       for k, p in (spec.get('params') or {}).items()},
            **({'settings': {k: f"{s['value']} (library default {s['default']}); {_first(s['basis'])}"
                             for k, s in spec['settings'].items() if not s.get('fixed')}}
               if any(not s.get('fixed') for s in (spec.get('settings') or {}).values()) else {}),
            # Definitions fixed in the code (e.g. how replicates combine): named here, stated on the methods page.
            **({'fixed': [k for k, s in spec['settings'].items() if s.get('fixed')]}
               if any(s.get('fixed') for s in (spec.get('settings') or {}).values()) else {}),
            'output_count': OUTPUT_COUNT,
            'more': f'Methods and provenance: describe(names=["{name}:methods"])'}


def verb_methods(lib, name):
    op = lib.operators[name]
    page = {'operator': name, 'does': _rest(op.spec['does']), 'description': op.run.__globals__['__doc__'] if op.run else None,
            'params': {k: _rest(p.get('basis')) for k, p in (op.spec.get('params') or {}).items() if _rest(p.get('basis'))},
            'settings': {k: _rest(s['basis']) for k, s in (op.spec.get('settings') or {}).items() if _rest(s['basis'])},
            'fixed': {k: f"{s['value']}; {s['basis']}" for k, s in (op.spec.get('settings') or {}).items() if s.get('fixed')}}
    page.update({k: op.spec[k] for k in PROVENANCE if op.spec.get(k)})
    return {k: v for k, v in page.items() if v not in (None, '', {}, [])}


def outline(q):
    """How a query is composed: one line per step, `id = verb(slot<-source)`, sweeps and switches marked.
    This is what an agent copies from when it composes a near-miss request out of the same verbs."""
    lines = []

    def walk(steps, indent):
        for step in steps:
            pad = '  ' * indent
            if 'steps' in step:
                axes = ', '.join(f'{k} in {v}' for k, v in step.get('for_values', {}).items())
                lines.append(f"{pad}{step['id']}:" + (f" for {axes}" + (' (empty = off)' if indent else '') if axes else ''))
                walk(step['steps'], indent + 1)
                continue
            if 'include' in step:
                lines.append(f"{pad}{step['as']} = include {step['include']}")
                continue
            incoming = step.get('in', {})
            pairs = (incoming.items() if isinstance(incoming, dict) else ((None, v) for v in incoming))
            args = ', '.join((f'{k}<-{binding_text(v)}' if k and k != v else binding_text(v)) for k, v in pairs)
            verb = step.get('operator') or 'script ' + step['script']
            line = f"{pad}{step['id']} = {verb}({args})"
            if step.get('for_each'):
                line += f" each {step['for_each']}"
            if isinstance(step.get('when'), dict) and 'equals' in step['when']:
                line += f" [only while {step['when']['equals'][0]} is {step['when']['equals'][1]}]"
            elif isinstance(step.get('when'), dict):
                line += f" [switch {step['when']['not']}: non-empty = off]"
            elif step.get('when'):
                line += f" [switch {step['when']}: empty = off]"
            lines.append(line)

    walk(q['steps'], 0)
    return lines


def switches(q):
    """Step gates, sweeps, and declared switches implemented inside operators."""
    found = []

    def walk(steps):
        for step in steps:
            # _refs is a set: sorted, or a step under several switches lists them in hash order.
            found.extend(sorted(_refs(step.get('when', ''))))
            found.extend(sorted(_refs(step.get('for_values', {}))))
            walk(step.get('steps', []))

    walk(q['steps'])
    found.extend(name for name, spec in q.get('parameters', {}).items() if spec.get('switch'))
    return list(dict.fromkeys(found))


# The external set formats (importing.ADAPTERS) with the set types each takes, its default first.
FORMAT_TYPES = {a: adapter_types(a) for a in ADAPTERS}
def declaration_example(dataset, adapter):
    """A declaration of a user's file in format `adapter`, for run/compose(external_sets={name: declaration})."""
    if adapter in SIGNAL_ADAPTERS:
        return signal_declaration_example(adapter)
    return {'path': 'path to the file', 'type': FORMAT_TYPES[adapter][0], 'adapter': adapter,
            'declare': {'assembly': "the genome assembly the file's source states (GEO / ENCODE record, paper); "
                                    'optional: leave it out when the source does not say, and the import checks the '
                                    "coordinates against each candidate assembly's chromosome lengths and RefSeq TSSs",
                        'coordinate_system': 'as in the file',
                        'condition': 'condition the file comes from', 'cell': 'cell type', 'source': 'where the file is from',
                        'role': 'what it is used for here', 'factor': 'the factor a peak set measures (e.g. CTCF); optional',
                        **({'coordinate_system': '1-based closed'} if adapter == 'gene_gtf' else {})},
            # a headerless BED / BEDPE is recognised without options (importing.read_source)
            'options': {'attributes': ['expression_attribute']} if adapter == 'gene_gtf' else {}}


def registered_set(dataset, n):
    record = dataset.external_sets[n]
    return {'name': n, 'type': record.get('type', default_type(record['adapter'])), 'adapter': record['adapter'],
            'declare': record['declare'], 'select': {'external_sets': [n]}}


def named_page(lib, dataset, name):
    """describe(names=[name]) for a name that is not a template: a format, a registered external set, a keyword for the
    parameter sets, formats or measures, or a name the asset set registers (a measure, a parameter set); else one error."""
    from . import catalog
    if name in (kinds := catalog.input_kinds(lib)):
        return {key: value for key, value in kinds[name].items() if key != 'suffixes'}
    if name in FORMAT_TYPES:
        if name == 'gene_gtf':
            return {'name': name, 'kind': 'external set format', 'types': FORMAT_TYPES[name],
                    'columns': ['chrom', 'start', 'end', 'name', 'strand'],
                    'how': 'Declare the GTF or GFF3 in external_sets and select it by name in gene_table_sets '
                           'or gene_change_table_sets. Gzip is supported. The import subtracts one from start '
                           'and keeps end and strand. options.feature defaults to gene. options.id_attribute '
                           'defaults to gene_id. For a GFF3 with an ID field, use options.id_attribute=ID. '
                           'The ##gff-version 3 directive selects GFF3, or set options.format=gff3. '
                           'List value attributes with options.attributes and choose one with gene_value_column. '
                           'For a separate gene value table, import it as processed_table with options.key '
                           'set to the gene ID column, then use count_table_to_gene_table:methods, method '
                           'precomputed_values, to join it to this annotation.',
                    'declaration': declaration_example(dataset, name),
                    'registered': [n for n, r in dataset.external_sets.items() if r['adapter'] == name]}
        if name in FILE_ADAPTERS:
            return {'name': name, 'kind': 'external set format', 'types': FORMAT_TYPES[name], 'columns': [],
                    'how': 'Give one external_sets entry per BigWig, each with a distinct set name and all declaration fields below. '
                           'Put every set name needed for the comparison in the measure parameter listed under external_inputs '
                           '(for example, params={"signal_sets": ["track1", "track2"]}). '
                           'The file is read as it is, no options: the chromosome names and lengths come from its header '
                           '(renamed to the matrices\' spelling, the lengths compared with the candidate assemblies), and '
                           'the values are read per bin with pyBigWig in a registered image (mean over the covered bases).',
                    'declaration': declaration_example(dataset, name),
                    'registered': [n for n, r in dataset.external_sets.items() if r['adapter'] == name]}
        return {'name': name, 'kind': 'external set format', 'types': FORMAT_TYPES[name], 'columns': ADAPTERS[name][1],
                'how': 'declare a user\'s file in this format in the same run or compose call: external_sets={set name: '
                       'declaration}; then choose it by its set name in the parameter that takes sets of this type '
                       '(the find(question=...) page names it, e.g. anchor_sets=[name] for a loop set). '
                       'A headerless BED / BEDPE needs no options (coordinates first, then name, score, strand); '
                       'options.columns maps the standard column names to the file\'s (by column number in a headerless '
                       'file), options.header=true/false overrides the guess, options.require=[column...] keeps only rows '
                       'with a value in those columns. Coordinates are kept as they are.',
                'declaration': declaration_example(dataset, name),
                'registered': [n for n, r in dataset.external_sets.items() if r['adapter'] == name]}
    if name in dataset.external_sets:
        return {'kind': 'registered external set', **registered_set(dataset, name),
                'how': 'choose it by name in the parameter that takes sets of its type (no declaration needed)'}
    if name in ('formats', 'adapters'):
        return {'name': name, 'formats': [named_page(lib, dataset, a) for a in FORMAT_TYPES]}
    if name in ('preset', 'presets', 'parameter_sets'):
        sets = catalog.parameter_sets(lib)
        return {'name': name, 'parameter_sets': sets} if sets else {
            'name': name, 'parameter_sets': [], 'help': f'the asset set {lib.name} registers no parameter set'}
    if name == 'measures':
        if not catalog.composes(lib):
            return {'name': name, 'measures': '', 'help': f'the asset set {lib.name} composes no measures; run a template by name'}
        return {'name': name, 'measures': catalog.catalog(lib)}
    if name in catalog.set_names(lib):
        return catalog.name_page(lib, name)
    if name in getattr(lib, 'broken_operators', {}):
        raise ValueError(lib.broken_operators[name])
    raise ValueError(f'Unknown name {name!r}; describe(names=["catalog"]) lists the scientific questions. If the library '
                     'has nothing for it, you can compute it as your own step in this workspace: describe(names=["script"])')


def find_page(lib):
    """The find page the asset set registers (assetset.yaml `response: <file>.py:<function>`); a set without one is
    refused."""
    from .planning import get_response
    entry = lib.registered_response()
    if entry is None:
        raise ValueError(f'the asset set {lib.name} registers no find page: add `response: <file>.py:<function>` to its '
                         'assetset.yaml (the shipped set has tools/find_short.py:short_page)')
    return get_response(entry)


LISTS_UNCHANGED = ('Unchanged since the earlier find in this conversation: every question and measure as listed there. '
                   'describe(names=["lists"]) gives the same one-line lists again (catalog(kind=...) the full rows).')


def find(lib, dataset, store=None, question='', previous=None, shown=None):
    """find(question): the page the asset set registers, given the dataset's facts and this workspace's runs.

    shown: a dict the caller keeps for one conversation (the MCP server: one per process). The one-line lists are given
    in full on its first find and again whenever they differ from the last ones given (the library or this workspace's
    questions changed); otherwise one line says they are unchanged and how to get them again (decision F4, interaction
    11-19). The caller passes a copy and keeps it only once the reply has reached the agent (mcp_server.find). None:
    always in full."""
    from .catalog import presentation
    from .planning import plan_context
    respond = find_page(lib)
    context = plan_context(lib, dataset, previous, store, templates=False)
    module = listing_module(lib)

    def compact():
        lines = module.compact(lib, dataset)
        if shown is None:
            return lines
        key = hashlib.sha256('\n'.join(lines).encode()).hexdigest()
        if shown.get(dataset.name) == key:
            return [LISTS_UNCHANGED]
        shown[dataset.name] = key
        return lines
    # the set's list sizes, for a first page that says how large the library is (listing.sizes)
    tools = SimpleNamespace(lists=(lambda: module.sizes(lib, dataset)) if module is not None and hasattr(module, 'sizes') else None,
                            # every question and measure in one line each (listing.compact), for a page that shows them
                            compact=compact if module is not None and hasattr(module, 'compact') else None)
    if module is not None and hasattr(module, 'layered') and presentation() == 'layered':
        # presentation layered: library.tsv in the caller's folder (where the agent works and where the plan files go; the engine's
        # workspace is not reachable from there), and the measures of the quantities the request names (listing.layered)
        try:
            path = module.write_library(lib, dataset, Path.cwd())
        except OSError:
            path = module.write_library(lib, dataset, getattr(store, 'root', None))
        tools.layered = lambda: module.layered(lib, dataset, question, path)
    page = respond(question, context, tools)
    if lib.invalid_queries and isinstance(page.get('page'), str):
        page['page'] += '\n\n' + skipped_note(lib)
    return page


def skipped_note(lib):
    """The workspace templates left out of every list because their file is not valid (Library.invalid_queries)."""
    return ('Skipped (a file in this workspace that is not a valid template; fix or delete it): '
            + '; '.join(lib.invalid_queries.values()))


def reference_page(lib, dataset, name):
    """describe(names=[name]) for a name that is not a template's usage card or a measure."""
    if name:
        template = name.partition(':')[0]
        invalid = getattr(lib, 'invalid_queries', {})
        if template in invalid and template not in lib.queries:
            raise ValueError(invalid[template])
    if name and ':' in name:
        query, part = name.split(':', 1)
        if query in lib.operators and part == 'methods':
            return verb_methods(lib, query)
        if query not in lib.queries:
            raise ValueError(f'Unknown name {name!r}; describe(names=["catalog"]) lists the scientific questions. If the library '
                     'has nothing for it, you can compute it as your own step in this workspace: describe(names=["script"])')
        q = lib.queries[query]
        if part == 'outline':
            return {'name': name, 'outline': outline(q), 'switches': switches(q)}
        if part == 'include':
            return {'name': name, 'include': _include(q, query)}
        if part == 'delivers':
            return {'name': name, 'delivers': [delivers_line(item) for item in q.get('delivers') or []],
                    'outputs': {k: v['type'] for k, v in q['outputs'].items()}}
        raise ValueError(f'Unknown query section {name!r}; the sections are {query}:delivers, {query}:outline and {query}:include')
    if name == 'usage':
        # how to choose and the rules: a set with lists has its usage text (the first page's and the server
        # instructions' source); a set without them, the rules and flow the server instructions give it
        module = listing_module(lib)
        if module is not None:
            from .layered import usage_text
            return {'page': usage_text(module.usage() if hasattr(module, 'usage') else module.USAGE)}
        from .mcp_server import FLOW, RULES
        from .layered import flow_text
        return {"page": RULES + flow_text(FLOW)}
    if name in ('authoring', 'script'):
        pages = dict(part.split('\n', 1) for part in FORMAT.read_text().split('## ')[1:])
        page = {'name': name, 'help': pages[name].strip()}
        if name == 'authoring':
            page['files'] = (f'Saved queries are in {lib.root}/queries/<name>/query.yaml; describe(names=[name]) returns their usage card. '
                             'Write new query files and scripts in the workspace (script paths relative to the query file); once run succeeds, the engine saves '
                             'them into the writable layer of this workspace, visible to the next find and runnable by name. Do not write the asset library by hand.')
        if name == 'script' and (lib.root / 'operators/_common.py').is_file():
            common = importlib.import_module(lib.package + '.operators._common')
            page['helpers'] = [f'{n}{inspect.signature(f)}' for n, f in vars(common).items()
                               if inspect.isfunction(f) and f.__module__ == common.__name__ and not n.startswith('_')]
        return page
    from . import catalog
    shared = [kind for kind, table in (('operator', lib.operators), ('type', lib.types)) if name in table]
    if shared and name in catalog.set_names(lib):
        # a measure that shares its name with an operator or a type: the measure page, the other pages beside it
        # (coverage wave Q05, 11-21: describe of decay_curve and decay_ratio gave the type and the operator page, so the
        # agent never saw the measure, nor its per-sample derivative peak)
        page = catalog.name_page(lib, name)
        page['same_name'] = [{'kind': 'operator', **verb_usage(lib, name)} if kind == 'operator'
                             else {'kind': 'type', 'name': name, **lib.types[name]} for kind in shared]
        return page
    if name in lib.operators:
        return verb_usage(lib, name)
    if name in lib.types:
        return {'name': name, **lib.types[name]}
    if name in dataset.conditions:
        members = dataset.members(name)
        facts = dataset.other_facts(members)
        return {'condition': name, **dataset.conditions[name], 'samples': members,
                **({'other_registered_facts': facts} if facts else {})}
    if name == 'external_sets':
        return {'name': name,
                'help': ('Declare an unregistered file in run(query=name or flow=file, external_sets={set name: declaration}); the engine imports it read-only '
                         'and registers it in the current dataset workspace, then select.external_sets picks it by set name, and later runs need not declare it again. '
                         'Headerless BED and BEDPE need no options: when columns 2 and 3 of the first line are integers the file is read without a header, the '
                         'coordinates are the first columns, then name, score, strand by the BED convention, and further columns are kept as they are '
                         '(e.g. a gene BED6 line chr1 11873 14409 DDX11L1 0 + can be declared as is). Another column order is matched by column number with '
                         'options.columns, e.g. {"chrom": 0, "start": 1, "end": 2} (column numbers from 0); with a header, options.columns is {standard column '
                         'name: column name in the file}; options.header=true/false forces a header or none. options.require=[column ...] imports only rows '
                         'where all these columns have a value (e.g. padj of a DESeq2 result table, empty for genes not tested); the original file is not '
                         'changed. Coordinates keep their original values. '
                         'An earlier run\'s object in this workspace (its loops, boundaries, a track) is declared the same way by reference, not by '
                         'path: external_sets={set name: {"object": "<object id>"}} (or {"hash": "sha256:..."}, or {"run": "<run id>", "output": '
                         '"<output name, step id or step.output>"}); the name then stands for that object wherever a set name goes, in this call only; '
                         'the object is checked against its content hash and the receipt names the run that made it. '
                         'For run or compose, provide={input: "my_set"} binds a registered set or one declared in that call. '
                         'The same slot also accepts an object ID, an earlier-object reference as above, or a list of these forms.'),
                'declaration': declaration_example(dataset, 'loop_bedpe'),
                'signal_declaration': declaration_example(dataset, 'signal_bigwig'),
                'signal_help': 'Use one entry per file, including each track in a series needed for the comparison. '
                               'Select their set names with the measure parameter shown under external_inputs.',
                'adapters': {a: types for a, types in FORMAT_TYPES.items()},
                'external_sets': [registered_set(dataset, n) for n in dataset.external_sets]}
    if name == 'operators':
        pages = dict(part.split('\n', 1) for part in FORMAT.read_text().split('## ')[1:])
        return {'name': name, 'help': pages['operators'].strip(), 'operators': [{'name': n, 'io': ' + '.join(type_text(v['type']) for v in op.spec['inputs'].values()) + ' → ' +
                           ' + '.join(v['type'] for v in op.spec['outputs'].values())} for n, op in lib.operators.items()]}
    if name == 'catalog':
        raise ValueError(f'the asset set {lib.name} has no lists (assetset.yaml listing:); describe(names=[template name]) '
                         'gives one template')
    return named_page(lib, dataset, name)


def listing_module(lib):
    """The asset set's list pages (assetset.yaml `listing:`), or None for a set without them."""
    from .library import module_at
    path = lib.manifest.get('listing')
    return module_at(lib.root / path) if path else None


def listing(lib, dataset, kind, family=None, needs=None, verdict=None, keywords=None):
    """catalog(kind=...): the set's list of measures or questions (its listing module); ValueError for a set without
    one, or for an unknown kind, family or verdict."""
    module = listing_module(lib)
    if module is None:
        raise ValueError(f'the asset set {lib.name} has no lists; describe(names=["catalog"]) gives its questions')
    text = module.listing(lib, dataset, kind, family=family, needs=needs, verdict=verdict, keywords=keywords)
    if kind == 'questions' and lib.invalid_queries:
        text += '\n\n' + skipped_note(lib)
    if kind == 'measures' and family is None and not (needs or verdict or keywords):
        from .candidate_measures import catalog_lines
        local = catalog_lines(lib)
        text = text + '\n\n' + local if local else text
    return text


def measure_candidates(lib, dataset, words):
    """[{measure, missing: [what this dataset lacks for it]}], the best match first: the set's own search of the
    catalog (listing.search) for the words of one part; None when the set's listing module has no such search (the
    coverage then says so)."""
    module = listing_module(lib)
    if module is None or not hasattr(module, 'search'):
        return None
    return [{'measure': name, 'missing': list(missing or [])} for name, missing in module.search(lib, dataset, words)]


def describe(lib, dataset, name, store=None):
    """The page of one registered name, or of each name of a list (MCP describe): a template's usage card, a section of it (template:outline, :include), a measure, operator,
    type, condition, external set or format, parameter set, keyword (authoring, script, external_sets, operators,
    measures, preset, lists: the first page's one-line lists) or the whole question catalog ("catalog"). Any other name:
    one error naming "catalog"."""
    if store is not None and not isinstance(store, _PreflightStore):
        store = _PreflightStore(store)
    if isinstance(name, list):
        # each name on its own: an unknown name is refused beside the pages found, not instead of them (a batch of
        # eight lost seven good pages to one guessed name in the core-set B sessions, 11-19)
        pages, refused = [], []
        for item in name:
            try:
                pages.append(describe(lib, dataset, item, store))
            except ValueError as exc:
                refused.append(str(exc))
                pages.append({'name': item, 'refused': str(exc)})
        if not name:
            raise ValueError('names is empty: give one name or a list of names')
        if len(refused) == len(name):
            raise ValueError('; '.join(refused))
        return {'pages': pages}
    if name in lib.requests() and name not in lib.fragment_names:
        return usage_card(lib, dataset, name, store=store)
    from .candidate_measures import names, page
    if name in names(lib):
        return page(lib, name)
    module = listing_module(lib)
    if module is not None and name in ('catalog', 'measures'):
        # one source each: the lists of catalog(kind=...) (usage: find's name page, the same for every caller)
        return {'page': listing(lib, dataset, 'questions' if name == 'catalog' else 'measures')}
    if name == 'lists' and module is not None and hasattr(module, 'compact'):
        # the first page's one-line lists again, e.g. after a later find said they are unchanged (decision F4)
        return {'page': '\n'.join(module.compact(lib, dataset)).rstrip()}
    return reference_page(lib, dataset, name)
