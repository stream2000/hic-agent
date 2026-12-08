#!/usr/bin/env python3
"""List the Chinese mirrors in docs/zh/ whose English source changed since they were translated.

docs/zh/MIRRORS.tsv has one row per mirror: zh_path, source_path (both relative to the repository root; asset
documents are read through the `assets` submodule), source_blob (a prefix of the source's git blob id when it was
translated) and translated (the date). A row is STALE when the source's current blob id does not start with the
recorded one, MISSING when either file is gone. Exit status 1 when any row is not OK.

    python3 scripts/docs/zh_status.py            # every row
    python3 scripts/docs/zh_status.py --stale    # only rows that need work

After updating a mirror, set its source_blob to the first 12 characters of `git hash-object <source>` and change the
blob id in the mirror's front matter and first note.
"""
import csv
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TSV = ROOT / "docs" / "zh" / "MIRRORS.tsv"


def blob(path: Path) -> str:
    out = subprocess.run(["git", "hash-object", str(path)], capture_output=True, text=True, check=True)
    return out.stdout.strip()


def main() -> int:
    only_stale = "--stale" in sys.argv[1:]
    with TSV.open(newline="") as fh:
        rows = [r for r in csv.DictReader(fh, delimiter="\t") if r.get("zh_path")]
    bad = 0
    for r in rows:
        zh, src = ROOT / r["zh_path"], ROOT / r["source_path"]
        if not zh.exists() or not src.exists():
            state = "MISSING"
        else:
            state = "OK" if blob(src).startswith(r["source_blob"].strip()) else "STALE"
        bad += state != "OK"
        if state != "OK" or not only_stale:
            print(f"{state:8} {r['translated']:10}  {r['zh_path']}  <-  {r['source_path']}")
    print(f"{len(rows)} mirrors, {bad} need work", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
