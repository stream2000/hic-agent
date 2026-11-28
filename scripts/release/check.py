#!/usr/bin/env python3
"""Check a commit's tracked tree for release blockers without printing matched text.

Only generic rules live here. Patterns that name a machine, a person, an institution, a lab, an id or a gateway are
private: keep them in a lab-side TSV (header `category<TAB>regex<TAB>note`) and pass it with --patterns FILE or
HICAGENT_RELEASE_PATTERNS. Without one, only the generic rules run, and --public refuses to run.

The scan reads text: plain lines, one-character classes collapsed, \\x/\\u/\\U escapes decoded, and Python literals joined.
Not covered: regex quantifiers, groups, octal or \\N{} escapes, a class holding an escape, generator joins, percent or
HTML encoding, and names split over variables or JSON keys.
"""

import argparse
import ast
from collections import Counter, defaultdict
import gzip
import hashlib
import io
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tomllib
import zlib


GENERIC_PATTERNS = {
    "lab_path": r"(?<![\w.~/-])/wor{1}k[0-9]?\b|/run/user/\d+|\.t3/(worktrees|projects)",
    "secret_like": (
        r"sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY"
        r"|sk-(?:proj|ant)-[\w-]{16,}|github_pat_[\w]{20,}|gh[ousr]_[A-Za-z0-9]{20,}|ASIA[0-9A-Z]{16}"
    ),
    "email": r"[\w.%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
    "cjk": (
        r"[\u1100-\u11ff\u2e80-\u2fff\u3000-\u303f\u3040-\u30ff\u3100-\u312f\u3130-\u318f\u3400-\u4dbf"
        r"\u4e00-\u9fff\ua960-\ua97f\uac00-\ud7ff\uf900-\ufaff\uff00-\uffef"
        r"\U00020000-\U0002fa1f\U00030000-\U000323af]"
    ),
    # the evaluation side's material (what a question is judged against) stays out of the engine and the assets; the
    # public evaluation protocol in docs/evaluation is allowed line by line
    "judging_side": r"(?i:reference solution|evaluation-side|question-design|judging file|holdout)",
}
PATTERNS_ENV = "HICAGENT_RELEASE_PATTERNS"
PATTERNS_HEADER = ["category", "regex", "note"]
PUBLIC_EMAIL_DOMAINS = {"users.noreply.github.com", "example.com", "example.org", "example.net"}
PUBLIC_IDENTITY = "stream2000 <39240496+stream2000@users.noreply.github.com>"
ALLOW_PATH = "scripts/release/ALLOW.tsv"
# The Chinese mirrors of the English documents (docs/zh/, register docs/zh/MIRRORS.tsv) may hold CJK text; every other
# rule still applies to them.
CJK_DIRS = ("docs/zh/",)
BIG_LIMIT = 1_000_000
# Intentional release assets are approved by content and path. All still appear
# in the size inventory.
KNOWN_LARGE = {}


def load_private_patterns(path):
    """Read the lab-side pattern TSV into {category: regex source}; rows of one category are alternatives."""
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"pattern file not found: {path}")
    rows = [(number, row.split("\t")) for number, row in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
            if row.strip() and not row.startswith("#")]
    if not rows or rows[0][1][:3] != PATTERNS_HEADER:
        raise ValueError(f"{path}: expected a header of category, regex and note")
    found = defaultdict(list)
    for number, row in rows[1:]:
        if len(row) < 2 or not row[0] or not row[1]:
            raise ValueError(f"{path}:{number}: every row needs a category and a regex")
        try:
            re.compile(row[1])
        except re.error as error:
            raise ValueError(f"{path}:{number}: invalid regex ({error})") from error
        found[row[0]].append(row[1])
    return {category: "|".join(f"(?:{regex})" for regex in regexes) for category, regexes in found.items()}


