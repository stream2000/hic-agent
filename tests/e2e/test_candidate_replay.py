"""A named flow script becomes a workspace candidate measure, and repeats by name after its flow is gone."""
import shutil

import pandas as pd
import pytest
import yaml

from hicagent import open_workspace
from hicagent.candidate_measures import expand_candidates
from tests.helpers.engine import toy_workspace
from tests.helpers.output_content import assert_clean_outputs
from tests.helpers.synthetic import SYNTH

PARAMS = {"chroms": ["chrA"], "compartment_axis": "gc"}

SCRIPT = '''from hicagent.schema import StepOutput
from assets.operators._common import read_table, write_table
from helpers.share import above


def run(ctx, inputs, params):
    track, meta = read_table(inputs["track"][0].path)
    frame = above(track, params["threshold"], params["label"])
    return StepOutput(files={"share": write_table(ctx, "share.parquet", frame, meta, tsv=True)}, facts={"share": meta})
'''

HELPER = '''import pandas as pd


def above(track, threshold, label):
    values = track["E1"].dropna()
    return pd.DataFrame({"metric": [label], "value": [float((values > threshold).mean())], "n_bins": [len(values)]})
'''

FAIL = '''def run(ctx, inputs, params):
    raise RuntimeError("the plot after the measurement failed")
'''


def _flow(folder, *, failing_plot):
    (folder / "helpers").mkdir(parents=True, exist_ok=True)
    (folder / "helpers/__init__.py").write_text("")
    (folder / "helpers/share.py").write_text(HELPER)
    (folder / "positive.py").write_text(SCRIPT)
    steps = [
        {"include": {"measure": "reference_pc1"}, "as": "axis"},
        {"id": "share", "defines": "positive_share", "script": "positive.py",
         "in": {"track": "axis.reference_track"}, "inputs": {"track": "pc1_track"},
         "outputs": {"share": "metric_table"}, "params": {"threshold": "$min_e1", "label": "positive"},
         "method": {"does": "Fraction of reference E1 bins above the threshold.",
                    "reference": {"source": "test fixture"}}},
    ]
    if failing_plot:
        (folder / "plot.py").write_text(FAIL)
        steps.append({"id": "plot", "script": "plot.py", "in": {"table": "share.share"},
                      "inputs": {"table": "metric_table"}, "outputs": {"figure": "metric_table"}, "params": {}})
    flow = {"name": "toy-positive-share", "parameters": {"min_e1": {"type": "float", "default": 0.0}},
            "steps": steps, "outputs": {"share": {"type": "metric_table", "from": "share.share"}}}
    if failing_plot:
        flow["outputs"]["figure"] = {"type": "metric_table", "from": "plot.figure"}
    path = folder / "flow.yaml"
    path.write_text(yaml.safe_dump(flow, sort_keys=False))
    return path


def _job(ws, run_id, step):
    [job] = [row for row in ws.store.read_receipt(run_id)["steps"] if row["id"] == step]
    return job


def _table(ws, job):
    return pd.read_parquet(ws.store.resolve(job["outputs"][0]).path)


