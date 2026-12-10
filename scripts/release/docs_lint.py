#!/usr/bin/env python3
"""Check tracked documentation at a Git revision."""

import argparse
from dataclasses import dataclass, field
import os
from pathlib import Path
import posixpath
import re
import subprocess
from urllib.parse import unquote, urlsplit

from check import PATTERNS_ENV, load_private_patterns, patterns


EXEMPT = "docs/TESTING.md"
STATUSES = {"current", "needs-rewrite", "needs-translation"}
# categories check.py alone judges (line by line, with ALLOW.tsv): judging_side is allowed in the public evaluation
# protocol of docs/evaluation
NOT_PRIVATE = ("secret_like", "email", "cjk", "judging_side")
LINK = re.compile(r"""\]\(\s*(?:<([^>\n]+)>|([^\s)]+))(?:\s+["'][^)\n]+["'])?\s*\)""")
FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})")
# inline code that names a file of this repository, or of the asset repository at the commit the `assets` submodule
# pins (the asset documents and their mirrors name paths from the asset repository's root)
REPO_PATH = re.compile(r"\x60((?:src|scripts|tests|docs|data)/[^\x60\s:*<>{}\u2026]+)\x60")


@dataclass
class Report:
    problems: list[tuple[str, str]] = field(default_factory=list)
    pages: int = 0
    needs_rewrite: int = 0
    cjk_pages: int = 0
    exempt: bool = False


def front_matter(lines):
    if not lines or lines[0] != "---":
        return None
    try:
        end = lines.index("---", 1)
    except ValueError:
        return None
    fields = {}
    for line in lines[1:end]:
        key, separator, value = line.partition(":")
        if separator:
            fields[key] = value.strip()
    return fields


def relative_links(lines):
    fence = ""
    for number, line in enumerate(lines, start=1):
        marker = FENCE.match(line)
        if marker:
            token = marker[1]
            if not fence:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence):
                fence = ""
            continue
        if fence:
            continue
        for match in LINK.finditer(line):
            target = urlsplit(match[1] or match[2])
            path = unquote(target.path)
            if not target.scheme and not target.netloc and not path.startswith("/") and path.endswith(".md"):
                yield number, path


def asset_files(repo: Path, commit: str) -> list[str]:
    """The files of the asset repository at the commit `commit` pins as its `assets` submodule, or [] when there is no
    such submodule or its checkout does not have that commit."""
    pin = subprocess.run(["git", "-C", str(repo), "ls-tree", commit, "assets"], capture_output=True, text=True).stdout.split()
    if len(pin) < 3 or pin[1] != "commit" or not (repo / "assets").is_dir():
        return []
    listed = subprocess.run(["git", "-C", str(repo / "assets"), "ls-tree", "-r", "-z", "--name-only", pin[2]],
                            capture_output=True)
    return listed.stdout.decode("utf-8", "surrogateescape").split("\0") if listed.returncode == 0 else []


def inspect(repo: Path, rev: str, private: dict | None = None) -> Report:
    git = ["git", "-C", str(repo)]
    commit = subprocess.check_output(
        [*git, "rev-parse", "--verify", "--end-of-options", f"{rev}^{{commit}}"], text=True
    ).strip()
    entries = subprocess.check_output([*git, "ls-tree", "-r", "-z", commit, "--", "docs"])
    tracked = {
        entry.split(b"\t", 1)[1].decode("utf-8", "surrogateescape")
        for entry in entries.split(b"\0") if entry
    }
    every = subprocess.check_output([*git, "ls-tree", "-r", "-z", "--name-only", commit]).decode(
        "utf-8", "surrogateescape").split("\0")
    library = asset_files(repo, commit)
    every += library
    files = set(every)
    linkable = files | {"assets/" + f for f in library if f}
    folders = {posixpath.dirname(f) for f in every}
    folders |= {f.rsplit("/", n)[0] for f in every for n in range(1, f.count("/") + 1)}
    rules = patterns(private)
    report = Report(exempt=EXEMPT in tracked)
    for path in sorted(tracked):
        if path == EXEMPT or not path.endswith(".md"):
            continue
        content = subprocess.check_output([*git, "show", f"{commit}:{path}"], text=True)
        lines = content.splitlines()
        report.pages += 1
        meta = front_matter(lines)
        status = None
        if meta is None:
            report.problems.append((path, "missing front matter"))
        else:
            for key in ("title", "status", "source"):
                if key not in meta:
                    report.problems.append((path, f"missing front matter key {key}"))
            status = meta.get("status")
            if status is not None and status not in STATUSES:
                report.problems.append((path, f"invalid status {status}"))
        report.needs_rewrite += status == "needs-rewrite"
        cjk = len(rules["cjk"].findall(content))
        report.cjk_pages += cjk > 0
        if status == "current" and cjk and not path.startswith("docs/zh/"):
            report.problems.append((path, f"current page contains {cjk} CJK characters"))
        for number, line in enumerate(lines, start=1):
            for category in (name for name in rules if name not in NOT_PRIVATE):
                if rules[category].search(line):
                    report.problems.append((path, f"{category} at line {number}"))
        for number, line in enumerate(lines, start=1):
            for match in REPO_PATH.finditer(line):
                name = match[1].rstrip(".,;/")
                if name not in files and name not in folders:
                    report.problems.append((path, f"no such repository path {match[1]} at line {number}"))
        # a link resolves when it names any file of this commit, the library's included: GitHub opens it as is and
        # the documentation site's hooks rewrite it to the page made from that file
        for number, target in relative_links(lines):
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
            if resolved not in linkable:
                report.problems.append((path, f"unresolved Markdown link at line {number}"))
    return report


def lint(repo: Path, rev: str, private: dict | None = None) -> list[tuple[str, str]]:
    return inspect(repo, rev, private).problems


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--rev", default="HEAD")
    parser.add_argument("--patterns", type=Path, default=os.environ.get(PATTERNS_ENV) or None,
                        help=f"lab-side TSV of private patterns; default: ${PATTERNS_ENV}")
    args = parser.parse_args()
    try:
        report = inspect(args.repo, args.rev, load_private_patterns(args.patterns) if args.patterns else None)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(2, f"Cannot lint documentation: {error}\n")
    if report.exempt:
        print(f"docs_lint\t{EXEMPT}\texempt")
    for path, problem in report.problems:
        print(f"docs_lint\t{path}\t{problem}")
    print(f"docs pages {report.pages}, needs-rewrite {report.needs_rewrite}, cjk-pages {report.cjk_pages}")
    return int(bool(report.problems))


if __name__ == "__main__":
    raise SystemExit(main())
