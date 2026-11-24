"""4b lane E4 class check (COMMON-RULES "Class rule"): a quantity whose default value carries a source in
vocabulary/concepts/<name>.yaml is declared in one place and referenced, never re-typed as a conflicting or
unreferenced literal across fragments and operators, and no fragment parameter keeps `basis: placeholder`.

Also covers retro Q12-L33: the rebalance_samples remedy uses the sourced `max_iters` cap (2000) via
rebalance_matrix's default, and `converged` stays False with a data note if balancing still fails to converge.
"""
import cooler
import numpy as np
import pandas as pd
import pytest
import yaml

from hicagent.planner import converters, rules
from tests.helpers.engine import toy_workspace
from tests.helpers.library import context, defaults, matrix_input, operator_module, shipped
from tests.helpers.library_tree import REPO

# Known intentional overrides where a specific measure/operator differs from the concept's default with a stated reason
# (each entry is (rel_path, param_name): reason). Empty since NL-3c retired the native segment-calling route (segment_calling is gone).
KNOWN_VALUE_EXCEPTIONS = {}

# Known non-E4 files that still hardcode a concept's literal in Python/YAML (owned by other lanes; reported to lead).
KNOWN_PYTHON_LITERALS = {
    'sets/core/operators/condition_boundaries.py': 'owned by lane E2 (max_iters=2000 now redundant with rebalance_matrix default)',
    'sets/core/operators/condition_merged_loops.py': 'owned by lane E2 (max_iters=2000 now redundant with rebalance_matrix default)',
}


def _sourced_concepts():
    """{concept_name: (default_value, rel_path)} for every vocabulary concept with both `defaults.default` and `source`."""
    out = {}
    for set_dir in sorted((REPO / 'sets').iterdir()):
        folder = set_dir / 'vocabulary' / 'concepts'
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob('*.yaml')):
            doc = yaml.safe_load(path.read_text()) or {}
            defaults_block = doc.get('defaults') or {}
            if 'default' in defaults_block and doc.get('source'):
                out[doc['name']] = (defaults_block['default'], path.relative_to(REPO).as_posix())
    return out


def test_every_single_sourced_concept_is_referenced_not_duplicated_in_fragments_and_agrees_with_operators():
    concepts = _sourced_concepts()
    assert 'max_iters' in concepts and concepts['max_iters'][0] == 2000
    assert 'segment_calling' not in concepts      # retired with the native route (NL-3c 2): the DRF segments have one route

    duplicated_in_fragments = []
    mismatched_operators = []
    mismatched_measures = []
    placeholders = []

    for set_dir in sorted((REPO / 'sets').iterdir()):
        if not set_dir.is_dir():
            continue
        # 1. Fragments: must not duplicate a literal default for a single-sourced concept, and no `basis: placeholder`.
        for fpath in sorted(set_dir.glob('fragments/*/fragment.yaml')):
            rel = fpath.relative_to(REPO).as_posix()
            doc = yaml.safe_load(fpath.read_text()) or {}
            for pname, spec in (doc.get('parameters') or {}).items():
                if not isinstance(spec, dict):
                    continue
                if str(spec.get('basis') or '').strip().lower() == 'placeholder':
                    placeholders.append((rel, pname))
                if pname in concepts and 'default' in spec and (rel, pname) not in KNOWN_VALUE_EXCEPTIONS:
                    # Switches whose default is [] (e.g. class_trans) or empty opt-in lists in fragments may still declare
                    # default_from: concept:<name> or match; flag any non-empty scalar literal duplicated across fragments.
                    expected, src = concepts[pname]
                    if not isinstance(expected, list) and not isinstance(expected, dict):
                        duplicated_in_fragments.append((rel, pname, spec['default'], f'use default_from: concept:{pname} ({src})'))
            # Step literals: a step should not hardcode a sourced concept's default if the operator already defaults to it.
            for step in doc.get('steps') or []:
                if not isinstance(step, dict) or 'operator' not in step:
                    continue
                op_name = step['operator']
                for pname, val in (step.get('params') or {}).items():
                    if pname in concepts and not (isinstance(val, str) and val.startswith('$')):
                        expected, src = concepts[pname]
                        if val == expected and not isinstance(expected, (list, dict)):
                            duplicated_in_fragments.append((rel, f"step:{step.get('id')}.{pname}", val,
                                                            f'drop literal; operator {op_name} already inherits {src}'))

        # 2. Operators: any operator param sharing a single-sourced concept's name must agree with the concept's value.
        for opath in sorted(set_dir.glob('operators/*.yaml')):
            rel = opath.relative_to(REPO).as_posix()
            doc = yaml.safe_load(opath.read_text()) or {}
            for oname, ospec in (doc.get('operators') or {}).items():
                if not isinstance(ospec, dict):
                    continue
                for pname, pspec in (ospec.get('params') or {}).items():
                    if pname in concepts and isinstance(pspec, dict) and 'default' in pspec:
                        expected, src = concepts[pname]
                        if pspec['default'] != expected and (rel, pname) not in KNOWN_VALUE_EXCEPTIONS:
                            mismatched_operators.append((rel, f'{oname}.{pname}', pspec['default'], expected, src))

        # 3. Measures: any measure param sharing a single-sourced concept's name must agree unless explicitly listed.
        for mpath in sorted(set_dir.glob('measures/*.yaml')):
            rel = mpath.relative_to(REPO).as_posix()
            doc = yaml.safe_load(mpath.read_text()) or {}
            for pname, pspec in (doc.get('parameters') or {}).items():
                if pname in concepts and isinstance(pspec, dict) and 'default' in pspec:
                    expected, src = concepts[pname]
                    if pspec['default'] != expected and (rel, pname) not in KNOWN_VALUE_EXCEPTIONS:
                        mismatched_measures.append((rel, pname, pspec['default'], expected, src))

    assert not placeholders, f'fragment parameters with basis: placeholder: {placeholders}'
    assert not duplicated_in_fragments, f'fragments duplicating single-sourced defaults: {duplicated_in_fragments}'
    assert not mismatched_operators, f'operators disagreeing with single-sourced concept defaults: {mismatched_operators}'
    assert not mismatched_measures, f'measures disagreeing with single-sourced concept defaults: {mismatched_measures}'


