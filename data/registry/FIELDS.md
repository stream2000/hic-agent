# Registering a dataset

No dataset ships with HiCAgent: register your own. A dataset is one YAML file in a registry folder (`registry` in
the hicrun configuration, or `HICRUN_REGISTRY`; see `CONFIG.md`); its name is the file name without the extension.
People who know the data write it once, before asking questions, and update it only when the data change. hicrun
reads it directly and never edits it (`src/hicrun/data.py`).

hicrun reads the assembly, the samples with their condition, replicate, `paired_control`, contact map, unit fields,
strata (`cohort`, `batch`, `series`), registered feature files, `alignment_stats`, `defaults`, `contig_base`,
`external_sets` (when a measure declares `registered_inputs`), `genome_fasta`/`nuclear_chromosomes`, and the balancing
facts. The file facts (`size`, `mtime_ns`, `ctime_ns`, `ino`, `sha256`) are records for people and other tools: hicrun
keys each job on the files as they are on disk. A registration may carry extra metadata (provenance notes,
`perturbation_target`, `conditions`); hicrun does not read those, and `hic samples` shows them as written.

## A minimal registration

Two control and two treated samples, each one mcool:

```yaml
assembly: hg38                       # the reference assembly of the coordinates
species: Homo sapiens
samples:
  C1:
    condition: Control
    replicate: 1
    files:
      mcool:
        path: /data/hic/ctrl_rep1.mcool
        size: 1234567890             # bytes
        mtime_ns: 1731000000000000000
        ctime_ns: 1731000000000000000
        ino: 62282558961
        sha256: 3f5c…                 # 64 hex digits of the whole file
        resolutions:
          25000:
            chromsizes: {chr1: 248956422, chr2: 242193529}   # every chromosome of that resolution
            weight_columns: [weight]
  C2: {condition: Control, replicate: 2, files: {mcool: {…}}}
  T1: {condition: Treatment, replicate: 1, files: {mcool: {…}}}
  T2: {condition: Treatment, replicate: 2, files: {mcool: {…}}}
conditions:
  Control: {aliases: [untreated, WT]}
  Treatment: {aliases: [knockdown]}
defaults:
  reference_condition: Control
```

The file facts can be filled from the files themselves:

```python
import hashlib
import cooler, yaml
from pathlib import Path

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()

def mcool_record(path):
    path = Path(path)
    resolutions = {}
    for uri in cooler.fileops.list_coolers(str(path)):
        c = cooler.Cooler(f"{path}::{uri}")
        resolutions[int(c.binsize)] = {"chromsizes": {str(k): int(v) for k, v in c.chromsizes.items()},
                                       "weight_columns": [col for col in c.bins().columns if col == "weight"]}
    stat = path.stat()
    return {"path": str(path), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns,
            "ctime_ns": stat.st_ctime_ns, "ino": stat.st_ino,
            "sha256": sha256_file(path), "resolutions": resolutions}
```

## Fields

