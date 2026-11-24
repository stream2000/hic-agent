"""Resolve missing assembly composition tracks by content, shared across workspaces."""
from collections import defaultdict
import fcntl
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from . import chromnames
from .schema import sha256_file, sha256_json
from .step_store import ContentStore

METHOD = "bioframe.frac_gc(mapped_only=True) on assembly bins (N excluded, all-N bins NaN)"
METHOD_VERSION = "bioframe-frac-gc-0.8-v1"

METHODS = {
    "gc": (METHOD, METHOD_VERSION),
    "at": ("1 - bioframe.frac_gc(mapped_only=True) on assembly bins (N excluded, all-N bins NaN)",
           "bioframe-frac-at-0.8-v1"),
    "cpg_oe": ("CpG count × non-N length / (C count × G count) within each assembly bin "
               "(Gardiner-Garden and Frommer 1987, zero denominator NaN)", "cpg-oe-v1"),
}


def declarations(spec, params):
    for item in spec.get("references", []):
        item = {"track": item} if isinstance(item, str) else item
        if all(params.get(name) == value for name, value in item.get("when", {}).items()):
            yield item


def registered(reference, size, track="gc"):
    paths = reference.get(track, {})
    return size in paths or str(size) in paths


def requested(spec, params, references, axes):
    """Yield each missing composition track requested by a job's reference and binning facts."""
    requirements = [item for item in declarations(spec, params) if item["track"] in METHODS]
    if not requirements:
        return []
    sizes = defaultdict(set)
    for assembly, bin_size in axes:
        if assembly in references and references[assembly].get("fasta"):
            bins = sizes[assembly]
            if bin_size is not None:
                bins.add(bin_size)
    return sorted({(item["track"], assembly, size)
                   for assembly, bins in sizes.items() for item in requirements
                   for size in ([item["bin_size"]] if "bin_size" in item else bins)
                   if not registered(references[assembly], size, item["track"])})


def track_identity(reference, bin_size, track="gc"):
    return {"fasta_sha256": reference["content"]["fasta"]["sha256"].removeprefix("sha256:"),
            # Preserve assembly order as it also determines the table's row order.
            "chromsizes": list(reference["chromsizes_lengths"].items()),
            "bin_size": bin_size, "method_version": METHODS[track][1]}


def cpg_oe(seq):
    seq = str(seq).upper()
    c, g = seq.count("C"), seq.count("G")
    return seq.count("CG") * (len(seq) - seq.count("N")) / (c * g) if c and g else float("nan")


def compute(reference, bin_size, scratch, track="gc"):
    """Call the track recipe with read-only indexes, or build indexes in scratch."""
    import bioframe
    import pandas as pd
    from pyfaidx import Fasta

    fasta = Path(reference["fasta"])
    fai = Path(reference.get("fai") or str(fasta) + ".fai")
    gzi = Path(str(fasta) + ".gzi")
    with fasta.open("rb") as stream:
        compressed = stream.read(2) == b"\x1f\x8b"
    if not fai.is_file() or (compressed and not gzi.is_file()):
        fai, gzi = scratch / "genome.fa.fai", scratch / "genome.fa.gzi"
    if compressed and fasta.suffix.lower() not in {".bgz", ".gz"}:
        # pyfaidx identifies BGZF by suffix, including when indexes were already available.
        alias = scratch / "genome.fa.bgz"
        alias.symlink_to(fasta)
        fasta = alias
    chromsizes = reference["chromsizes_lengths"]
    bins = bioframe.binnify(pd.Series(chromsizes, dtype="int64"), bin_size)
    with Fasta(fasta, indexname=fai, gzi_indexname=gzi, rebuild=False) as genome:
        # The FASTA may spell the table's chromosomes otherwise (hg19: the table b37's 1, X, the FASTA UCSC's chr1, chrX);
        # chr1 and 1 are one sequence when the lengths agree (chromnames), and the track keeps the table's names.
        in_fasta = chromnames.rename(list(chromsizes), {name: len(genome[name]) for name in genome.keys()}, chromsizes)
        records = {}
        for chrom, size in chromsizes.items():
            records[chrom] = genome[in_fasta.get(chrom, chrom)]
            if len(records[chrom]) != size:
                raise ValueError(f"Registered chromosome size disagrees with the FASTA for {chrom}: {size}")
        coords = ["chrom", "start", "end"]
        if track == "cpg_oe":
            values = [cpg_oe(records[chrom][start:end]) for chrom, start, end in bins[coords].itertuples(index=False)]
            return bins[coords].assign(cpg_oe=values)
        fractions = bioframe.frac_gc(bins, records, mapped_only=True)
        if track == "at":
            return fractions[coords].assign(at=1 - fractions["GC"])
        return fractions[coords + ["GC"]]


class ReferenceTracks:
    def __init__(self, cache):
        self.store = ContentStore(cache / "gc-tracks")
        self.tracks = {}

    def get(self, reference, bin_size, track="gc"):
        from .plan_freshness import content

        method, version = METHODS[track]
        identity = track_identity(reference, bin_size, track)
        key = sha256_json(identity)
        if key in self.tracks:
            path, record = self.tracks[key]
            return path, dict(record, status="reused")
        fasta = Path(reference["fasta"])
        if content(fasta).get("sha256") != identity["fasta_sha256"]:
            raise ValueError(f"FASTA is missing or does not match its registered SHA-256: {fasta}")
        entry = self.store.entry(key)
        entry.parent.mkdir(parents=True, exist_ok=True)
        name = f"{track}.{bin_size}.parquet"
        with entry.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            hit = self.store.find(key)
            if hit:
                saved, files = hit
                path, digest, status = files[name], saved["hashes"][name], "reused"
            else:
                with TemporaryDirectory(dir=entry.parent) as temp:
                    scratch = Path(temp)
                    data = scratch / "data"
                    data.mkdir()
                    compute(reference, bin_size, scratch, track).to_parquet(data / name, index=False)
                    digest = sha256_file(data / name)
                    # find() rejected this entry. Replace it under the same lock.
                    if entry.exists():
                        shutil.rmtree(entry)
                    self.store.put(key, data, identity)
                path, status = entry / "data" / name, "computed"
        record = {"bin_size": bin_size, "key": key, "fasta_sha256": identity["fasta_sha256"],
                  "sha256": digest, "method": method, "method_version": version}
        if track != "gc":
            record["track"] = track
        self.tracks[key] = path, record
        return path, dict(record, status=status)
