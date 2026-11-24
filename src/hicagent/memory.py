"""How much memory one job needs, for the executor's admission and the plan page.

A job's need is a function of what it reads, evaluated from facts the compiler and the executor already have: the
matrices bound into the job (how many) and the largest chromosome it reads, in bins at the matrix's resolution
(`chrom_bins`: the chromosomes of the step's `chroms` when it names some, else every chromosome of the matrix; a step
whose `region` (and `region2`) names a stretch of a chromosome reads that stretch, so its bins count). An operator
declares it in its registration (`memory:` beside `impl`, or a container's `memory:`):

    memory:
      gb: 0.5                     # the fixed part (the worker and its imports)
      per_matrix_gb: 1.5          # for each matrix held at once (reading a cooler: pixel chunks, bins, weights)
      per_chrom_bin_gb: 2.0e-5    # and per bin of the largest chromosome read, for each matrix held at once
      dense_copies: 4             # and this many dense float64 matrices of the largest chromosome (bins^2 x 8 bytes),
                                  # for each matrix held at once (a tool that reads a chromosome as a dense table)
      matrices_at_once: 1         # how many of the job's matrices it holds at once (default: all it binds)
      by_format:                  # for a job whose matrices are all in these formats (matrix_format; no fact: cooler),
        juicer_hic: {gb: 0.4, dense_copies: 12}   # this form instead (a container that runs only on a .hic)
      per_pixel_gb: 3.0e-8        # and per stored (non-zero) pixel of the largest cooler read, for each matrix held at
                                  # once (a tool that reads a matrix's pixels into memory: cooler balance in memory)
      through_tables: true        # a job that reads tables made from matrices (a figure of a region's pixel table):
                                  # its units are those of the matrices the tables were made from, over the stretch
                                  # the step that made them read (the tables' provenance), not 0
      basis: what was measured, where

or a fixed `peak_gb` (the older form, still read). Neither enters the operator's version: memory changes whether jobs
fit side by side, not what they compute. A `memory:` that gives none of these (only a container's `java_heap_gb`, the
heap its Java commands are started with) says nothing about the job's size: the job is counted by UNDECLARED, as an
operator without a declaration (coverage wave Q04 and Q07: reference_drf and the custardpy insulation, which declared
only a heap, were counted 0 GB, and 15 jobs of 2.4-2.8 GB were started in 16 GiB).

Memory charged to the same limit that is not the engine's own (what `outside_gb` reads from the cgroup: files on a
tmpfs, which cannot be reclaimed, and the processes of the unit outside the engine's own tree, such as an agent session)
is counted beside the jobs.

An operator that declares nothing is not counted as 0: it gets UNDECLARED, the same form with constants above every
undeclared operator measured in the coverage wave (impl/post-release/coverage-wave/fix/owners/run-memory/REPORT.md).
Once a job of an operator has finished, its measured peak (the receipt's peak_rss_kb, command_peak_rss_kb and
children_peak_rss_kb), per unit of what it read and with HEADROOM, raises the estimate of that operator's later jobs
when it is more than the declaration or the default (Learned); it never lowers one.
"""
from __future__ import annotations

import os
from pathlib import Path

from . import chromnames

KB_PER_GB = 2 ** 20
HEADROOM = 1.25
# An operator with no declaration: 1.1 GB for a job that reads no matrix, 3.0 GB for one that reads matrices (held one
# at a time: most operators walk their matrices). Measured 2026-11-21 under a 96 GiB cap (run-memory REPORT.md): the
# table-only jobs peaked at 0.30-0.62 GB, the matrix-reading undeclared ones (expected, contact_decay, split_half,
# matrix_qc, insulation) at 0.29-2.79 GB, on hg38 at 5-100 kb and DT40 at 100 kb. Over the coverage wave's finished
# runs (memory sweep, owners/memory-sweep/TABLE.tsv) table-only jobs reached 0.74-1.04 GB (pair_contrast, decay_ratio,
# decay_bin_values, plot_pairs), so the table-only part is 1.1 GB; a matrix-reading job stays at 3.0 GB.
UNDECLARED = {"gb": 1.1, "per_matrix_gb": 1.9, "matrices_at_once": 1,
              "basis": "no declaration: the engine's default for an undeclared operator, above every measured one"}


