#!/usr/bin/env python3
"""Generate the documentation parts that describe the shipped library.

Every number the docs give about the library comes from here, read from the
asset sets in `assets/sets/` (core and lab, assembled), so no page types a count by hand:

- `docs/queries/glossary.md` is written whole from the glossary of the sets (`glossary/<key>.yaml`, one file per term).
- In any page under `docs/`, the block between
  `<!-- generated:library-counts -->` and `<!-- /generated -->` is replaced
  by a table of library counts, `<!-- generated:format-support -->` by the
  matrix formats operators read, and the block between
  `<!-- generated:release-numbers -->` and `<!-- /generated -->` by the
  release numbers (engine version, asset set name and version, counts).

Run from the repository root (or pass --repo). `--check` writes nothing and
exits 1 when a generated part is out of date.
"""

import argparse
from pathlib import Path
import re
import sys
import tempfile

import yaml


def read_yaml(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def library(repo):
    """Counts and definitions of the shipped library: the asset repository's sets core and lab, assembled into one tree."""
    sys.path.insert(0, str(repo / "src"))
    from hicagent.library.sets import assemble_sources

    with tempfile.TemporaryDirectory(prefix="gen-docs-") as tmp:
        return read_library(assemble_sources(repo / "assets", ["lab"], Path(tmp) / "assets"))


def read_library(assets):
    queries = sorted(
        p.parent.name
        for p in (assets / "queries").glob("*/query.yaml")
        if (read_yaml(p) or {}).get("kind") == "query"
    )
    kinds = {}
    for path in sorted((assets / "measures").glob("*.yaml")):
        kind = (read_yaml(path) or {}).get("kind", "measure")
        kinds[kind] = kinds.get(kind, 0) + 1
    operators = {}
    for path in sorted((assets / "operators").glob("*.yaml")):
        operators.update((read_yaml(path) or {}).get("operators") or {})
    checks = sorted(p.parent.name for p in (assets / "checks").glob("*/check.yaml"))
    fragments = sorted(p.parent.name for p in (assets / "fragments").glob("*/fragment.yaml"))
    terms = [read_yaml(p) for p in sorted((assets / "glossary").glob("*.yaml"))]
    assetset = read_yaml(assets / "assetset.yaml") or {}
    return {
        "queries": queries,
        "kinds": kinds,
        "operators": operators,
        "checks": checks,
        "fragments": fragments,
        "terms": terms,
        "assetset": assetset,
    }


def engine_version(repo):
    text = (repo / "src" / "hicagent" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r"""^__version__\s*=\s*["']([^"']+)["']""", text, re.M)
    return match.group(1) if match else "unknown"


def has(op, key):
    """Whether an operator declares key, itself or in one of its methods."""
    return key in op or any(key in (m or {}) for m in (op.get("methods") or {}).values())


def count_rows(lib):
    ops = lib["operators"].values()
    return [
        ("Queries (question templates)", len(lib["queries"])),
        ("Measures", lib["kinds"].get("measure", 0)),
        ("Qualifiers", lib["kinds"].get("qualifier", 0)),
        ("Verdict rules", lib["kinds"].get("verdict_rule", 0)),
        ("Fragments", len(lib["fragments"])),
        ("Operators", len(lib["operators"])),
        ("Operators with a recorded reference (`reference:`)", sum(has(o, "reference") for o in ops)),
        ("Operators that run a published tool in a container (`container:`)", sum(has(o, "container") for o in ops)),
        ("Operators that run a script in their own image (`interpreter:`)", sum(has(o, "interpreter") for o in ops)),
        ("Library checks", len(lib["checks"])),
        ("Glossary terms", len(lib["terms"])),
    ]


def table(rows):
    lines = ["| Item | Count |", "|---|---:|"]
    lines += [f"| {name} | {value} |" for name, value in rows]
    return "\n".join(lines) + "\n"


def library_counts(repo, lib):
    return (
        "Counted from the core and lab sets in `assets/sets/` by `scripts/docs/gen_docs.py`.\n\n" + table(count_rows(lib))
    )


def release_numbers(repo, lib):
    head = [
        ("Engine version (`hicagent.__version__`)", f"`{engine_version(repo)}`"),
        ("Asset sets (`assets/sets/*/assetset.yaml`)", f"`{lib['assetset'].get('name')}` version `{lib['assetset'].get('version')}`"),
    ]
    lines = ["| Item | Value |", "|---|---|"]
    lines += [f"| {name} | {value} |" for name, value in head + count_rows(lib)]
    queries = ", ".join(f"`{q}`" for q in lib["queries"])
    return (
        "Generated from this commit by `scripts/docs/gen_docs.py`.\n\n"
        + "\n".join(lines)
        + f"\n\nShipped queries: {queries}.\n"
    )


def format_support(repo, lib):
    def formats(op):
        """The formats an operator reads: its own matrix_formats and those of each of its methods (cooler when none)."""
        own = list(op.get("matrix_formats") or [])
        for method in (op.get("methods") or {}).values():
            own += [f for f in (method or {}).get("matrix_formats") or ["cooler"] if f not in own]
        return own or ["cooler"]

    readers = {
        name: formats(op)
        for name, op in lib["operators"].items()
        if any((slot or {}).get("type") == "matrix" for slot in (op.get("inputs") or {}).values())
    }
    rows = [
        ("Operators that read Hi-C matrices", len(readers)),
        ("of which read cooler/mcool", sum("cooler" in f for f in readers.values())),
        ("of which read Juicer `.hic`", sum("juicer_hic" in f for f in readers.values())),
        ("of which read Juicer dense text matrices", sum("juicer_dense" in f for f in readers.values())),
    ]
    hic = ", ".join(f"`{n}`" for n, f in sorted(readers.items()) if "juicer_hic" in f) or "none"
    return (
        "Counted from the `matrix_formats` of the core and lab operators (and of their methods) by "
        "`scripts/docs/gen_docs.py`; an operator that declares none reads cooler/mcool only.\n\n"
        + table(rows)
        + f"\nOperators that read `.hic`: {hic}.\n"
    )


GENERATORS = {
    "library-counts": library_counts,
    "release-numbers": release_numbers,
    "format-support": format_support,
}


def cell(text):
    return " ".join(str(text).split()).replace("|", "\\|")


def glossary(lib):
    out = [
        "---",
        "title: Glossary",
        "status: current",
        'source: "glossary/ (generated by scripts/docs/gen_docs.py)"',
        "---",
        "",
        "# Glossary",
        "",
        "<!-- This page is generated by scripts/docs/gen_docs.py from glossary/. Do not edit it by hand. -->",
        "",
        "The names the library, the engine's pages and these docs use for each concept. "
        "`key` is the identifier the asset files use; *Matches* lists the words a request is matched on "
        "when the engine looks for a question; *Not used* lists names that were replaced.",
        "",
        "| Term | Key | Usage | Matches | Not used |",
        "|---|---|---|---|---|",
    ]
    for term in lib["terms"]:
        aliases = term.get("aliases") or []
        out.append(
            "| {} | `{}` | {} | {} | {} |".format(
                cell(term.get("en", "")),
                cell(term.get("key", "")),
                cell(term.get("note") or ""),
                cell(", ".join(aliases)),
                cell(", ".join(term.get("deprecated") or [])),
            )
        )
    return "\n".join(out) + "\n"


OPEN = re.compile(r"^<!-- generated:(?P<name>[a-z-]+) -->$")
CLOSE = "<!-- /generated -->"
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def fill_blocks(page, text, repo, lib):
    """Replace each generated block outside fenced code; examples inside fences stay as written."""
    out, fence, skipping = [], None, False
    for line in text.splitlines(keepends=True):
        bare = line.rstrip("\n")
        if skipping:
            if bare == CLOSE:
                out.append(line)
                skipping = False
            continue
        mark = FENCE.match(bare)
        if mark:
            token = mark.group(1)
            if fence is None:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence):
                fence = None
            out.append(line)
            continue
        opened = OPEN.match(bare) if fence is None else None
        out.append(line)
        if opened:
            make = GENERATORS.get(opened.group("name"))
            if make is None:
                raise SystemExit(f"{page}: unknown generated block {opened.group('name')}")
            out.append(make(repo, lib))
            skipping = True
    if skipping:
        raise SystemExit(f"{page}: generated block without {CLOSE}")
    return "".join(out)


def outputs(repo):
    lib = library(repo)
    files = {repo / "docs" / "queries" / "glossary.md": glossary(lib)}
    for page in sorted((repo / "docs").rglob("*.md")):
        if page in files:
            continue
        text = page.read_text(encoding="utf-8")
        new = fill_blocks(page, text, repo, lib)
        if new != text:
            files[page] = new
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--check", action="store_true", help="exit 1 if a generated part is out of date")
    args = parser.parse_args()
    stale = []
    for path, text in outputs(args.repo).items():
        old = path.read_text(encoding="utf-8") if path.exists() else None
        if old == text:
            continue
        stale.append(path.relative_to(args.repo))
        if not args.check:
            path.write_text(text, encoding="utf-8")
    for path in stale:
        print(f"{'stale' if args.check else 'wrote'}\t{path}")
    return int(bool(stale) and args.check)


if __name__ == "__main__":
    sys.exit(main())
