# Registering a dataset

No dataset ships with HiCAgent: register your own. A dataset is one YAML file in a registry folder (`registry` in
the hicrun configuration, or `HICRUN_REGISTRY`; see `CONFIG.md`); its name is the file name without the extension.
People who know the data write it once, before asking questions, and update it only when the data change. hicrun
reads it directly and never edits it (`src/hicrun/data.py`).

hicrun reads the assembly, the samples with their condition, replicate, `paired_control`, contact map, unit fields
and strata (`cohort`, `batch`, `series`), registered feature files, `defaults` and the balancing facts. The file facts
(`size`, `mtime_ns`, `ctime_ns`, `ino`, `sha256`) are records for people and other tools: hicrun keys each job on the
files as they are on disk. A registration may carry more (where the data came from, how the files were made,
`external_sets`, `perturbation_target`); hicrun does not read those, and
`hic samples` shows them as written.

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
| `samples.<name>.files.mcool`, `files.cool` | A cooler/mcool: whole-file `path`, `size`, `mtime_ns`, `sha256`; `resolutions.<bp>` with `chromsizes` and `weight_columns` (optionally `weight_attributes`, the balancing settings cooler stores). With one `.cool` per resolution, each `resolutions.<bp>` has its own `path`, `size`, `mtime_ns`, `sha256`. |
| `samples.<name>.files.hic` | A Juicer `.hic`: `path`, `size`, `mtime_ns`, `sha256`, `resolutions` (a list of bin sizes), `chromsizes`, `normalizations` (the vectors the file holds, for example `[KR, SCALE, VC, VC_SQRT]`). |
| `samples.<name>.files.features` | Optional annotation files the dataset brings, by role (`tad`, `loop`), each a file record; registered calls are used where a measure can read them. `hic register` records a CustardPy sample folder's loop calls as `hiccups_<norm>` (`loops/<norm>/merged_loops.bedpe`), `mustache_<scale>` (`loops/mustache/*.tsv`), Fit-Hi-C's significant contacts (bin pairs, not loop calls) as `fithic_contacts_<bin>` (`loops/fithic/<bin>/*.merged.gz`), and Arrowhead's contact domains as `arrowhead_<norm>_<bin>` (`TAD/<norm>/<bin>_blocks.bedpe`), each with `algorithm`, and `resolution` and `normalization` where the folder says them. Registering again keeps feature files added by hand. |
| `samples.<name>.pipeline_outputs` | Optional `{folder name: path}` of the pipeline's own analyses beside the map, which `hic register` records from a CustardPy sample folder (cooler and Juicer branches): `Eigen` (compartments), `InsulationScore` (insulation scores and boundaries), `TAD` (Arrowhead domains), each a folder that holds a file. `hic samples` lists them; no measure reads them: the agent reads them as files to set the lab's results beside the library's. |
| `samples.<name>.alignment_stats` | Optional mapping and pairing report, a file record: pairtools dedup stats, CustardPy `mapping_stats.txt`, or Juicer's statistics (`inter_30.txt` beside `inter_30.hic`, `inter.txt` beside `inter.hic`). `hic register` records it from a CustardPy sample folder's `qc_report/` (`pairtools_dedup.stats.txt`, else `mapping_stats.txt`), else from the Juicer statistics beside a map in `aligned/`; a measure that declares `alignment_stats: true` (`library_batches`) gets its path, and pairtools stats also give pair orientation by distance. Other formats (HiC-Pro `.mpairstat`) are kept as written and not read. |
| `samples.<name>.biological_unit` | Optional: the independent biological unit the sample comes from (donor, animal, patient, independently derived clone or differentiation). Samples sharing a value are not independent: a comparison averages them into one unit before testing (the mean on the measure's scale, on log2 for a log2-ratio effect; for a paired design the mean of the unit's pair differences), counts n in units and names the unit in its design. When the field is absent hicrun reads, in this order, a donor-type field the registry already has: `donor`, `donor_id`, `individual`, `individual_id`, `patient`, `patient_id`, `animal`, `animal_id`, `subject`, `subject_id`. With none of them each library is its own unit, and the design says so (`units='pooled'` pools a condition's replicate libraries). A treated and a control sample of one unit are a pair, as a `paired_control` makes one. A technical replicate (`biological_replicate_status: technical` with one `source_samples`) is its source's unit; a pooled or merged map compared beside the maps it was made of is no unit and is left out of the test. Sources: Hurlbert 1984; Lazic 2010 (PMID 20074371); Lazic et al. 2018 (PMID 29617358); Zimmerman et al. 2021 (PMID 33531494). |
| `samples.<name>.batch` | Optional sequencing or library batch, one value or a list. `hic register --batch <sample>=<batch>` writes one value. A batch is not a pairing. A batch that holds samples of both compared conditions is a block of the design: the test compares the conditions inside each batch and combines them, as for `cohort` (limma User's Guide §9.4.2, design `~Block+Treatment`). When each batch holds one condition only, the design says that batch and condition cannot be separated. |
| `samples.<name>.cohort` | Optional: the cohort, patient group or sequencing study a sample belongs to (one value, text or number). A comparison whose samples show two or more cohorts is tested within each cohort and the cohorts are combined (a stratified test), and the summary also gives one row per cohort; a sample without one is its own stratum and the row says so. |
| `samples.<name>.perturbation_target`, `perturbation_agent` | Optional: what was perturbed (gene symbols, `[none]` for a control) and with what; `perturbation_target_evidence` records where it comes from. Not read by hicrun. |
| top-level `series` | Optional: how the registry's time courses were made. `series: {by: <sample field>, time: <sample field>, source: <the GSE/GSM records or the Methods section>}`. Samples that share a `by` value and have two or more different `time` values form one series; a comparison can be made within each series (`within: series`). Every sample of a group that has any time must have one. States how the data were made only; it carries no analysis or result. |
| `contig_base` | Optional: `{<contig>: <assembly chromosome>}` for contigs on an assembly chromosome's coordinates (`{chrXmat: chrX, chrXpat: chrX}`). hicrun passes the mapping to recipes for chromosome scopes, reference coordinates, counting between homologs and reading reference-coordinate sites on the phased copies. |
| `conditions.<name>` | `aliases` used in requests, and optionally `members` (which may overlap other groups). Without `conditions`, each sample's `condition` is used without aliases. |
| `defaults` | Dataset-wide values by name. hicrun reads `map_normalization` (how the stored values are normalized; a sample's own value wins) and `hic samples` shows the rest. |
| `external_sets.<name>` | Preregistered external files (peaks, sites, tracks); `hic samples` lists them by name with their path. |

**Balancing attributes (`weight_attributes`).** Copy them as cooler stores them; a per-chromosome value (`cooler balance
--cis-only`, as nf-core/hic writes it) is a list in the file's chromosome order. A NaN is written as `null` or left as
`.nan`. hicrun reads `converged`: a layer recorded as not converged, for the whole genome or for some chromosomes, is
said in the call's notes, and the measure's own facts say which weights it read. Every map a measure reads with ICE
weights is checked first (`map_weights`); a map whose weights are unusable or unconverged in the chosen chromosomes is
balanced again once on a copy, and every job reads that copy. The registered file is never changed.

A sample's contact map is the first of `mcool`, `cool` and `hic` its `files` hold.
