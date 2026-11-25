"""The class behind L37: an operator that reads a converted .hic matrix must read the weight column the conversion names
(`juicer_kr_mult`, `juicer_scale_mult` under the stored-vector rule, `weight` under ICE), never a hard-coded `weight`, and
an operator that only writes or never reads a balanced column must say so, or the planner points its `weight` at a stored
vector's name (rebalance_matrix wrote its ICE into a column called juicer_kr_mult) or forces an ICE conversion for nothing.

The walk covers every operator of the shipped library (core, lab and the test set) and every method of an operator with
methods. Each reader of a matrix that does not read .hic natively falls in one of four classes:
  1. declares `conversion_normalization` (a fixed mode: it never reads a balanced column of the converted map);
  2. declares `conversion_weight_param` (the parameter that names the column, e.g. normalization);
  3. has a `weight` parameter (the planner points it at the carried column);
  4. is in NO_BALANCED_READ: it declares nothing and its code reads no balanced column.
Synthetic: reads the library's files only."""
import ast
import re

import pytest

from hicagent.conversion import _slot
from hicagent.planner import converters
from hicagent.value_expansion import slot_kinds
from tests.helpers.library import closure_set, shipped

LIB = shipped()
DECLARED = converters.edges(LIB)["hic_to_cooler"]

BALANCE_KEYWORDS = ('balance', 'clr_weight_name', 'weight', 'weight_name')
RAW = (False, None, 'NONE', 'raw')


def balanced_reads(code):
    """[(keyword, value node)] of every call argument of the code that asks for balanced values: balance=, clr_weight_name=,
    divisive weight names. A raw read (False, None) is not one; a docstring is not code."""
    found = []
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg in BALANCE_KEYWORDS and not (isinstance(kw.value, ast.Constant) and kw.value.value in RAW):
                    found.append((kw.arg, kw.value))
    return found


def hard_reads(code):
    """The balanced reads that name the default column or take cooler's default (True / 'weight'), which no plan can redirect."""
    return [(k, ast.unparse(v)) for k, v in balanced_reads(code)
            if isinstance(v, ast.Constant) and v.value in (True, 'weight')]


# Class 4: reads no balanced column of its own (it reads tables, sets, facts or raw counts).
NO_BALANCED_READ = {'compare_to_reference', 'count_features', 'match_loops', 'measure_summary', 'registered_boundary_set',
                    'registered_loop_set', 'replicate_difference', 'compartment_domain_changes', 'similarity_groups',
                    'replicate_merge_check', 'contact_fractions', 'library_batch_check', 'feature_recovery',
                    # 4b TADP: pairs samples from their facts; "no matrix is opened" (its inputs are the samples' matrices as handles)
                    'tadcompare_pair_design'}
# Members of the class not yet fixed: they call the shared operators with the default `weight` (expected, call_loops,
# loop_pileup, insulation on one sample's map, rebalance_matrix on a merged map), so on a converted .hic they ask for the ICE
# conversion and never use the stored vector. Each needs a `weight` parameter that its single-sample maps read and that the
# merged maps do not (the shape condition_region_maps now has); a package of its own with an R2 of a loop and a boundary panel.
KNOWN_OPEN = {
    'condition_boundaries': 'single-sample maps go to insulation with the default weight; pooled maps are ICE',
    'condition_merged_loops': 'expected, call_loops and loop_pileup read the default weight on single-sample and merged maps',
}
# Declares a fixed mode but reads the column its bound expected table names (settings.weight_column), never one of its own.
TABLE_NAMED = {'measure_domains': 'juicer'}
# Writes a weight column (its `weight` parameter is the column it writes, not one it reads).
WRITES_WEIGHT = ('rebalance_matrix', 'split_half')
# Reads the default column on purpose, for maps it made itself: counts merged or drawn and rebalanced into `weight`, so no
# stored vector exists on them. The single-sample maps it reads under the column the plan names (test_region_maps_converted).
READS_ICE_ON_PURPOSE = {'condition_region_maps': 'merged and drawn maps carry only the ICE weight they were rebalanced into'}


def variants():
    for name, op in sorted(LIB.operators.items()):
        base = op.spec
        methods = base.get('methods') or {}
        if methods:
            for method in methods:
                yield name, method, op.for_params({base.get('method_param', 'method'): method}).spec
        else:
            yield name, None, base


def reads_matrix(spec):
    slots = [s for s, d in spec.get('inputs', {}).items() if 'matrix' in slot_kinds(_slot(d)['type'])]
    return bool(slots) and 'juicer_hic' not in (spec.get('matrix_formats') or [])


