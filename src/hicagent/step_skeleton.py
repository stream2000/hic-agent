"""The script step beside one measure, ready to fill (lead 02:4x: no session wrote a script step from the bare template).

`build` gives the flow call (the measure's include with the inputs the plan resolved, by name; the ones still missing as <…>;
then the script step that reads the measure's first output) and the script the step runs: every input the measure reads is
listed with its slot, type and the object id and path it has in this workspace, the output is named with its type, and `run`
is stubbed with what each input holds, so that only the computation is left to write. The page shows the first SHORT
characters of the flow call; the whole is written to `<workspace>/drafts/<measure>-step.py`.

The comment text inside the script is TEXT-DRAFT (the lead rewrites it)."""
from __future__ import annotations

import json
from pathlib import Path

SHORT = 600


def _flow(measure, params, port):
    return json.dumps({"steps": [{"include": {"measure": measure}, "as": "m", "params": params},
                                 {"id": "own", "script": "scripts/own.py", "in": {"source": f"m.{port}"}}]},
                      ensure_ascii=False, separators=(",", ":"))


def _slot_rows(store, inputs):
    """[(slot, [(name, object id, path)])] of what the plan selected for each input slot, as the workspace holds it."""
    rows = []
    for slot, ids in (inputs or {}).items():
        items = []
        for oid in ids:
            try:
                identity = store.get(oid) or {}
            except Exception:           # noqa: BLE001  an object the store cannot name is listed by its id
                identity = {}
            name = (identity.get("facts", {}).get("sample", {}).get("value")
                    or identity.get("provenance", {}).get("external_set") or oid)
            path = identity.get("path") or identity.get("uri") or (identity.get("provenance") or {}).get("path")
            items.append((name, oid, str(path) if path else None))
        rows.append((slot, items))
    return rows


def build(measure, params, missing, inputs, store, ports, types):
    """{'page': the flow call (at most SHORT characters, ending … when cut), 'script': the whole file}.
    params: {name: value} the plan resolved (caller's and data's); missing: names still to give; inputs: {slot: [object id]};
    ports: {"<measure>.<port>": {type, output, ...}}; types: {slot: type} of the measure's input slots."""
    mine = [(key.partition(".")[2] or key, row) for key, row in (ports or {}).items() if key.startswith(measure + ".")]
    port, port_type = (mine[0][0], mine[0][1].get("type") or "metric_table") if mine else ("<…>", "metric_table")
    shown = {name: "<…>" for name in missing}
    shown.update({k: v for k, v in params.items() if k not in shown})
    flow = _flow(measure, shown, port)
    page = flow if len(flow) <= SHORT else flow[:SHORT - 1] + "…"
    rows = _slot_rows(store, inputs)
    lines = [f"# TEXT-DRAFT: a script step beside the measure {measure}, ready to fill. Put the flow call below in a flow file",
             "# (describe(names=[\"script\"]) has the format), this file as scripts/own.py beside it; only the computation is left.",
             f"# Flow call: {flow}",
             f"# The step reads the measure's output `{port}` ({port_type}) as inputs['source'] and writes one output, `result`.",
             "# TEXT-DRAFT: what the measure itself read in this workspace (slot: type; each object by name, object id, path):"]
    for slot, items in rows:
        lines.append(f"#   {slot}: {types.get(slot, '<type>')}")
        lines += [f"#     {name}  {oid}  {path or '<path: see detail(run_id=…)>'}" for name, oid, path in items]
    if not rows:
        lines.append("#   (the plan selected no object for this measure's input slots yet: the ones it needs are the <…> above)")
    lines += ["from hicagent.schema import StepOutput",
              "from assets.operators._common import read_table, write_table",
              "",
              "",
              "def run(ctx, inputs, params):",
              f"    source = inputs['source']      # [StepInput]: one object per item of the measure's `{port}`; obj.path, obj.facts, obj.object_id",
              "    frame, meta = read_table(source[0].path)",
              "    # TEXT-DRAFT: write the computation here. fields and labels of the output: describe(names=[<output type name>]).",
              f"    path = write_table(ctx, 'result.parquet', frame, meta, tsv=True)      # the output `result`: {port_type}",
              "    return StepOutput(files={'result': path}, facts={'result': meta}, stats={})",
              ""]
    return {"page": page, "script": "\n".join(lines)}


def write(root, measure, script):
    """`<workspace>/drafts/<measure>-step.py`; its path."""
    path = Path(root) / "drafts" / f"{measure}-step.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(script)
    return path
