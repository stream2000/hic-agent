#!/usr/bin/env bash
# Build the documentation site (mkdocs.yml, docs/) into a folder.
#
#   scripts/docs/build_site.sh <output folder> [--assets <library checkout>]
#
# Makes a virtual environment once (HICDOCS_VENV, default ${XDG_CACHE_HOME:-$HOME/.cache}/hicagent-docs-venv; with
# uv when it is on PATH, else python3 -m venv), installs requirements-docs.txt into it and runs `mkdocs build --strict`.
# The library's AUTHORING.md and MEASURE-DESIGN.md are read from assets/ of this checkout, or from --assets. The output
# folder is emptied first.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
out=""
assets="$here/assets"
while [ $# -gt 0 ]; do
  case "$1" in
    --assets) assets="$2"; shift 2 ;;
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
    *) out="$1"; shift ;;
  esac
done
[ -n "$out" ] || { echo "build_site.sh: give the output folder" >&2; exit 2; }
[ -f "$assets/AUTHORING.md" ] || { echo "build_site.sh: no AUTHORING.md in $assets (init the assets submodule, or give --assets)" >&2; exit 2; }
venv="${HICDOCS_VENV:-${XDG_CACHE_HOME:-$HOME/.cache}/hicagent-docs-venv}"
if [ ! -x "$venv/bin/mkdocs" ]; then
  if command -v uv >/dev/null; then
    uv venv -q "$venv"
    uv pip install -q --python "$venv/bin/python" -r "$here/requirements-docs.txt"
  else
    python3 -m venv "$venv"
    "$venv/bin/pip" install -q -r "$here/requirements-docs.txt"
  fi
fi
mkdir -p "$out"
out="$(cd "$out" && pwd)"
cd "$here"
NO_MKDOCS_2_WARNING=1 HICDOCS_ASSETS="$assets" "$venv/bin/mkdocs" build --strict --clean -d "$out"
# Not served: the theme's 404 page (absolute links; the web server answers 404s), the sitemap and the JavaScript source maps
rm -f "$out/404.html" "$out/sitemap.xml" "$out/sitemap.xml.gz"
find "$out" -name '*.js.map' -delete
echo "build_site.sh: $out"
