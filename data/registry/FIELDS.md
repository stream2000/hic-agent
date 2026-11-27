# Registering a dataset

No dataset ships with HiCAgent: register your own. A dataset is one YAML file in a registry folder (`registry` in
the hicrun configuration, or `HICRUN_REGISTRY`; see `CONFIG.md`); its name is the file name without the extension.
People who know the data write it once, before asking questions, and update it only when the data change. hicrun
reads it directly and never edits it (`src/hicrun/data.py`).

This page was written for the old engine, which read the same registrations. hicrun reads the assembly, the samples
with their condition, replicate, `paired_control`, files, unit fields and strata (`cohort`, `batch`, `series`),
registered feature files, and the weight notes. It does not read `contig_base`, `external_sets`,
`perturbation_target` or `alignment_stats`; where the text below says what "the engine" checks at compile or puts on
a plan, that describes the old engine.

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
        ctime_ns: 1731000000000000000 # with ino: lets a plan take sha256 on a stat match (below)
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
import cooler, yaml
from pathlib import Path
from hicagent.schema import sha256_file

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
| `samples.<name>.paired_control` | Optional: the control sample this one was paired with in the experiment. Per-sample changes then use the pair; per-condition changes use the whole control group. |
| `samples.<name>.files.mcool` | A cooler/mcool: whole-file `path`, `size`, `mtime_ns`, `sha256`; `resolutions.<bp>` with `chromsizes` and `weight_columns` (optionally `weight_attributes`, the balancing settings cooler stores). With one `.cool` per resolution, each `resolutions.<bp>` has its own `path`, `size`, `mtime_ns`, `sha256`. |
| `samples.<name>.files.hic` | A Juicer `.hic`: `path`, `size`, `mtime_ns`, `sha256`, `resolutions` (a list of bin sizes), `chromsizes`, `normalizations` (the vectors the file holds, for example `[KR, SCALE, VC, VC_SQRT]`). How it is read: `docs/reference/hic-input.md`. |
| `samples.<name>.files.juicer_dense` | Juicer dense intra-chromosomal matrices: `normalization`, optional `what` (`observed`), and `resolutions.<bp>` with `chromsizes` and `files.<chrom>` records (`path`, `size`, `mtime_ns`, `sha256`). |
| `samples.<name>.files.features` | Optional annotation files the dataset brings, by role (`tad`, `loop`), each a file record; registered calls are used where a measure can read them. |
| `samples.<name>.alignment_stats` | Optional mapping and pairing reports (pairtools stats, Juicer `inter.txt`, HiC-Pro `.mpairstat`, CustardPy `mapping_stats.txt`), as a file record or a list. |
| `samples.<name>.biological_unit` | Optional: the independent biological unit the sample comes from (donor, animal, patient, independently derived clone or differentiation). Samples sharing a value are not independent: a comparison averages them into one unit before testing (the mean on the measure's scale, on log2 for a log2-ratio effect; for a paired design the mean of the unit's pair differences), counts n in units and names the unit on the plan's design. When the field is absent the engine reads, in this order, a donor-type field the registry already has: `donor`, `donor_id`, `individual`, `individual_id`, `patient`, `patient_id`, `animal`, `animal_id`, `subject`, `subject_id`. With none of them each sample is its own unit, and the design says so. A treated and a control sample of one unit are a pair, as a `paired_control` makes one. A technical replicate (`biological_replicate_status: technical` with one `source_samples`) is its source's unit; a pooled or merged map compared beside the maps it was made of is no unit and is left out of the test. Sources: Hurlbert 1984; Lazic 2010 (PMID 20074371); Lazic et al. 2018 (PMID 29617358); Zimmerman et al. 2021 (PMID 33531494). |
| `samples.<name>.batch` | Optional sequencing or library batch, one value or a list. A batch is not a pairing. A batch that holds samples of both compared conditions is a block of the design: the test compares the conditions inside each batch and combines them, as for `cohort` (limma User's Guide §9.4.2, design `~Block+Treatment`). When each batch holds one condition only, the design says that batch and condition cannot be separated. |
| `samples.<name>.cohort` | Optional: the cohort, patient group or sequencing study a sample belongs to (one value, text or number). A comparison whose samples show two or more cohorts is tested within each cohort and the cohorts are combined (a stratified test), and the summary also gives one row per cohort; a sample without one is its own stratum and the row says so. |
| `samples.<name>.perturbation_target`, `perturbation_agent` | Optional: what was perturbed (gene symbols, `[none]` for a control) and with what; `perturbation_target_evidence` records where it comes from. |
| `samples.<name>.<time field>`, top-level `time_axis` | Optional time axis: `time_axis: {field: treatment_duration_hours, unit: h}` names the sample field that holds each sample's time. Only samples with a value lie on the axis. |
| top-level `series` | Optional: how the registry's time courses were made. `series: {by: <sample field>, time: <sample field>, source: <the GSE/GSM records or the Methods section>}`. Samples that share a `by` value and have two or more different `time` values form one series; the conditions of a series, in time order, are what a `series` target of a part binds. Every sample of a group that has any time must have one. States how the data were made only; it carries no analysis or result. |
| `contig_base` | Optional: `{<contig>: <assembly chromosome>}` for contigs of the matrices that lie on an assembly chromosome's coordinates, as the haplotype contigs of an allele-resolved map do (`{chrXmat: chrX, chrXpat: chrX}`). Every step that reads an assembly track (GC, arms, chromosome sizes) reads the base chromosome's rows for the contig, relabelled to its name. Declared, not guessed from a suffix (pipelines spell homologs mat/pat, _A/_B, .1/.2). The compile refuses a contig whose registered length differs from its base's in the assembly table, naming both. Without it such a contig is analysed as the matrices have it, with no assembly track. |
| `conditions.<name>` | `aliases` used in requests, and optionally `members` (which may overlap other groups). Without `conditions`, each sample's `condition` is used without aliases. |
| `defaults` | Defaults for template parameters, by name: `reference_condition`, `bin_size`, `exclude_samples`, `chroms`, …; `accept: [<check>]` accepts a check for this dataset. A caller's value always wins, and the plan says where each value came from. |
| `external_sets.<name>` | Preregistered external files (peaks, sites, tracks); the declaration format is on `describe(names=["external_sets"])`. |

**Balancing attributes (`weight_attributes`).** Copy them as cooler stores them; a per-chromosome value (`cooler balance
--cis-only`, as nf-core/hic writes it) is a list in the file's chromosome order. A NaN is written as `null` or left as
`.nan`: the engine reads both as null. How the engine reads them (D110, D114):

- `converged: false`, for the whole genome or for some chromosomes of a per-chromosome list, with finite attributes:
  the layer is used with its stored weights, as cooler's default `--convergence-policy store_final` keeps them and
  cooltools reads them, and the plan and run say which sample, bin size and chromosomes did not converge.
- A NaN scalar attribute (`scale`, `var`): the layer is refused with the bin sizes that work. A NaN inside a
  per-chromosome list is a chromosome with too few valid bins (chrY of a female line) and is not a refusal.
- `converged: false` for the whole genome and every weight NaN (`--convergence-policy store_nan` stores NaN weights
  with finite `scale` and `var`; GSE163548 FLS_Unstim_420 at 10–100 kb): the layer is refused with the bin sizes that
  work, as for NaN attributes. Only for a layer whose scalar `converged` is false does the engine read that weight
  column, once per file version, to tell it from store_final. The counts are intact, so a call may name the sample in
  `rebalance_samples` (default `[]`: the refusal): the plan then puts one `rebalance_matrix` step (cooler balance
  defaults, final weights kept as store_final does) in front of every step that reads that layer, the readers take the
  rebalanced copy (the swap the .hic conversion uses), and the plan and run say which layer was rebalanced and
  whether it converged. The registered file is not changed. A per-chromosome (`--cis-only`) store_nan is not checked
  yet: no real file has shown one.

A matrix is made from the first format that has the asked resolution, in the order mcool, juicer_dense, hic. Every
file the engine reads must have its `sha256`. At compile the engine compares each used file's size and modification
time with the registration, and refuses to start when they differ.

How a plan attests a registered file's content (D115; the plan receipt's `input_freshness.attested` says which, per
file): when the record has `ctime_ns` and `ino` and the file at the registered path has the same `size`, `mtime_ns`,
`ctime_ns` and `ino`, the registered `sha256` is taken ("stat match at registered path"); `st_dev` is not compared, as
one NFS file has another device number on each host. Otherwise the file is hashed ("sha256 recomputed"; a digest of a
file of 1 MiB or more is kept in the user cache by its full stat key, so each machine hashes it once). Records without
`ctime_ns`/`ino` keep working; registering again fills them. Stat the file when its `sha256` is taken, so the two
describe the same version. Other fields (where the data came from, how the
files were made) are records for people; the engine does not read them. find and describe(names=[condition]) show
them as written ("Other registered facts": one line per field, a value shared by several samples once with the
samples it applies to, `<field>_evidence` beside its field, a value over 300 characters cut with the registry file named).