def _value(fact):
    return fact.get("value", fact) if isinstance(fact, dict) else fact


def _stretch_bins(params, lengths, size):
    """Bins of the longest stretch the step's `region` / `region2` names (chrom:start-end in bp, commas allowed, or a
    whole chromosome; the chromosome with or without chr), or None when the step names no region of this matrix."""
    spans = []
    for key in ("region", "region2"):
        text = params.get(key)
        if not isinstance(text, str) or not text:
            continue
        chrom, _, span = text.replace(",", "").partition(":")
        name = chrom if chrom in lengths else next((c for c in lengths if chromnames.key(c) == chromnames.key(chrom)), None)
        start, _, end = span.partition("-")
        if name is None or (span and not (start.isdigit() and end.isdigit())):
            return None
        start, end = (int(start), min(int(end), lengths[name])) if span else (0, lengths[name])
        spans.append(-(-end // size) - start // size)
    return max(spans) if spans else None


def units(store, step, bound, operator=None):
    """What a job reads that its memory scales with: {'matrices': n, 'chrom_bins': bins of the largest chromosome
    read (or of the region the step reads), 'formats': [...]}. `bound` is the job's {slot: [object ids]}. With an
    operator whose declaration says `through_tables`, a bound table counts the matrices it was made from (its
    provenance: the inputs and params of the step that wrote it), each matrix once. With an operator whose declaration
    has `per_pixel_gb`, 'pixels' is the largest stored-pixel count (nnz) of the cooler matrices read; only then are
    their files opened."""
    memory = declaration(operator) or {}
    through = bool(memory.get("through_tables"))
    per_pixel = any("per_pixel_gb" in form for form in [memory, *(memory.get("by_format") or {}).values()])
    seen = {}

    def walk(params, ids, depth):
        wanted = set(params.get("chroms") or [])
        for oid in ids:
            try:
                record = store.get(oid) or {}
            except FileNotFoundError:
                if not depth:
                    raise
                continue   # an input of a table's provenance that this workspace no longer holds
            facts = record.get("facts", {})
            binning, reference = _value(facts.get("binning") or {}), _value(facts.get("reference") or {})
            size = (binning or {}).get("bin_size")
            chroms = (reference or {}).get("chroms")
            if size and chroms:
                lengths = dict((name, length) for name, length in chroms)
                bins = _stretch_bins(params, lengths, size)
                if bins is None:
                    picked = [length for name, length in chroms if not wanted or name in wanted] or \
                             [length for _, length in chroms]
                    bins = -(-max(picked) // size)
                fmt = _value(facts.get("matrix_format") or {}) or "cooler"
                old = seen.get(oid)
                seen[oid] = (max(bins, old[0]) if old else bins, fmt)
            elif through and depth < 4:
                made = record.get("provenance") or {}
                walk(made.get("params") or {}, [i for ids_ in (made.get("inputs") or {}).values() for i in ids_],
                     depth + 1)

    walk(step.get("params", {}), [oid for ids in bound.values() for oid in ids], 0)
    found = {"matrices": len(seen), "chrom_bins": max((b for b, _ in seen.values()), default=0),
             "formats": sorted({f for _, f in seen.values()})}
    if per_pixel:
        found["pixels"] = max((stored_pixels(store, oid) for oid, (_, fmt) in seen.items() if fmt == "cooler"),
                              default=0)
    return found


def stored_pixels(store, object_id):
    """The number of stored (non-zero) pixels of a cooler matrix: the `nnz` attribute of its HDF5 group (the
    resolution's group inside an .mcool). 0 when the object's file is not a cooler (a .hic, a dense text matrix)."""
    import h5py

    item = store.resolve(object_id)
    try:
        with h5py.File(item.path, "r") as handle:
            return int(handle[item.internal or "/"].attrs.get("nnz", 0))
    except (OSError, KeyError):
        return 0


def declaration(operator):
    """The operator's own memory declaration (registration `memory:`, else its container's), or None."""
    if operator is None:
        return None
    own = (operator.spec or {}).get("memory")
    if own:
        return own
    container = getattr(operator, "container", None)
    return getattr(container, "memory", None) or None


SCALING = {"per_matrix_gb", "per_chrom_bin_gb", "dense_copies", "per_pixel_gb"}
SIZED = SCALING | {"peak_gb", "gb"}
DENSE_BYTES = 8   # one float64 cell of a dense chromosome matrix


def sized(memory, measured_units=None):
    """The declaration that says how large this job is, else None (no declaration, or only a Java heap): its
    `by_format` form when every matrix the job reads is in a format it names, else the rest of it."""
    if not memory:
        return None
    formats = (measured_units or {}).get("formats") or []
    forms = memory.get("by_format") or {}
    if formats and all(f in forms for f in formats):
        chosen = [forms[f] for f in formats]
        return max(chosen, key=lambda form: from_declaration(form, measured_units))
    return memory if SIZED & memory.keys() else None


def from_declaration(memory, measured_units):
    """GB a job needs by a declaration and the job's units: the fixed part, plus for each matrix it holds at once a
    per-matrix part, a part per bin of the largest chromosome read, its dense copies of that chromosome and a part per
    stored pixel of the largest cooler read; a bare
    peak_gb is that number for every job."""
    if memory.get("peak_gb") is not None and not (SCALING & memory.keys()):
        return float(memory["peak_gb"])
    held = measured_units["matrices"] if memory.get("matrices_at_once") is None else \
        min(measured_units["matrices"], memory["matrices_at_once"])
    bins = measured_units["chrom_bins"]
    each = (float(memory.get("per_matrix_gb", 0)) + float(memory.get("per_chrom_bin_gb", 0)) * bins
            + float(memory.get("dense_copies", 0)) * bins * bins * DENSE_BYTES / 2 ** 30
            + float(memory.get("per_pixel_gb", 0)) * measured_units.get("pixels", 0))
    return float(memory.get("gb", 0)) + held * each


def measured_gb(row):
    """A finished job's measured peak in GB: its worker's own peak, plus the largest image command and the largest
    pool child it ran (they run beside the worker). None when the job was not measured (reused, restored)."""
    parts = [row.get(key) for key in ("peak_rss_kb", "command_peak_rss_kb", "children_peak_rss_kb")]
    if parts[0] is None or row.get("peak_rss_scope") == "worker":
        return None
    return sum(p or 0 for p in parts) / KB_PER_GB


class Learned:
    """Per operator (and method): the largest measured GB per unit of its finished jobs in this run."""

    def __init__(self):
        self.per_unit, self.fixed = {}, {}

    @staticmethod
    def key(step):
        return step.get("operator") or step.get("script"), (step.get("params") or {}).get("method")

    @staticmethod
    def scale(measured_units):
        # an operator that declares per stored pixel scales with the pixels of the matrix it reads, not with the bins
        # times every matrix bound (a balance's like matrices lend only their settings: scaled by bins x matrices, the
        # 1.05 GB balance of one 100 kb matrix made a pooled 25 kb reference with 7 like matrices count 42 GB in
        # coverage wave Q12, which then ran alone)
        if measured_units.get("pixels"):
            return measured_units["pixels"]
        return max(measured_units["chrom_bins"], 1) * max(measured_units["matrices"], 1)

    def observe(self, step, measured_units, gb):
        key = self.key(step)
        self.fixed[key] = max(self.fixed.get(key, 0.0), gb)
        if measured_units["chrom_bins"]:
            self.per_unit[key] = max(self.per_unit.get(key, 0.0), gb / self.scale(measured_units))

    def estimate(self, step, measured_units):
        key = self.key(step)
        if key not in self.fixed:
            return None
        if measured_units["chrom_bins"] and key in self.per_unit:
            return self.per_unit[key] * self.scale(measured_units) * HEADROOM
        return self.fixed[key] * HEADROOM


def job_gb(operator, step, measured_units, learned=None):
    """(GB, source) for one job: its operator's declaration, else the undeclared default; raised to what this run
    measured of the operator's finished jobs (scaled to this job's units) when that is more. What was measured only
    raises an estimate: one small finished job does not make its siblings count for less. Source is 'declared',
    'default' or 'measured'."""
    memory = sized(declaration(operator), measured_units)
    gb, source = from_declaration(memory or UNDECLARED, measured_units), "declared" if memory else "default"
    seen = learned.estimate(step, measured_units) if learned else None
    return (seen, "measured") if seen is not None and seen > gb else (gb, source)


def tree_rss_kb(pid):
    """Resident kB of a process and all its descendants (Linux /proc; 0 for a process that is gone)."""
    return sum(_rss_kb(current) for current in descendants(pid))


def limiting_cgroup():
    """The cgroup v2 directory whose memory.max is this process's limit (the smallest on its path), or None."""
    try:
        path = Path("/sys/fs/cgroup") / open("/proc/self/cgroup").read().strip().split("::", 1)[-1].lstrip("/")
    except OSError:
        return None
    best, smallest = None, None
    for directory in [path, *path.parents]:
        try:
            value = (directory / "memory.max").read_text().strip()
        except OSError:
            value = "max"
        if value != "max" and (smallest is None or int(value) < smallest):
            best, smallest = directory, int(value)
        if directory == Path("/sys/fs/cgroup"):
            break
    return best


def outside_gb(cgroup=None, own=None):
    """GB charged to the limiting cgroup that is not this engine's: files written to a tmpfs (memory.stat shmem; they
    cannot be reclaimed, e.g. a work directory under /run/user) and the resident memory of the cgroup's processes
    outside this process's own tree (an agent session, a launcher). 0 when there is no limiting cgroup."""
    cgroup = cgroup if cgroup is not None else limiting_cgroup()
    if cgroup is None:
        return 0.0
    shmem = 0
    try:
        shmem = next((int(line.split()[1]) for line in (cgroup / "memory.stat").read_text().splitlines()
                      if line.startswith("shmem ")), 0)
    except (OSError, ValueError):
        pass
    mine = descendants(own if own is not None else os.getpid())
    others = 0
    for directory, _, files in os.walk(cgroup):
        if "cgroup.procs" not in files:
            continue
        try:
            pids = [int(x) for x in open(os.path.join(directory, "cgroup.procs")).read().split()]
        except (OSError, ValueError):
            continue
        for pid in pids:
            if pid not in mine:
                others += _rss_kb(pid)
    return shmem / 2 ** 30 + others / KB_PER_GB


def _rss_kb(pid):
    try:
        with open(f"/proc/{pid}/status") as handle:
            return next((int(line.split()[1]) for line in handle if line.startswith("VmRSS:")), 0)
    except (OSError, ValueError):
        return 0


def descendants(pid):
    """A process and all its descendants (Linux /proc)."""
    found, todo = set(), [pid]
    while todo:
        current = todo.pop()
        if current in found:
            continue
        found.add(current)
        try:
            for task in os.listdir(f"/proc/{current}/task"):
                with open(f"/proc/{current}/task/{task}/children") as handle:
                    todo.extend(int(child) for child in handle.read().split())
        except (OSError, ValueError):
            continue
    return found