def source(spec):
    """The code an operator runs: the units of each file its closure reaches (a whole file when the closure takes it whole)."""
    if not spec.get('impl'):
        return ''
    from hicagent.library.closure import WHOLE
    closure = closure_set(LIB.root / 'operators').operator(spec['impl'].partition(':')[0], spec.get('sources') or [])
    units = {}
    for file, unit, _ in closure.parts:
        units.setdefault(file, set()).add(unit)
    out = []
    for file, wanted in sorted(units.items()):
        path = LIB.root / 'operators' / file
        if not file.endswith('.py') or not path.is_file():
            continue
        text = path.read_text()
        if WHOLE in wanted:
            out.append(text)
            continue
        for node in ast.parse(text).body:
            named = {node.name} if hasattr(node, 'name') else {t.id for t in getattr(node, 'targets', []) if hasattr(t, 'id')}
            if named & wanted or '<module>' in wanted and not named:
                out.append(ast.get_source_segment(text, node) or '')
    return '\n'.join(out)


READERS = [(n, m, s) for n, m, s in variants() if reads_matrix(s)]


def test_the_walk_finds_the_readers_it_should():
    names = {n for n, _, _ in READERS}
    assert {'saddle', 'expected', 'condition_region_maps', 'rebalance_matrix', 'split_half', 'measure_domains'} <= names
    assert 'hic_to_cooler' not in names and 'reference_drf' not in names     # the converter, and a reader of .hic itself


@pytest.mark.parametrize(('name', 'method', 'spec'), READERS, ids=[f"{n}{':' + m if m else ''}" for n, m, _ in READERS])
def test_every_reader_of_a_matrix_is_in_one_of_the_four_classes(name, method, spec):
    declares = 'conversion_normalization' in spec or 'conversion_weight_param' in spec
    has_weight = 'weight' in (spec.get('params') or {})
    if declares or has_weight:
        assert name not in NO_BALANCED_READ, f'{name} is declared a class-4 operator but declares a weight or a mode: remove it from the list'
        return
    assert name in NO_BALANCED_READ or name in KNOWN_OPEN, (
        f'{name} reads a matrix and declares neither conversion_normalization, conversion_weight_param nor a weight parameter: '
        'the planner converts its input with ICE. Give it a weight parameter that its code reads, or conversion_normalization')
    reached = source(spec)
    if name in NO_BALANCED_READ:
        assert not balanced_reads(reached), f'{name} is in NO_BALANCED_READ but its code reads a balanced column'
    else:
        assert balanced_reads(reached), f'{name} is in KNOWN_OPEN but reads none: remove it'


@pytest.mark.parametrize(('name', 'method', 'spec'), READERS, ids=[f"{n}{':' + m if m else ''}" for n, m, _ in READERS])
def test_no_reader_reads_the_default_weight_column_by_name(name, method, spec):
    if name in KNOWN_OPEN:
        pytest.skip(KNOWN_OPEN[name])
    if name in READS_ICE_ON_PURPOSE:
        assert 'conversion_weight_param' in spec, f'{name} reads ICE on purpose and must name the column it reads otherwise'
        return
    assert not hard_reads(source(spec)), (
        f'{name} reads the default weight by name {hard_reads(source(spec))}: take the column from its weight parameter')


@pytest.mark.parametrize(('name', 'method', 'spec'), [r for r in READERS if 'conversion_normalization' in r[2]],
                         ids=lambda v: v if isinstance(v, str) else None)
def test_a_declared_fixed_mode_is_not_padding(name, method, spec):
    """A reader that fixes its mode reads no balanced column of its own (raw counts, tables or facts), unless it takes the
    column from a table it is bound to (TABLE_NAMED)."""
    mode = spec['conversion_normalization']
    assert mode in DECLARED['order'], f'{name}: {mode!r} is not a mode of the converter {DECLARED["order"]}'
    if name in TABLE_NAMED:
        assert mode == TABLE_NAMED[name]
        return
    if name in WRITES_WEIGHT:     # its `weight` keyword names the column it writes
        return
    assert not balanced_reads(source(spec)), f'{name} fixes mode {mode!r} but its code reads a balanced column'


@pytest.mark.parametrize(('name', 'method', 'spec'), [r for r in READERS if 'conversion_weight_param' in r[2]],
                         ids=lambda v: v if isinstance(v, str) else None)
