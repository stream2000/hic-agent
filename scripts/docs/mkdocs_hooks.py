"""mkdocs hooks for the documentation site.

Some pages of the site live outside docs/ in the repository (the configuration, the registration fields, the
changelog, the contributing guide, and the library's own AUTHORING.md and MEASURE-DESIGN.md). They are added to the
site as they are, and every relative link between repository files is rewritten to the page it becomes on the site;
a link to a file that is not a page (a script, the Dockerfile, a Chinese mirror) becomes its plain text, so the same
Markdown reads on GitHub and builds with `mkdocs build --strict`.

The library folder is `assets/` of this checkout, or HICDOCS_ASSETS.
"""
from __future__ import annotations

import html
import os
import posixpath
import re
from pathlib import Path

from markdown.extensions.toc import slugify as _toc_slugify
from mkdocs.structure.files import File

ROOT = Path(__file__).resolve().parents[2]
ASSETS = Path(os.environ.get("HICDOCS_ASSETS") or ROOT / "assets")

# site page -> repository file (assets/ is the library folder)
IMPORTED = {
    "config.md": "CONFIG.md",
    "fields.md": "data/registry/FIELDS.md",
    "changelog.md": "CHANGELOG.md",
    "contributing.md": "CONTRIBUTING.md",
    "authoring.md": "assets/AUTHORING.md",
    "measure-design.md": "assets/MEASURE-DESIGN.md",
}
SITE_OF = {repo: site for site, repo in IMPORTED.items()}

LINK = re.compile(r"(!?)\[([^\]\n]*)\]\(([^)\s]+)\)")
CODE = re.compile(r"`[^`\n]*`")


def _disk(repo_path: str) -> Path:
    if repo_path.startswith("assets/"):
        return ASSETS / repo_path[len("assets/"):]
    return ROOT / repo_path


def _slugify(value, separator):
    """The toc slug, with `s` before one that starts with a digit: a numbered heading (5.1, 0.9.0) would otherwise give
    an anchor that starts with a digit, which reads as an issue number."""
    slug = _toc_slugify(value, separator)
    return "s" + separator + slug if slug[:1].isdigit() else slug


def on_config(config):
    config.mdx_configs.setdefault("toc", {})["slugify"] = _slugify
    return config


def on_files(files, config):
    for site, repo in IMPORTED.items():
        files.append(File.generated(config, site, abs_src_path=str(_disk(repo))))
    return files


def _repo_path(page) -> str:
    src = page.file.src_uri
    return IMPORTED.get(src, "docs/" + src)


def _site_target(repo_target: str, files) -> str | None:
    if repo_target in SITE_OF:
        return SITE_OF[repo_target]
    if repo_target.startswith("docs/"):
        uri = repo_target[len("docs/"):]
        f = files.get_file_from_path(uri)
        if f is not None and not f.inclusion.is_excluded():
            return uri
    return None


def _table_code(m):
    """Code in a table cell as one unbreakable span per word, so a narrow column wraps between words and never inside a
    name or after the hyphens of an option. A pipe written `\\|` (GitHub needs it in a table) is a plain pipe."""
    text = m.group(0)[1:-1].replace("\\|", "|")
    def word(w):  # escaped for HTML, and for Markdown, which still reads emphasis and links inside inline HTML
        w = html.escape(w, quote=False)
        for ch in "|_*[\\":
            w = w.replace(ch, "&#%d;" % ord(ch))
        return '<span class="nw">' + w + "</span>"
    return "<code>" + "".join(word(w) if w.strip() else w for w in re.split(r"(\s+)", text)) + "</code>"


def on_page_markdown(markdown, page, config, files):
    # The repository's own front matter (`status: current`, `source:`) is for its documentation lint, not for the site:
    # Material would draw `status` as a page status mark.
    page.meta.pop("status", None)
    page.meta.pop("source", None)
    here = posixpath.dirname(_repo_path(page))
    site_dir = posixpath.dirname(page.file.src_uri)

    def fix(m):
        bang, text, target = m.groups()
        if re.match(r"^[a-z][a-z0-9+.-]*:", target) or target.startswith(("#", "/")):
            return m.group(0)
        path, _, anchor = target.partition("#")
        repo_target = posixpath.normpath(posixpath.join(here, path))
        site = _site_target(repo_target, files)
        if site is None:
            return text if not bang else m.group(0)
        rel = posixpath.relpath(site, site_dir or ".")
        return f"{bang}[{text}]({rel}{'#' + anchor if anchor else ''})"

    out, in_fence = [], False
    for line in markdown.split("\n"):
        if line.lstrip().startswith(("```", "~~~")):
            in_fence = not in_fence
        if not in_fence and line.lstrip().startswith("|"):
            line = CODE.sub(_table_code, line)
        out.append(line if in_fence else LINK.sub(fix, line))
    return "\n".join(out)