def patterns(private=None):
    selected = dict(GENERIC_PATTERNS)
    for category, regex in (private or {}).items():
        selected[category] = f"(?:{selected[category]})|{regex}" if category in selected else regex
    return {category: re.compile(pattern) for category, pattern in selected.items()}


def scan_blobs(git, commit, prefix=""):
    tree = subprocess.check_output([*git, "ls-tree", "-r", "-z", commit, "--"])
    entries = dict(entry.split(b"\t", 1)[::-1] for entry in tree.split(b"\0")[:-1])
    with subprocess.Popen([*git, "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as batch:
        def read(oid):
            batch.stdin.write(oid + b"\n")
            batch.stdin.flush()
            _, _, size = batch.stdout.readline().split()
            data = batch.stdout.read(int(size))
            if batch.stdout.read(1) != b"\n":
                raise ValueError(f"Incomplete Git blob: {oid!r}")
            return data

        for path, meta in entries.items():
            mode, kind, oid = meta.split()
            if kind == b"commit":
                # A submodule (the asset library at assets/): scan its pinned commit as part of this tree.
                sub = path.decode("utf-8", "surrogateescape")
                yield from scan_blobs([*git, "-C", sub], oid.decode(), prefix + sub + "/")
                continue
            if kind != b"blob":
                raise ValueError(f"Unsupported tracked entry: {path!r}")
            yield prefix + path.decode("utf-8", "surrogateescape"), read(oid), mode == b"120000"
        batch.stdin.close()
        if batch.wait():
            raise ValueError("Git could not read the commit's blobs")


def allowlist(git, commit):
    paths = subprocess.check_output([*git, "ls-tree", "--name-only", commit, "--", ALLOW_PATH])
    if not paths:
        return {}
    table = subprocess.check_output([*git, "show", f"{commit}:{ALLOW_PATH}"]).decode().splitlines()
    if not table or table[0] != "path\tline sha256\tcategory\treason":
        raise ValueError(f"{ALLOW_PATH}: expected path, line sha256, category and reason")
    entries = {}
    for row in table[1:]:
        path, digest, category, reason = row.split("\t", 3)
        key = path, digest, category
        if key in entries or not re.fullmatch(r"[0-9a-f]{64}", digest) or category not in GENERIC_PATTERNS or not reason.strip():
            raise ValueError(f"{ALLOW_PATH}: invalid or duplicate entry for {path!r}")
        entries[key] = reason
    return entries


def blob_lines(path, data, symlink):
    if not symlink and path.endswith(".gz"):
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
                if b"\0" not in stream.peek(8192)[:8192]:
                    yield from (line.rstrip("\r\n") for line in io.TextIOWrapper(stream, encoding="utf-8", errors="surrogateescape"))
        except (OSError, EOFError, zlib.error) as error:
            raise ValueError(f"{path}: invalid gzip data") from error
    elif b"\0" not in data[:8192]:
        yield from data.decode("utf-8", "surrogateescape").splitlines()


SINGLE_CLASS = re.compile(r"\[([^\]\\^])\]")
# \xHH, \uHHHH and \UHHHHHHHH escapes written into any text (a raw or regex string, JSON, YAML, a notebook)
ESCAPE = re.compile(r"\\(?:x([0-9a-fA-F]{2})|u([0-9a-fA-F]{4})|U([0-9a-fA-F]{8}))")


def unescaped(text):
    def decode(match):
        value = int(next(g for g in match.groups() if g), 16)
        return chr(value) if value <= 0x10FFFF else match.group(0)   # not a code point: leave the text as it is
    return ESCAPE.sub(decode, text)


def matches(category, rule, text):
    """Does a rule match the text, the text with each one-character class like `a[b]c` collapsed to `abc`, or either
    with its \\x, \\u and \\U escapes decoded? These find a name written as a regex, or as escapes in any file."""
    candidates = [text]
    if "[" in text:
        candidates.append(SINGLE_CLASS.sub(r"\1", text))
    if "\\" in text:
        candidates += [unescaped(c) for c in list(candidates)]
    for candidate in candidates:
        if category == "email":
            if any(address.rsplit("@", 1)[-1].lower() not in PUBLIC_EMAIL_DOMAINS for address in rule.findall(candidate)):
                return True
        elif rule.search(candidate):
            return True
    return False


def folded(node):
    """The text a Python expression evaluates to when it is built only from literals, else None: string and bytes
    literals (escapes decoded), the literal parts of an f-string, `+`, chr(<int>), and "sep".join((...)) or
    "sep".join(map(chr, (<int>, ...))). A name split or encoded this way is visible only in the text."""
    if isinstance(node, ast.Constant):
        if isinstance(node.value, str):
            return node.value
        return node.value.decode("latin-1") if isinstance(node.value, bytes) else None
    if isinstance(node, ast.JoinedStr):
        return "".join(part.value for part in node.values if isinstance(part, ast.Constant))
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = folded(node.left), folded(node.right)
        return None if left is None or right is None else left + right
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "chr" and len(node.args) == 1:
        code = node.args[0]
        if isinstance(code, ast.Constant) and isinstance(code.value, int) and 0 <= code.value < 0x110000:
            return chr(code.value)
        return None
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "join"
            and len(node.args) == 1):
        separator, items = folded(node.func.value), node.args[0]
        if separator is None:
            return None
        if isinstance(items, (ast.Tuple, ast.List)):
            parts = [folded(element) for element in items.elts]
        elif (isinstance(items, ast.Call) and isinstance(items.func, ast.Name) and items.func.id == "map"
                and len(items.args) == 2 and isinstance(items.args[0], ast.Name) and items.args[0].id == "chr"
                and isinstance(items.args[1], (ast.Tuple, ast.List))):
            parts = [folded(ast.Call(func=items.args[0], args=[element], keywords=[])) for element in items.args[1].elts]
        else:
            return None
        return None if None in parts else separator.join(parts)
    return None


def literal_texts(path, data):
    """Yield (first line, last line, text) for each Python expression built only from literals: its decoded value
    for a single literal with escapes, the joined text for implicit concatenation, `+`, f-string parts, chr() and join."""
    try:
        tree = ast.parse(data.decode("utf-8", "surrogateescape"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Constant, ast.JoinedStr, ast.BinOp, ast.Call)):
                text = folded(node)
                if text:
                    yield node.lineno, node.end_lineno, text
    except (SyntaxError, ValueError, RecursionError):
        print(f"note\t{path}\tnot fully scanned for joined literals (parse or walk failed)")


def scan(repo, rev, private=None, public=False):
    git = ["git", "-C", str(repo)]
    commit = subprocess.check_output(
        [*git, "rev-parse", "--verify", "--end-of-options", f"{rev}^{{commit}}"], text=True).strip()
    rules = patterns(private)
    if not private:
        if public:
            raise ValueError("--public needs the private patterns: pass --patterns FILE or set " + PATTERNS_ENV)
        print("note\tno private pattern file given (--patterns or " + PATTERNS_ENV + "); only the generic rules ran")
    allowed = allowlist(git, commit)
    allowed_by_dir = defaultdict(Counter)
    path_hits_by_dir = defaultdict(Counter)
    files_by_dir = defaultdict(Counter)
    lines_by_dir = defaultdict(Counter)
    large = []
    metadata = {}
    blockers = total = 0
    for path, data, symlink in scan_blobs(git, commit):
        total += 1
        if path in {"LICENSE", "NOTICE", "pyproject.toml"}:
            metadata[path] = data
        if len(data) >= BIG_LIMIT:
            approved = KNOWN_LARGE.get(path) == hashlib.sha256(data).hexdigest()
            large.append((len(data), path, approved))
            blockers += not approved
        directory = "/".join(PurePosixPath(path).parts[:-1][:2]) or "."
        seen = set()
        line_hits = set()
        for number, line in enumerate(blob_lines(path, data, symlink), start=1):
            for category, rule in rules.items():
                if category == "cjk" and path.startswith(CJK_DIRS):
                    continue
                if matches(category, rule, line):
                    digest = hashlib.sha256(line.encode("utf-8", "surrogateescape")).hexdigest() if allowed else ""
                    if (path, digest, category) in allowed:
                        print(f"allowed\t{category}\t{path}\t{number}")
                        allowed_by_dir[category][directory] += 1
                    else:
                        print(f"{category}\t{path}\t{number}")
                        blockers += 1
                    lines_by_dir[category][directory] += 1
                    seen.add(category)
                    line_hits.add((category, number))
        if path.endswith(".py") and not symlink:
            for first, last, text in literal_texts(path, data):
                for category, rule in rules.items():
                    if (not matches(category, rule, text)
                            or any((category, number) in line_hits for number in range(first, last + 1))):
                        continue
                    print(f"{category}\t{path}\t{first}\tjoined")
                    blockers += 1
                    lines_by_dir[category][directory] += 1
                    seen.add(category)
                    line_hits.update((category, number) for number in range(first, last + 1))
        for category, rule in rules.items():
            if rule.search(path):
                print(f"{category}\t{path!r}\tpath")
                path_hits_by_dir[category][directory] += 1
                blockers += 1
        for category in seen:
            files_by_dir[category][directory] += 1

    for category in rules:
        print(f"{category} files {files_by_dir[category].total()} lines {lines_by_dir[category].total()}")
    print("category\tdirectory\tfiles\tlines\tallowed_lines\tpath_hits")
    for category in rules:
        directories = sorted(files_by_dir[category].keys() | path_hits_by_dir[category].keys())
        for directory in directories:
            print(f"directory\t{category}\t{directory}\t{files_by_dir[category][directory]}"
                  f"\t{lines_by_dir[category][directory]}\t{allowed_by_dir[category][directory]}"
                  f"\t{path_hits_by_dir[category][directory]}")
    print(f"files>=1MB {len(large)} total tracked {total}")
    for size, path, approved in sorted(large, reverse=True):
        print(f"large\t{size}\t{path}\t{'approved' if approved else 'blocker'}")

    for name in ("LICENSE", "NOTICE"):
        if not metadata.get(name, b"").strip():
            print(f"missing\t{name}")
            blockers += 1
    project = tomllib.loads(metadata.get("pyproject.toml", b"").decode()).get("project", {})
    if project.get("license") != "Apache-2.0":
        print("license\tpyproject.toml\texpected Apache-2.0")
        blockers += 1
    if public:
        identities = subprocess.check_output(
            [*git, "show", "-s", "--format=%an <%ae>%n%cn <%ce>", commit], text=True).splitlines()
        for role, identity in zip(("author", "committer"), identities, strict=True):
            if identity != PUBLIC_IDENTITY:
                print(f"identity\t{role}\texpected {PUBLIC_IDENTITY}")
                blockers += 1
    print(f"Release blockers: {blockers}")
    return int(bool(blockers))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--rev", default="HEAD", help="commit or tag to scan (default: HEAD)")
    parser.add_argument("--patterns", type=Path, default=os.environ.get(PATTERNS_ENV) or None,
                        help=f"lab-side TSV of private patterns (category, regex, note); default: ${PATTERNS_ENV}")
    parser.add_argument("--public", action="store_true", help="require the public author and committer identity")
    args = parser.parse_args()
    try:
        private = load_private_patterns(args.patterns) if args.patterns else None
        result = scan(args.repo, args.rev, private, args.public)

        import docs_lint

        problems = docs_lint.lint(args.repo, args.rev, private)
        print(f"docs_lint\t{docs_lint.EXEMPT}\texempt")
        for path, problem in problems:
            print(f"docs_lint\t{path}\t{problem}")
        return int(bool(result + len(problems)))
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(2, f"Cannot scan release tree: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
