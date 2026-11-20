"""The six shipped queries as end-to-end cases on synthetic data: one question, the parameters a caller gives and
the files it declares, for each query of the shipped library (assets/sets/lab/queries).

Shared by the scripted MCP suite here (tests/e2e/test_six_queries_mcp.py) and by the agent-driven suite of the
private integration repository, which imports `prepare` and `QUESTIONS` so both suites run the same cases.
Cases evolve with the engine; every change and its reason goes into the e2e case log (CASES.md of the e2e run
directory). Adapted from the MCP-runtime acceptance inputs (synthetic-v2).

The registry extends the synthetic `toy` dataset (tests/helpers/synthetic.py) with copies of its maps standing for
more named roles (Recovery, FactorB, FactorC, a merged Anchor map). The copies carry no biological claim; they let
every query compile with its full set of sides.
"""
import copy
import shutil
from pathlib import Path

import yaml

from hicagent.schema import sha256_file
from tests.helpers.synthetic import synthetic_registry

QUESTIONS = {
    'boundary-multifactor-enrichment': 'Which fixed boundaries change under loader, cohesin and architectural factor '
                                       'perturbations, and how are their classes annotated?',
    'compartment-stratified-domains': 'How do fixed domain contacts and processed signals change within reference '
                                      'compartment classes?',
    'reference-drf-segments': 'Which reference-relative DRF segments differ between treatment and control, and how '
                              'do they relate to compartment transitions?',
    'structure-change-recovery': 'How do boundaries, loops, compartments and contact decay change under treatment '
                                 'and recover after washout?',
    'time-course-endpoints': 'When do changes in loops, compartments, boundaries and contact decay begin across an '
                             'ordered time course, and do they plateau?',
    'treatment-factor-comparison': 'How do different treatment factors change loops, compartments, boundaries and '
                                   'contact decay?',
}
QUERIES = tuple(QUESTIONS)

# (new sample, its condition, the toy sample whose map it copies)
EXTRA_SAMPLES = [('R1', 'Recovery', 'C1'), ('R2', 'Recovery', 'C2'), ('F1', 'FactorB', 'T1'), ('F2', 'FactorB', 'T2'),
                 ('G1', 'FactorC', 'T1'), ('G2', 'FactorC', 'T2'), ('Anchor', 'Anchor', 'C1')]
CHROMS = (('chrA', 20), ('chrB', 16))   # name, length in Mb of the synthetic assembly synth1


def declaration(path, adapter, type_, condition, role, **more):
    return dict(path=str(path), adapter=adapter, type=type_,
                declare=dict(assembly='synth1', coordinate_system='0-based-half-open', condition=condition,
                             cell='synthetic', source='e2e synthetic fixture', role=role, **more))


def external_sets(root):
    """Fixed 1 Mb domains and four processed signal tracks, written under root (deterministic content)."""
    domains = root / 'domains.bed'
    domains.write_text(''.join(f'{c}\t{s}\t{s + 1000000}\n' for c, n in CHROMS
                               for s in range(1000000, (n - 2) * 1000000, 1000000)))
    sets = {'domains': declaration(domains, 'boundary_table', 'tad_set', 'Control', 'fixed domains')}
    for i, (sample, condition) in enumerate([('chip-C1', 'Control'), ('chip-C2', 'Control'),
                                             ('chip-T1', 'Treatment'), ('chip-T2', 'Treatment')]):
        path = root / f'{sample}.bedgraph'
        path.write_text(''.join(f'{c}\t{s}\t{s + 50000}\t{1 + i * .2 + (s // 50000) % 7 * .1:.6g}\n'
                                for c, n in CHROMS for s in range(0, n * 1000000, 50000)))
        sets[sample] = declaration(path, 'signal_bedgraph', 'signal_track', condition, 'processed signal',
                                   sample=sample, signal_unit='synthetic units', signal_normalization='none')
    return sets


def params():
    common = {'reference_condition': 'Control', 'conditions': ['Treatment'], 'chroms': ['chrA', 'chrB']}
    binned = dict(common, bin_size=50000)
    return {
        'boundary-multifactor-enrichment': dict(binned, conditions=['Treatment', 'FactorB', 'FactorC'],
                                                factor_groups={'loader': ['Treatment'], 'cohesin': ['FactorB'],
                                                               'architectural': ['FactorC']},
                                                exclude_samples=['T2', 'F2', 'G2'], random_draws=10),
        'compartment-stratified-domains': dict(binned, fixed_tad_sets=['domains'],
                                               signal_sets=['chip-C1', 'chip-C2', 'chip-T1', 'chip-T2']),
        'reference-drf-segments': dict(binned, reference_samples=['Anchor'],
                                       independent_units={s: s for s in ['C1', 'C2', 'T1', 'T2']},
                                       interval_samples=['C1', 'C2', 'T1', 'T2']),
        'structure-change-recovery': dict(common, conditions=['Treatment', 'Recovery'], treated_condition='Treatment',
                                          recovery_condition='Recovery', registered_positions=['enabled']),
        'time-course-endpoints': dict(common, conditions=['Treatment', 'Recovery'],
                                      condition_order=['Treatment', 'Recovery'], registered_positions=['enabled']),
        'treatment-factor-comparison': dict(common, conditions=['Treatment', 'FactorB'],
                                            condition_order=['Treatment', 'FactorB'], registered_positions=['enabled']),
    }


def prepare(root):
    """Write the registry and the declared files under root; return (registry dir, {query: case}).

    A case is dict(query, question, params, external_sets): what explain/run take besides the request id."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    registry = synthetic_registry(root)
    path = registry / 'toy.yaml'
    raw = yaml.safe_load(path.read_text())
    for name, condition, source in EXTRA_SAMPLES:
        record = copy.deepcopy(raw['samples'][source])
        record['condition'] = condition
        target = root / f'{name}.mcool'
        shutil.copyfile(record['files']['mcool']['path'], target)
        stat = target.stat()
        record['files']['mcool'].update(path=str(target), size=stat.st_size, mtime_ns=stat.st_mtime_ns,
                                        sha256=sha256_file(target))
        raw['samples'][name] = record
        raw['conditions'][condition] = {'aliases': []}
    raw['defaults']['chroms'] = [c for c, _ in CHROMS]
    path.write_text(yaml.safe_dump(raw))
    declared = external_sets(root)
    cases = {}
    for query, values in params().items():
        cases[query] = dict(query=query, question=QUESTIONS[query], params=values,
                            external_sets=declared if query == 'compartment-stratified-domains' else None)
    return registry, cases
