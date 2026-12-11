"""The documentation lint: a relative Markdown link resolves when it names any file of the commit."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "release"))

import docs_lint  # noqa: E402

PAGE = """---
title: A page
status: current
source: "nothing"
---

# A page

See the [configuration](../CONFIG.md) and the [missing page](../NOWHERE.md).
"""


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "docs").mkdir(parents=True)
    (repo / "CONFIG.md").write_text("# Configuration\n")
    (repo / "docs" / "page.md").write_text(PAGE)
    git = ["git", "-C", str(repo)]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "page"],
                   check=True)
    return repo


@pytest.mark.skipif(shutil.which('git') is None, reason='needs git: the lint reads the files of a commit')
def test_a_link_to_a_repository_file_outside_docs_resolves_and_a_missing_one_does_not(tmp_path):
    problems = docs_lint.lint(_repo(tmp_path), "HEAD", {})
    links = [problem for path, problem in problems if "unresolved Markdown link" in problem]
    assert links == ["unresolved Markdown link at line 9"]
