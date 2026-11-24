"""The registered enrichment measure reads a typed same-run partition and preserves its sample and fit labels."""
import csv
from pathlib import Path

import pandas as pd
import pytest
import yaml

from hicagent.container import ContainerRun
from tests.helpers.engine import toy_workspace
from tests.helpers.external_sets import declaration


@pytest.mark.parametrize("grid", [None, 10_000])
def test_common_bin_size_only_sets_matrix_resolution(tmp_path, grid):
    ws = toy_workspace(tmp_path)
    annotation = tmp_path / "annotation.bed"
    annotation.write_text("chrA\t0\t50000\n")
    external = {"mark": declaration(annotation, "peak_set", "peak_bed", "synth1")}
    params = {"bin_size": 100_000, "enrichment_annotation_sets": ["mark"]}
    if grid is not None:
        params["interval-enrichment_bin_size"] = grid
    plan = ws.compose(["subcompartment_states", "interval_class_enrichment"],
                      params=params, external_sets=external, plan_only=True)
    assert plan["status"] == "completed", plan["errors"]
    receipt = ws.store.read_receipt(plan["run_id"])
    [overlap] = [step for step in receipt["expanded"] if step["operator"] == "chromhmm_overlap_enrichment"]
    assert overlap["params"]["bin_size"] == (1 if grid is None else grid)
    resolutions = {row["name"]: row["value"] for row in receipt["how"]["params"]}
    assert resolutions["compartment_bin_size"] == 100_000
    assert "interval-enrichment" not in receipt["how"]["bin_size_mapping"]["families"]


def test_labelled_domain_output_binds_to_chromhmm_enrichment(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ws = toy_workspace(tmp_path)
    annotation = tmp_path / 'track.bed'
    annotation.write_text('chrA\t1\t5\nchrA\t3\t9\n')
    absent = tmp_path / 'absent.bed'
    absent.write_text('chrA\t20\t21\n')
    producer = tmp_path / 'synthetic_partition.py'
    producer.write_text("""
import pandas as pd
from hicagent.asset_api import StepOutput

def run(ctx, inputs, params):
    table = pd.DataFrame([
        ('chrA', 0, 4, 'one', 'odd', 'toy'),
        ('chrA', 4, 10, 'two', 'odd', 'toy'),
        ('chrA', 0, 4, 'two', 'even', 'toy'),
        ('chrA', 4, 10, 'one', 'even', 'toy'),
    ], columns=['chrom', 'start', 'end', 'name', 'fit', 'sample'])
    file = ctx.staging / 'segments.parquet'
    table.to_parquet(file, index=False)
    return StepOutput(files={'segments': file})
""")
    flow = tmp_path / 'enrichment.yaml'
    flow.write_text(yaml.safe_dump({
        'format': 1, 'kind': 'query', 'name': 'enrichment-toy',
        'steps': [
            {'id': 'states', 'script': producer.name, 'in': {}, 'inputs': {}, 'outputs': {'segments': 'domain_set'}},
            {'include': {'measure': 'interval_class_enrichment'}, 'as': 'overlap',
             'bind': {'enrichment_segments': 'states.segments'}},
        ],
        'outputs': {'enrichment': {'type': 'metric_table', 'from': 'overlap.enrichment'}},
    }))
    calls = []

    def chromhmm(container, name, fields, **kwargs):
        # Fixed native fixture for the two-state partitions. The real tool runs on the archived reference.
        segments = Path(fields['segments'])
        with segments.open() as handle:
            first, second = [row[3] for row in csv.reader(handle, delimiter='\t')]
        files = sorted(Path(fields['annotations']).glob('*.bed'))
        assert len(files) == 1
        prefix = Path(fields['prefix'])
        prefix.with_suffix('.txt').write_text(
            f'State (User order)\tGenome %\t{files[0].name}\n{first}\t40.00000\t0.93750\n'
            f'{second}\t60.00000\t1.04167\nBase\t100\t80\n')
        calls.append((container.registration, name))
        return prefix.with_suffix('.log'), []

    monkeypatch.setattr(ContainerRun, 'run', chromhmm)
    external = {key: declaration(path, 'peak_set', 'peak_bed', 'synth1')
                for key, path in (('mark', annotation), ('absent', absent))}
    result = ws.run(flow=flow, params={'enrichment_annotation_sets': list(external)}, external_sets=external)
    assert result['status'] == 'completed', result.get('errors')
    assert calls == [('chromhmm-1.28', 'overlap')] * 2
    table = pd.read_parquet(ws.store.resolve(result['outputs'][0]['object_id']).path)
    assert set(table['sample']) == {'toy'}
    observed = table.set_index(['fit', 'class', 'annotation'])
    assert tuple(observed.loc[('odd', 'one', 'mark'), ['covered_bases', 'fold_enrichment', 'genome_share']]) == (3, 0.93750, 0.4)
    assert tuple(observed.loc[('even', 'one', 'mark'), ['covered_bases', 'fold_enrichment', 'genome_share']]) == (5, 1.04167, 0.6)
    missing = table[table.annotation.eq('absent')]
    assert len(missing) == 4 and missing.covered_bases.eq(0).all() and missing.fold_enrichment.isna().all()
