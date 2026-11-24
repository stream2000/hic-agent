"""F1 item 3 (Q12 If r2): a column selector of an operator names a column by header or by 1-based position (a number or a string of
digits), blank header included. `count_matrix_deseq2.R` refused gene_id_column="2" on a column whose header is blank.

Tests: `column_of` itself, one operator beside deseq2 (class_comparison) on a synthetic table, and the DESeq2 script's selector
(on the registered image when HICAGENT_DESEQ2_SIF is set, as test_min_n_class does). Lint over the core set: every column-selector
parameter, found by its name (`*_column`, `*_col`, `column`) in an operator or a fragment, says in its text that it takes a position,
and every operator parameter named so reads its selector through `column_of`."""
import json
import os
import re
import subprocess
from pathlib import Path

import pandas as pd
import pytest
import yaml

from hicagent.schema import StepContext, StepInput
from tests.helpers.library import operator_module
from tests.helpers.library_tree import REPO

CORE = REPO / 'sets' / 'core'
SELECTOR = re.compile(r'^(?:[a-z0-9_]*_column|[a-z0-9_]*_col|column)$')
SAID = 'A header name, or the position counting from 1 (a number or digits); a column with a blank header is reached by its position'


def test_a_selector_is_a_header_or_a_one_based_position_given_as_a_number_or_digits():
    column_of = operator_module('_columns').column_of
    columns = ['gene_id', '', 'ctl', '3']
    assert column_of(columns, 'ctl') == 'ctl'
    assert column_of(columns, 2) == '' and column_of(columns, '2') == '' and column_of(columns, ' 2 ') == ''   # a blank header: by position
    assert column_of(columns, '3') == '3'                  # a header equal to the selector as written is the name
    assert column_of(columns, 1) == 'gene_id' and column_of(columns, 4) == '3'
    assert column_of(columns, 'missing') == 'missing'       # not a header, not a position: the caller's own message
    for beyond in (0, 5, '9'):
        with pytest.raises(ValueError, match='outside the table'):
            column_of(columns, beyond)


def test_class_comparison_takes_its_columns_by_position_with_a_blank_header(tmp_path):
    frame = pd.DataFrame({'feature_id': [f'o{i}' for i in range(12)], '': ['a' if i % 2 else 'b' for i in range(12)], 'level': [float(i) for i in range(12)]})
    path = tmp_path / 'table.parquet'
    frame.to_parquet(path)
    params = dict(class_column='2', value_column=3, class_sign=False, classes=['a', 'b'], by=[], class_pairs=[], value_name='v',
                  one_vs_rest=False, result_key='t')
    out = operator_module('class_comparison').run(StepContext(tmp_path / 'staging', tmp_path, 1, {}, 'test'),
                                                  {'table': [StepInput('met-t', 'metric_table', path, None, {})]}, params)
    table = pd.read_parquet(out.files['comparison'])
    assert len(table) == 1 and table.class_a.iloc[0] == 'a' and table.n_a.iloc[0] == 6 and table.n_b.iloc[0] == 6
    by_name = operator_module('class_comparison').run(StepContext(tmp_path / 'staging2', tmp_path, 1, {}, 'test'),
                                                      {'table': [StepInput('met-t', 'metric_table', path, None, {})]},
                                                      dict(params, class_column='', value_column='level'))
    assert pd.read_parquet(by_name.files['comparison']).equals(table)


@pytest.mark.skipif(not os.environ.get('HICAGENT_DESEQ2_SIF') or not Path('/usr/bin/apptainer').exists(),
                    reason='needs the registered DESeq2 image (HICAGENT_DESEQ2_SIF) and apptainer')
