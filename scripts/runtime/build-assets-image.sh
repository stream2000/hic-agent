#!/usr/bin/env bash
# Build the hicagent-assets SIF (images.yaml of the light set) from an activated Python 3.12 environment satisfying
# assets/sets/light/images/hicagent-assets.environment.yml.
# Requires Apptainer and conda-pack. Build files use TMPDIR. Usage: build-assets-image.sh OUTPUT.sif
set -euo pipefail
output=${1:?usage: build-assets-image.sh OUTPUT.sif}
prefix=${CONDA_PREFIX:?activate the assets Conda environment first}
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
base=docker://ubuntu@sha256:73b999393d07f2bf65a40373778a44dc9a6d54ad7718d29247d8ff9413c4d6a8
output=$(realpath -m "$output")
ap=${APPTAINER:-apptainer}
pack=${CONDA_PACK:-conda-pack}
[[ ! -e $output && ! -e $output.json ]]
mkdir -p "$(dirname "$output")"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
"$ap" build --sandbox "$work/root" "$base"
mkdir -p "$work/root/opt/hicagent-assets" "$work/root/opt/hicagent-runtime"
"$pack" -p "$prefix" -d /opt/hicagent-assets --format tar --ignore-editable-packages -o "$work/env.tar"
tar -xf "$work/env.tar" -C "$work/root/opt/hicagent-assets"
mkdir -p "$work/root/usr/share/fonts"
for fonts in /usr/share/fonts/opentype/noto /usr/share/fonts/truetype/dejavu; do
    if [[ -d $fonts ]]; then cp -r "$fonts" "$work/root/usr/share/fonts/"; fi
done
"$ap" build "$work/assets.sif" "$work/root"
"$ap" exec --containall --no-home --no-mount hostfs,bind-paths,cwd \
    --env OPENBLAS_NUM_THREADS=1,NUMBA_CACHE_DIR=/tmp/numba "$work/assets.sif" /opt/hicagent-assets/bin/python -c '
import sys
from importlib.metadata import version
assert sys.version_info[:2] == (3, 12), sys.version
import cooler, cooltools, numpy, pandas, pyarrow, scipy, skimage, bioframe, yaml, threadpoolctl, hicreppy
import matplotlib
assert cooler.__version__ == "0.9.3" and cooltools.__version__ == "0.7.0"
assert pandas.__version__ == "2.3.3"
assert tuple(map(int, numpy.__version__.split(".")[:2])) < (2, 1)
print(sys.version)
print({p: version(p) for p in ("cooler", "cooltools", "numpy", "pandas", "scipy", "pyarrow", "hicreppy", "matplotlib")})
'
"$prefix/bin/python" - "$work/assets.sif" "$output" "$base" "$root/assets/sets/light/images/hicagent-assets.environment.yml" <<'PY'
import hashlib
import json
from pathlib import Path
import sys

image, output, base, manifest = sys.argv[1:]
def sha256(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()

record = {"id": "hicagent-assets", "path": Path(output).name, "size": Path(image).stat().st_size,
          "sha256": sha256(image), "base": base, "environment_sha256": sha256(manifest),
          "python": "/opt/hicagent-assets/bin/python"}
Path(image + ".json").write_text(json.dumps(record, indent=2) + "\n")
PY
mv "$work/assets.sif" "$output"
mv "$work/assets.sif.json" "$output.json"
cat "$output.json"