def test_a_named_script_is_kept_and_repeats_by_name_after_its_flow_is_deleted(tmp_path):
    ws = toy_workspace(tmp_path)
    original = tmp_path / "original"
    path = _flow(original, failing_plot=True)

    explained = ws.run(flow=path, params=PARAMS, plan_only=True)
    assert explained["status"] == "completed", explained.get("errors")
    assert not (ws.local / "measures").exists()          # explain creates no candidate

    # the plot after the measurement fails; the completed measurement is still published
    ran = ws.run(flow=path, params=PARAMS)
    assert ran["status"] == "failed", ran.get("errors")
    ws._threads[ran["run_id"]].join()      # a failed run answers at once; its thread publishes after
    receipt = ws.store.read_receipt(ran["run_id"])
    assert "published_measures" in receipt, [e["what"] for e in receipt["errors"]]
    [row] = receipt["published_measures"]
    assert row["published"] == "new", row
    bundle = ws.local / "measure-revisions" / row["revision"].removeprefix("sha256:")
    assert yaml.safe_load((ws.local / "measures/positive_share.yaml").read_text())["revision"] in str(bundle)
    executable = (bundle / "script.py").read_bytes()
    assert b"def above" in executable
    [share] = [s for s in receipt["expanded"] if s["id"] == "share"]
    assert executable == open(share["script"], "rb").read()

    # the value follows from the reference track the run computed
    job = _job(ws, ran["run_id"], "share")
    [track_job] = [r for r in receipt["steps"] if r["outputs"] and r["id"].startswith("axis")
                   and job["inputs"]["track"] == r["outputs"]]
    track = pd.read_parquet(ws.store.resolve(track_job["outputs"][0]).path)
    assert _table(ws, job)["value"].item() == (track["E1"].dropna() > 0).mean()

    # the same definition again is the same revision; another under the name is refused
    again = ws.run(flow=_flow(original, failing_plot=False), params=PARAMS)
    assert again["status"] == "completed", again.get("errors")
    assert ws.store.read_receipt(again["run_id"])["published_measures"] == [dict(row, published="unchanged")]
    (original / "helpers/share.py").write_text(HELPER.replace("> threshold", ">= threshold"))
    edited = ws.store.read_receipt(ws.run(flow=path, params=PARAMS)["run_id"])
    assert edited["published_measures"][0]["published"] is False and "another definition" in edited["published_measures"][0]["why"]
    # the helper is part of the script's computation; the registered upstream stays reused
    assert _job(ws, edited["run_id"], "share")["reuse_key"] != job["reuse_key"]
    assert all(r["reused_from"] for r in edited["steps"] if r["id"] != "share")
    # an explicit replacement names the revision it replaces, and back again
    flow = yaml.safe_load(path.read_text())
    flow["steps"][1]["replaces"] = row["revision"]
    path.write_text(yaml.safe_dump(flow))
    [replaced] = ws.store.read_receipt(ws.run(flow=path, params=PARAMS)["run_id"])["published_measures"]
    assert replaced["published"] == "replaced" and replaced["revision"] != row["revision"]
    (original / "helpers/share.py").write_text(HELPER)
    flow["steps"][1]["replaces"] = replaced["revision"]
    path.write_text(yaml.safe_dump(flow))
    [back] = ws.store.read_receipt(ws.run(flow=path, params=PARAMS)["run_id"])["published_measures"]
    assert back == dict(row, published="replaced")

    # a registered measure, a path or an unsourced method is refused before any calculation
    for change in (dict(defines="reference_pc1"), dict(defines="time-course-endpoints"),
                   dict(defines="custardpy_defaults"), dict(defines="../escape"), dict(method={"does": "fraction"})):
        clash = yaml.safe_load(yaml.safe_dump(flow))
        clash["steps"][1].update(change)
        path.write_text(yaml.safe_dump(clash))
        with pytest.raises(ValueError):
            ws.run(flow=path, params=PARAMS, plan_only=True)
    assert sorted(p.name for p in (ws.local / "measures").iterdir()) == ["positive_share.yaml"]

    shutil.rmtree(original)
    reopened = open_workspace("toy", ws.store.root, registry_dir=ws.dataset.path.parent)
    page = reopened.describe("positive_share")
    assert page["basis"] == "workspace candidate" and page["ports"] == {"share": "metric_table"}
    assert page["defined_by"]["run_id"] == ran["run_id"] and page["parameters"]["threshold"]["default"] == 0.0
    assert "positive_share | workspace candidate" in reopened.catalog("measures")

    # by name in a flow: the same script source, the same computation key, reused
    later = tmp_path / "later"
    later.mkdir()
    replay = {"name": "toy-share-again", "steps": [{"include": {"measure": "positive_share"}, "as": "again"}],
              "outputs": {"share": {"type": "metric_table", "from": "again.share"}}}
    query, used = expand_candidates(reopened.library(), replay)
    assert used["again"]["revision"] == row["revision"] and used["again"]["origin"]["run_id"] == ran["run_id"]
    assert [s.get("defines") for s in query["steps"]] == [None, "positive_share"]
    (later / "flow.yaml").write_text(yaml.safe_dump(replay))
    repeated = reopened.run(flow=later / "flow.yaml", params=PARAMS)
    assert repeated["status"] == "completed", repeated.get("errors")
    again_job = _job(reopened, repeated["run_id"], "again")
    assert again_job["reuse_key"] == job["reuse_key"] and again_job["reused_from"] == ran["run_id"]

    # The mixed composition delivers the registered track and reuses it as the candidate's input.
    composed = reopened.compose(["reference_pc1", "positive_share"], params={**PARAMS, "threshold": 0.5})
    assert composed["status"] == "completed", composed.get("errors")
    receipt = reopened.store.read_receipt(composed["run_id"])
    moved = _job(reopened, composed["run_id"], "positive_share")
    assert moved["reused_from"] is None and moved["params"]["threshold"] == 0.5
    assert_clean_outputs(reopened.store.root, [moved], reopened.dataset.path.parent, SYNTH, tmp_path / 'corners.bedpe')
    assert all(r["reused_from"] for r in receipt["steps"] if r["id"] != "positive_share")
    [shared_track] = [r for r in receipt["steps"] if r["outputs"] == moved["inputs"]["track"]]
    pd.testing.assert_frame_equal(_table(reopened, shared_track), track)
    delivered = tmp_path / receipt["delivery_folder"] / "reference_track/pc1.tsv"
    pd.testing.assert_series_equal(pd.read_csv(delivered, sep="\t")["E1"], track["E1"])
    assert _table(reopened, moved)["value"].item() == (track["E1"].dropna() > 0.5).mean()

    # Replay the same workspace revision against a set with changed registered code.
    from hicagent.candidate_measures import page as candidate_page
    from hicagent.library import load
    changed = tmp_path / "changed-assets"
    shutil.copytree(reopened.library().root, changed, copy_function=shutil.copyfile)
    operator = changed / "operators/compartment_call.py"
    operator.write_text(operator.read_text() + "\n# changed registered implementation\n")
    library = load(changed, reopened.local)
    with pytest.raises(ValueError, match="upstream reference_pc1"):
        expand_candidates(library, replay)
    assert "upstream reference_pc1" in candidate_page(library, "positive_share")["conflict"]
    helper = changed / "operators/_chromnames.py"
    helper.write_text(helper.read_text() + "\n# changed transitive import\n")
    with pytest.raises(ValueError, match="_chromnames.py"):
        expand_candidates(library, replay)
