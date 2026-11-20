"""A workspace candidate pins what it uses of the asset set, not the whole set (one-plan review fix 2).

In e2e, not core: the candidate needs a completed defining run of a registered measure (about 18 s on the synthetic
maps) and two registrations of an edited asset copy (about 8 s each)."""

import pytest
import yaml

from tests.helpers.engine import toy_workspace
from tests.helpers.library import copy_repository

PARAMS = {"chroms": ["chrA"], "compartment_axis": "gc"}

SCRIPT = '''from hicagent.schema import StepOutput
from assets.operators._common import read_table, write_table


def run(ctx, inputs, params):
    track, meta = read_table(inputs["track"][0].path)
    import pandas as pd
    frame = pd.DataFrame({"metric": ["positive"], "value": [float((track["E1"].dropna() > 0).mean())]})
    return StepOutput(files={"share": write_table(ctx, "share.parquet", frame, meta, tsv=True)}, facts={"share": meta})
'''

REPLAY = {"name": "share-again", "steps": [{"include": {"measure": "positive_share"}, "as": "again"}],
          "outputs": {"share": {"type": "metric_table", "from": "again.share"}}}


def test_an_unrelated_asset_edit_keeps_the_candidate_and_an_edit_of_a_used_definition_refuses_it(tmp_path):
    assets = copy_repository(tmp_path / "assets")      # the test sets (lab, synth) come from the environment
    core = assets / "sets/core"
    ws = toy_workspace(tmp_path, assets_dir=assets)
    folder = tmp_path / "caller"
    folder.mkdir()
    (folder / "positive.py").write_text(SCRIPT)
    flow = {"name": "positive-share", "steps": [
        {"include": {"measure": "reference_pc1"}, "as": "axis"},
        {"id": "share", "defines": "positive_share", "script": "positive.py", "in": {"track": "axis.reference_track"},
         "inputs": {"track": "pc1_track"}, "outputs": {"share": "metric_table"},
         "method": {"does": "Fraction of reference E1 bins above zero.", "reference": {"source": "test fixture"}}}],
        "outputs": {"share": {"type": "metric_table", "from": "share.share"}}}
    path = folder / "flow.yaml"
    path.write_text(yaml.safe_dump(flow))
    ran = ws.run(flow=path, params=PARAMS)
    assert ran["status"] == "completed", ran.get("errors")
    [published] = ws.store.read_receipt(ran["run_id"])["published_measures"]
    assert published["published"] == "new", published

    # an operator and a measure the candidate does not use
    for unrelated in (core / "operators/decay_ratio.py", core / "measures/decay_slope.yaml"):
        unrelated.write_text(unrelated.read_text() + "\n# an unrelated edit\n")
    ws.register_assets()
    replay = ws.run(flow=REPLAY, params=PARAMS, plan_only=True)
    assert replay["status"] == "completed", replay.get("errors")
    assert [row["defines"] for row in ws.store.read_receipt(replay["run_id"])["expanded"] if row["id"] == "again"] \
        == ["positive_share"]

    # the operator its registered upstream (reference_pc1) runs
    used = core / "operators/compartment_call.py"
    used.write_text(used.read_text() + "\n# an edit of a used operator\n")
    ws.register_assets()
    with pytest.raises(ValueError, match="compartment_call"):
        ws.run(flow=REPLAY, params=PARAMS, plan_only=True)