def test_concept_default_rule_resolves_sourced_defaults_and_rejects_unsourced():
    lib = shipped()
    call = lambda name: rules.table(lib)['concept']['fn']([name], dict(params={}, inputs={}, library=lib))
    got = call('max_iters')
    assert got['value'] == 2000 and got['objects'] == ['vocabulary/concepts/max_iters.yaml']
    with pytest.raises(KeyError, match='declares no defaults.default'):
        call('segment_calling')      # a retired concept declares nothing
    with pytest.raises(KeyError, match='declares no defaults.default'):
        call('no_such_concept')


def test_q12_l33_rebalance_remedy_uses_sourced_max_iters_and_keeps_converged_false_on_failure(tmp_path):
    """Retro Q12-L33: the rebalance_samples remedy inherits rebalance_matrix's sourced max_iters (2000) without
    duplicating the literal in planner/converters.py; when balancing still fails to converge, converged stays False
    and the data note names the iteration count."""
    lib = shipped()
    assert lib.operators['rebalance_matrix'].spec['params']['max_iters']['default'] == 2000

    # 1. Triggered rebalance step inserted by rebalance_samples inherits max_iters=2000 via rebalance_matrix defaults.
    steps = [{'id': 's1', 'operator': 'contact_decay', 'in': {'matrix': 'matrices'}, 'for_each': 'matrices', 'params': {}}]
    inserted_steps, _ = converters.insert_triggered(lib, steps, {'matrices': ['m1']}, ['m1'], {'s1'})
    rebal = next(s for s in inserted_steps if s.get('inserted') == 'rebalance')
    assert rebal['operator'] == 'rebalance_matrix'
    eff_max_iters = rebal['params'].get('max_iters', lib.operators['rebalance_matrix'].spec['params']['max_iters']['default'])
    assert eff_max_iters == 2000

    # 2. If balancing still does not converge (impossible tol), converged stays False and data_notes says so.
    path = tmp_path / 'unconv.cool'
    bins = pd.DataFrame([('chr1', i * 100_000, (i + 1) * 100_000) for i in range(25)], columns=['chrom', 'start', 'end'])
    pairs = [(i, j, 5 + (i * 7 + j * 3) % 13) for i in range(25) for j in range(i, 25)]
    cooler.create_cooler(str(path), bins, pd.DataFrame(pairs, columns=['bin1_id', 'bin2_id', 'count']), ordered=True)
    mat = matrix_input(path, sample='culture_synth', internal=False)
    res = operator_module('rebalance_matrix').run(
        context(tmp_path, 'rebal'), {'matrix': [mat]},
        defaults(lib, 'rebalance_matrix', cis_only=False, tol=1e-30, max_iters=5))
    assert res.facts['matrix']['weights']['weight']['converged'] is False
    assert any('balance did not converge after 5 iterations' in n for n in res.stats.get('data_notes') or [])