def test_a_declared_weight_parameter_exists_and_defaults_to_a_carried_or_ice_column(name, method, spec):
    param = spec['conversion_weight_param']
    assert param in spec['params'], f'{name}: conversion_weight_param names {param!r}, which it has not'
    default = spec['params'][param].get('default')
    assert default in ('weight', 'NONE', 'raw', False, None) or default in DECLARED['carries']['juicer'], (name, default)


@pytest.mark.parametrize('name', WRITES_WEIGHT)
def test_an_operator_that_writes_a_weight_column_does_not_have_it_redirected_to_a_stored_vector(name):
    spec = LIB.operators[name].spec
    assert spec.get('conversion_normalization') == 'raw', (
        f'{name} has a `weight` parameter that names the column it writes; without conversion_normalization the plan sets it '
        'to the carried column of a stored vector and the matrix it writes carries that name')
    assert converters._weight_param(spec) == (None, None)


def test_every_operator_that_records_a_weight_fact_is_one_of_the_writers():
    """A new operator that writes a weight column in its own file joins WRITES_WEIGHT (and declares its mode) or this fails."""
    wrote = set()
    for name, _, spec in READERS:
        impl = LIB.root / 'operators' / (spec.get('impl') or '').partition(':')[0]
        if impl.is_file() and re.search(r"facts\[['\"]weights['\"]\]\s*=|facts\.update\([^)]*weights=\{['\"a-z]|\bweights=\{[^}]", impl.read_text()):
            wrote.add(name)
    assert wrote <= set(WRITES_WEIGHT) | set(KNOWN_OPEN), wrote


# ---- the balance column is never narrowed to `weight` (the contact_von_neumann_entropy sweep regression) -------------------
# On a converted .hic the plan points the reader's weight parameter at the stored vector the conversion carries
# (juicer_kr_mult, juicer_scale_mult). A `choices` list on that parameter that does not hold those columns turns the plan
# into "unsupported parameter value ... values allowed: ['weight']", on a map that was clean under ICE.
STORED = sorted(DECLARED['stored_columns'].values())


def weight_params():
    """[(operator[:method], parameter, declaration)] of every parameter that names a balancing column: the reader's weight
    parameter (`weight`, or `conversion_weight_param`) and any other parameter whose name says weight/normalization."""
    found = []
    for name, method, spec in variants():
        wname, _ = converters._weight_param(spec)
        for pname, decl in sorted((spec.get('params') or {}).items()):
            if isinstance(decl, dict) and (pname == wname or pname == 'weight'):
                found.append((f"{name}{':' + method if method else ''}", pname, decl))
    return found


def test_the_walk_finds_the_weight_parameters_it_should():
    names = {n.partition(':')[0] for n, _, _ in weight_params()}
    assert {'expected', 'saddle', 'insulation', 'contact_von_neumann_entropy', 'rebalance_matrix'} <= names


def test_no_weight_parameter_a_converted_map_can_reach_restricts_its_choices_to_exclude_a_stored_vector():
    """Lists what it finds: a reader whose weight parameter has `choices` that lack a stored-vector column (the plan sets
    it to one), or `choices: [weight]` on any operator parameter named weight."""
    narrowed = {}
    for label, pname, decl in weight_params():
        choices = decl.get('choices')
        if choices is None:
            continue
        reader = label.partition(':')[0] in {n for n, _, _ in READERS} and label.partition(':')[0] not in WRITES_WEIGHT
        if (reader and not set(STORED) <= set(choices)) or list(choices) == ['weight']:
            narrowed[f'{label}.{pname}'] = choices
    assert not narrowed, ('a weight parameter restricts the balancing column that the plan points at the stored vector of a '
                          f'converted .hic ({STORED}); drop `choices` (or list the stored columns): {narrowed}')


def test_a_measure_alternative_for_a_weight_parameter_is_a_value_the_operator_accepts():
    """`alternatives: [{value: juicer_kr_mult}]` on a locked weight names a column the operator must accept."""
    import yaml
    bad = []
    for path in sorted((LIB.root / 'measures').glob('*.yaml')) if (LIB.root / 'measures').is_dir() else []:
        doc = yaml.safe_load(path.read_text()) or {}
        for key, entry in (doc.get('parameters') or {}).items():
            op, _, pname = key.partition('.')
            decl = ((LIB.operators.get(op).spec.get('params') or {}).get(pname)) if op in LIB.operators and pname == 'weight' else None
            if not isinstance(decl, dict) or not decl.get('choices') or not isinstance(entry, dict):
                continue
            values = [entry.get('default'), *(a.get('value') for a in entry.get('alternatives') or [] if isinstance(a, dict))]
            bad += [(path.stem, key, v) for v in values if v is not None and v not in decl['choices']]
    assert not bad, bad