| Field | Meaning |
| --- | --- |
| `assembly`, `species`, `coordinate_system` | The reference assembly, the species, and the coordinate convention (zero-based, half-open) |
| `samples.<name>.condition` | The experimental condition. Give every sample a condition, or none (then each sample stands for itself). |
| `samples.<name>.replicate` | The replicate number; `null` when the sample is not a numbered replicate. Required. |
| `samples.<name>.paired_control` | Optional: the control sample this one was paired with in the experiment. Per-sample changes then use the pair; per-condition changes use the whole control group. `hic register --paired-control <sample>=<control>` writes it. |
| `samples.<name>.files.mcool`, `files.cool` | A cooler/mcool: whole-file `path`, `size`, `mtime_ns`, `sha256`; `resolutions.<bp>` with `chromsizes` and `weight_columns` (optionally `weight_attributes`, the balancing settings cooler stores). With one file per resolution under `files.mcool`, each `resolutions.<bp>` has its own `path` (or `uri`), `size`, `mtime_ns`, `sha256`. |
| `samples.<name>.files.hic` | A Juicer `.hic`: `path`, `size`, `mtime_ns`, `sha256`, `resolutions` (a list of bin sizes), `chromsizes`, `normalizations` (the vectors the file holds, for example `[KR, SCALE, VC, VC_SQRT]`). |
| `samples.<name>.files.features` | Optional annotation files by role (`tad`, `loop`), each a file record used where a measure accepts them. `hic register` records CustardPy calls as `hiccups_<norm>` (`loops/<norm>/merged_loops.bedpe`), `mustache_<scale>` (`loops/mustache/*.tsv`), Fit-Hi-C significant contacts (bin pairs, not loop calls) as `fithic_contacts_<bin>` (`loops/fithic/<bin>/*.merged.gz`), and Arrowhead domains as `arrowhead_<norm>_<bin>` (`TAD/<norm>/<bin>_blocks.bedpe`), with `algorithm`, `resolution`, and `normalization` where available. Re-registering preserves hand-added entries. |
| `samples.<name>.pipeline_outputs` | Optional `{folder name: path}` of the pipeline's own analyses beside the map, recorded by `hic register` from CustardPy sample folders (`Eigen`, `InsulationScore`, `TAD`, when non-empty). `hic samples` lists them; no measure reads them directly (the agent reads them as files alongside library results). |
| `samples.<name>.alignment_stats` | Optional mapping and pairing report (a file record): pairtools dedup stats, CustardPy `mapping_stats.txt`, or Juicer stats (`inter_30.txt` / `inter.txt` beside the `.hic`). `hic register` auto-detects these from `qc_report/` or `aligned/`; measures declaring `alignment_stats: true` (`library_batches`) and design QC checks read it (pairtools stats also provide orientation by distance). Other formats (e.g. HiC-Pro `.mpairstat`) are kept as written and not parsed. |
| `samples.<name>.biological_unit` | Optional independent biological unit (donor, animal, patient, or independent clone/differentiation); `hic register --replicates biological\|technical` writes it. Samples sharing a unit within a condition are averaged into one unit before testing (arithmetic mean, or geometric mean on log2 for log2-ratio effects; pairs of one unit are averaged the same way), and `n` counts units. Lookup order (`src/hicrun/data.py`): `unit`, `biological_unit`, `donor_id`, `donor`, `patient_id`, `study_sample`. With none set, each member of a `paired_control` pair is its own unit; otherwise each library counts as a unit and the design warns that no unit is registered (`units='pooled'` pools a condition's replicate libraries). Use `paired_control` to register a treated–control pair. Sources: Hurlbert 1984; Lazic 2010 (PMID 20074371); Lazic et al. 2018 (PMID 29617358); Zimmerman et al. 2021 (PMID 33531494). |
| `samples.<name>.batch` | Optional sequencing or library batch, one value or a list (`hic register --batch <sample>=<batch>` writes one value). A batch is not a pairing. Batches holding samples of both compared conditions act as blocks (stratified test, limma User's Guide §9.4.2, `~Block+Treatment`); when each batch holds only one condition, the design warns that batch and condition are confounded. |
| `samples.<name>.cohort` | Optional cohort, patient group, or study (one value, text or number). Two or more cohorts trigger a stratified test with per-cohort summary rows; samples without one form their own unlabeled stratum. |
| `samples.<name>.perturbation_target`, `perturbation_agent` | Optional: what was perturbed (gene symbols, `[none]` for a control) and with what; `perturbation_target_evidence` records where it comes from. Not read by hicrun. |
| top-level `series` | Optional time-course definition: `series: {by: <sample field>, time: <sample field>, source: <GEO/Methods>}`. Samples sharing `by` across two or more `time` values form a series (`within: series`, `level: series`, and trend ordering for ≥3 numeric time points). States study design only; carries no analysis or result. |
| `genome_fasta`, `nuclear_chromosomes` | Optional assembly overrides: a FASTA with `.fai` (alias `fasta`) used to compute GC when no bin-size GC table exists, and the nuclear chromosome list fallback for non-numbered chromosomes (otherwise read from `<references>/<assembly>/`). |
| `contig_base` | Optional: `{<contig>: <assembly chromosome>}` for contigs on an assembly chromosome's coordinates (`{chrXmat: chrX, chrXpat: chrX}`). hicrun passes the mapping to recipes for chromosome scopes, reference coordinates, counting between homologs and reading reference-coordinate sites on the phased copies. |
| `conditions.<name>` | Optional condition metadata (`aliases`, `members`) for people and external tools; hicrun derives condition names from each sample's `condition`. |
| `defaults` | Dataset-wide values by name. hicrun reads `map_normalization` (how the stored values are normalized; a sample's own value wins) and `hic samples` shows the rest. |
| `external_sets.<name>` | Preregistered external files (peaks, sites, tracks). `hic samples` lists them by name and path, and measures declaring `registered_inputs` match them by `type`, `declare.role`, and `declare.assembly`. |

**Balancing attributes (`weight_attributes`).** Copy them as cooler stores them; a per-chromosome value (`cooler balance
--cis-only`, as nf-core/hic writes it) is a list in the file's chromosome order. A NaN is written as `null` or left as
`.nan`. hicrun reads `converged`: a layer recorded as not converged, for the whole genome or for some chromosomes, is
said in the call's notes, and the measure's own facts say which weights it read. Every map a measure reads with ICE
weights is checked first (`map_weights`); a map whose weights are unusable or unconverged in the chosen chromosomes is
balanced again once on a copy, and every job reads that copy. The registered file is never changed.

A sample's contact map is the first of `mcool`, `cool` and `hic` its `files` hold.
