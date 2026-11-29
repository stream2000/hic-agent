"""eval/: every question builds its prompt for both arms, and every dataset it names is registered."""
import importlib.util
from pathlib import Path

import pytest
import yaml

EVAL = Path(__file__).resolve().parents[1] / "eval"
if not (EVAL / "run.py").is_file():  # eval/ is lab only; public trees leave it out
    pytest.skip("no eval/ in this tree", allow_module_level=True)
spec = importlib.util.spec_from_file_location("eval_run", EVAL / "run.py")
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)


def test_every_question_builds_its_prompt_and_names_registered_data():
    questions = sorted(p.name for p in (EVAL / "questions").iterdir())
    assert len(questions) == 21
    for q in questions:
        inputs = yaml.safe_load((EVAL / "questions" / q / "inputs.yaml").read_text())
        for name in inputs["datasets"]:
            assert (EVAL / "registry" / f"{name}.yaml").is_file(), (q, name)
        light = run.prompt_text(q, "light", Path("/data-root"))
        coding = run.prompt_text(q, "coding", Path("/data-root"))
        assert "hic samples" in light and "hic samples" not in coding.split("The data files are read-only:")[1]
        for entry in inputs["data"]:
            path = entry["path"].replace(run.VAR, "/data-root")
            assert path in light and path in coding, (q, path)
        assert run.USAGE_MARKER not in light