@pytest.mark.parametrize('selector', ['2', 2, 'gene'])
def test_deseq2_reads_the_gene_id_column_by_position_when_its_header_is_blank(tmp_path, selector):
    header = 'gene' if selector == 'gene' else ''
    import numpy as np
    rng = np.random.default_rng(1)
    rows = [f'x{i}\tG{i}\t' + '\t'.join(str(int(v)) for v in rng.poisson(50 + 5 * i, 4)) for i in range(120)]
    (tmp_path / 'counts.tsv').write_text(f'sym\t{header}\ts1\ts2\ts3\ts4\n' + '\n'.join(rows) + '\n')
    (tmp_path / 'sheet.tsv').write_text('sample\tcondition\ns1\tA\ns2\tB\ns3\tA\ns4\tB\n')
    (tmp_path / 'loci.tsv').write_text('chrom\tstart\tend\tgene_id\tstrand\n' + ''.join(f'chr1\t{10 * i + 1}\t{10 * i + 9}\tG{i}\t+\n' for i in range(120)))
    job = {'params': {'reference_condition': 'A', 'block_column': None, 'gene_id_column': selector, 'non_integer_counts': 'round'},
           'inputs': {'samples': [{'path': str(tmp_path / 'sheet.tsv'),
                                   'facts': {'count_matrix': {'path': str(tmp_path / 'counts.tsv')}, 'condition': 'B'}}],
                      'annotation': [{'path': str(tmp_path / 'loci.tsv'), 'facts': {'assembly': 'x'}}]},
           'output_dir': str(tmp_path / 'out'), 'result': str(tmp_path / 'result.json')}
    (tmp_path / 'out').mkdir()
    (tmp_path / 'job.json').write_text(json.dumps(job))
    script = CORE / 'operators/count_matrix_deseq2.R'
    done = subprocess.run(['apptainer', 'exec', '--bind', str(tmp_path), '--bind', str(script.parent),
                           os.environ['HICAGENT_DESEQ2_SIF'], 'Rscript', str(script), str(tmp_path / 'job.json')],
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-400:]
    genes = pd.read_csv(tmp_path / 'out/result/expression_deseq2/genes.tsv', sep='\t')
    assert len(genes) == 120 and genes.gene_id.isin([f'G{i}' for i in range(120)]).all()


def selectors():
    """[(file, dotted path, name, spec)] of every column-selector parameter of the core operators and fragments."""
    found = []
    for path in sorted([*(CORE / 'operators').glob('*.yaml'), *(CORE / 'fragments').glob('*/fragment.yaml')]):
        def walk(node, trail):
            if isinstance(node, dict):
                for key, value in node.items():
                    if isinstance(key, str) and SELECTOR.match(key) and key != 'column' and isinstance(value, dict) and 'type' in value:
                        found.append((path.relative_to(CORE), '.'.join(trail + [key]), key, value))
                    walk(value, trail + [str(key)])
            elif isinstance(node, list):
                for value in node:
                    walk(value, trail)
        walk(yaml.safe_load(path.read_text()), [])
    return found


def test_every_column_selector_parameter_of_the_core_set_says_it_takes_a_position():
    found = selectors()
    assert len(found) >= 30
    silent = [f'{path}:{trail}' for path, trail, name, spec in found if SAID not in str(spec.get('basis', ''))]
    assert silent == []


def test_every_operator_that_declares_a_column_selector_reads_it_through_column_of():
    """The operator source (or the helper it calls) names column_of for each selector its YAML declares; a selector read as a bare
    dictionary key would take names only."""
    missing = []
    for path in sorted((CORE / 'operators').glob('*.yaml')):
        doc = yaml.safe_load(path.read_text())
        for op, spec in (doc.get('operators') or {}).items():
            names = {k for k in (spec.get('params') or {}) if SELECTOR.match(k) and k != 'column'}
            for method in (spec.get('methods') or {}).values():
                names |= {k for k in (method.get('params') or {}) if SELECTOR.match(k) and k != 'column'}
            impl = str(spec.get('impl', '')).partition(':')[0]
            if not names or impl.endswith('.R') or not (CORE / 'operators' / impl).is_file():
                continue
            source = (CORE / 'operators' / impl).read_text()
            helpers = [f'{m}.py' for m in re.findall(r'^from \.(\w+) import', source, re.M)] + [f'{m}.py' for m in re.findall(r'^from \. import (\w+)', source, re.M)]
            text = source + ''.join((CORE / 'operators' / f).read_text() for f in helpers if (CORE / 'operators' / f).is_file())
            if 'column_of' not in text:
                missing.append(f'{op}: {sorted(names)}')
    assert missing == []
