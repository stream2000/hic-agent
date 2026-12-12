---
title: Your own data
status: current
source: "src/hicrun/register.py; src/hicrun/data.py; data/registry/FIELDS.md; a session of Claude Code on ten CustardPy sample folders"
---

# Your own data

Tell your agent where your contact maps are and what they are; it registers them and tells you what it read, for you
to check. HiCAgent never changes your files.

## What to tell your agent

In your project folder (`cd <project>`, then `claude` or `codex --sandbox danger-full-access`), say in one message:

```text
My Hi-C maps are the CustardPy folders in /data/hic/huvec/ (hg38): Control_rep1 and Control_rep2 are untreated,
TNF_1h_rep1 and TNF_1h_rep2 are after 1 h of TNF; the two replicates of each are independent cultures.
Don't change anything in those folders. Did TNF change the 3D organisation?
```

- **Where**: the files, the folder that holds them (for CustardPy, its `Cooler_<genome>` folder with one folder per
  sample), or public URLs. The maps are read where they are, never copied.
- **Which sample is which**: the condition of each map, and the replicate number when the names do not say it.
- **The replicates**: independent (biological) or repeats of one source (technical), when you know it.
- **The genome** (hg38, mm10, ...) when the files do not record it.
- **Batches and pairs**, when it matters: which samples were made together, which treated sample goes with which
  control.

## What it prints back, and what to check

The agent registers the maps (`hic register`) and shows you the samples it read:

```console
$ hic samples huvec
Dataset('huvec', 4 samples, assembly hg38)

sample        condition  unit          unit_basis                  replicate  …
Control_rep1  Control    Control_rep1  registered biological_unit  1          …
Control_rep2  Control    Control_rep2  registered biological_unit  2          …
TNF_1h_rep1   TNF_1h     TNF_1h_rep1   registered biological_unit  1          …
TNF_1h_rep2   TNF_1h     TNF_1h_rep2   registered biological_unit  2          …
```

Check each sample's condition and replicate number, whether the replicates count as biological (`unit_basis`), and the
genome (`assembly hg38`). If something is wrong, tell the agent and it registers the dataset again, changing only what
you said. When you did not say what the replicates are or the files do not record the genome, the agent asks you
before it compares conditions.

/// details | The whole registration output

```console
$ hic register huvec <CustardPyResults>/Cooler_hg38 --replicates biological
hic register: <CustardPyResults>/Cooler_hg38: took 4 map(s): Control_rep1/cool/contact.bwa.q30.mcool, Control_rep2/cool/contact.bwa.q30.mcool, TNF_1h_rep1/cool/contact.bwa.q30.mcool, TNF_1h_rep2/cool/contact.bwa.q30.mcool
hic register: <CustardPyResults>/Cooler_hg38: left 8 other map(s) of the same samples (one map a sample: .mcool, else .cool, else .hic): Control_rep1/cool/contact.bwa.q30.5000.cool, Control_rep1/hic/contact.bwa.q30.hic, ...
hic register: <CustardPyResults>/Cooler_hg38: left 10564 file(s) that are not contact maps
hic register: sample names from the folders that tell the files apart: Control_rep1, Control_rep2, TNF_1h_rep1, TNF_1h_rep2
hic register: conditions and replicates read from the sample names: Control_rep1 Control 1; Control_rep2 Control 2; TNF_1h_rep1 TNF_1h 1; TNF_1h_rep2 TNF_1h 2 (--condition and --replicate set them instead)
hic register: found in the sample folders under <CustardPyResults>/Cooler_hg38, registered with the maps:
hic register: Control_rep1: pipeline QC qc_report/pairtools_dedup.stats.txt; loop calls hiccups_SCALE, mustache_5kb; significant contacts (Fit-Hi-C) fithic_contacts_25000
...
hic register: library_batches prints the pipeline QC (mapping, duplicates, valid pairs; pair orientation by distance where pairtools stats carry it) beside the composition it reads from the maps
hic register: the numbered replicates are registered as biological (biological_unit: each its own unit)

$ hic samples huvec
Dataset('huvec', 4 samples, assembly hg38)

sample        condition  unit          unit_basis                  replicate  resolutions
Control_rep1  Control    Control_rep1  registered biological_unit  1          5000,10000,25000,50000,100000,…
Control_rep2  Control    Control_rep2  registered biological_unit  2          5000,10000,25000,50000,100000,…
TNF_1h_rep1   TNF_1h     TNF_1h_rep1   registered biological_unit  1          5000,10000,25000,50000,100000,…
TNF_1h_rep2   TNF_1h     TNF_1h_rep2   registered biological_unit  2          5000,10000,25000,50000,100000,…
```

It also found, beside each map, the pipeline's QC, its loop calls, and its own result folders (`pipeline_outputs`);
later analyses use them.

///

## Replicates, pairs and batches

A comparison tests over independent biological replicates (a "unit" on the result page: one donor, animal or clone).
Biological replicates (different cultures, animals, donors) each count as one unit; technical repeats of one source
count once together. Not said, a comparison counts each map on its own and says it does not know which are
independent.
Registering writes conditions, replicates, whether they are biological, pairs (`--paired-control <sample>=<control>`)
and batches (`--batch <sample>=<batch>`). The other design fields go into the dataset file
(`~/.hicagent/registry/<name>.yaml`): tell the agent which samples were made together or paired and it writes them
(or edit the file yourself):

| Field | When to set it |
|---|---|
| `biological_unit` | several maps (sequencing libraries) come from one donor, animal or clone: they are averaged into one unit before testing (`--replicates` writes the simple cases) |
| `paired_control` | a treated sample was paired with a control in the experiment: per-sample changes use the pair (`--paired-control` writes it) |
| `batch`, `cohort` | samples were made in batches or come from cohorts that hold both conditions: the test compares inside each (`--batch` writes `batch`) |
| `series` | a time course: three or more time points are also tested for a trend over their order |
| `files.features` | published TAD or loop calls that come with the data, or the loop calls of a pipeline's sample folder (`hic register` records them) |

Without `biological_unit`, each map is its own unit and the result page says the units are not recorded. With one
unit per condition, the result page states that a difference is between these two maps, not yet between the
conditions. Every field, and a minimal file written by hand, is in
[Dataset file fields](../data/registry/FIELDS.md).

## Supported formats

| Format | Notes |
|---|---|
| `.mcool` | multi-resolution cooler; each stored resolution is a layer an analysis can read |
| `.cool` | one resolution per file |
| `.hic` | Juicer; an analysis that needs a cooler converts it once (`hic_to_cool`) and reuses the copy |

One file is one sample. Maps balanced with ICE are checked before use; a map whose weights are unusable is balanced
again once on a copy.

/// details | By hand in a terminal

What the agent runs, if you prefer to type it. Two maps named after their samples (here symbolic links to the
[example data](#example-data); a link is read where its target is):

```console
$ hic register rad21 maps/UT_rep1.mcool maps/IAA_rep1.mcool --assembly mm10
hic register: reading dRAD21_UT.mm10.mapq_30.mcool (0.1 GB) ... mcool, 10 resolution(s) 1000-5000000 bp, 1 s
hic register: reading dRAD21_IAA.mm10.mapq_30.mcool (0.3 GB) ... mcool, 10 resolution(s) 1000-5000000 bp, 1 s
hic register: conditions and replicates read from the sample names: UT_rep1 UT 1; IAA_rep1 IAA 1 (--condition and --replicate set them instead)
hic register: the replicates are not said to be biological or technical, so a comparison counts each library as a unit and says the units are unknown; --replicates biological (or technical) says it
~/.hicagent/registry/rad21.yaml

$ hic samples rad21
Dataset('rad21', 2 samples, assembly mm10)

sample    condition  unit      unit_basis                    replicate  resolutions
UT_rep1   UT         UT_rep1   library (no unit registered)  1          1000,5000,10000,30000,50000,100000,250000,…
IAA_rep1  IAA        IAA_rep1  library (no unit registered)  1          1000,5000,10000,30000,50000,100000,250000,…
```

The CustardPy command is at the top of "The whole registration output" above.

- **A folder.** A folder stands for the contact maps under it, one a sample (`.mcool`, else `.cool`, else `.hic`, where
  a pipeline wrote several), and `hic register` prints which it took and which it left. Files and folders can be mixed.
- **Names.** Each sample is named by its file stem. Files that share a name, as pipeline outputs do
  (`<sample>/mcool/contact.mcool`), are named by the folders that tell them apart. A name of the form
  `<condition>_rep<N>` gives the condition and the replicate; otherwise give `--condition <sample>=<label>` and
  `--replicate <sample>=<N>`. Check what `hic register` prints against what you know.
- **Replicates.** `--replicates biological` (or `technical`) writes what the numbered replicates are
  ([Replicates and pairs](#replicates-pairs-and-batches)); give it only when you know.
- **Public maps.** A public `http(s)` URL instead of a file is downloaded once into `~/.hicagent/data/<name>/` (the
  `data` setting) and recorded, so an exported run can fetch it again.
- **Assembly.** `--assembly` is read from the files when they say it, and refused when the maps' chromosome sizes
  contradict it. When the files do not say it, `hic register` says `assembly unknown` on its last line with the
  command that gives it (`hic register <name> --assembly <build>`); analyses that need the genome cannot run until
  then.
- **Registering again.** Under the same name, with the same files or none, `hic register` changes only what you give
  (an assembly, a condition, `--replicates`, a pair, a batch) and prints what changed; sample names, hand-written units and design
  fields (`paired_control`, `batch`, `series`), notes and feature files stay. Other files under a taken name are
  refused: to add a sample, describe the whole set under a new name, or add the sample to the dataset file by hand.
- **Several samples.** `--condition`, `--replicate`, `--paired-control` and `--batch` are given once per sample.
- **Pipeline folders.** For a map in a CustardPy sample folder it also records the pipeline QC beside it (pairtools
  stats, or Juicer's statistics beside a `.hic` in `aligned/`; `hic measure library_batches <dataset>` prints the
  mapped, duplicate and valid-pair fractions, and the pair orientation by distance where pairtools stats carry it) and the loop calls already made
  (HiCCUPS, Mustache) and Fit-Hi-C's significant contacts as feature files.
- **From your laptop's app.** Through `hic serve`, tell your agent where the contact maps are on the server (or their
  public URLs): it runs `hic register` there with `hic_run` and `argv=["register", "<name>", "<path on the server>", ...]`,
  the same command with the same checks, and the dataset is the server's ([From your laptop's app](serve.md#from-your-laptops-app)).


`hic register <name> --check` checks the dataset file against the files later; `hic samples <name>` lists the samples.

///

## Example data

Two public Micro-C maps of mouse ES cells, to try HiCAgent without maps of your own: RAD21-degron cells untreated
(`UT`) and after auxin (`IAA`), which removes cohesin; chr1 and chr12 of mm10, MAPQ 30, one map per condition
(Hsieh et al. 2022, Nat Genet 54:1919; GEO GSE178982; the mcool files Open2C keeps on OSF for the cooltools
tutorials). Registered, they are the dataset `demo_rad21`, the one the examples on these pages use.

Say to your agent:

```text
Register the two example maps at https://hicagent.japaneast.cloudapp.azure.com/data/demo/dRAD21_UT.mm10.mapq_30.mcool and https://hicagent.japaneast.cloudapp.azure.com/data/demo/dRAD21_IAA.mm10.mapq_30.mcool (RAD21 degron mouse ES cells, untreated UT and auxin IAA, mm10) as demo_rad21, then tell me what changes when cohesin is removed.
```

`hic register` downloads each map once into `~/.hicagent/data/demo_rad21/`; when the site's copy cannot be reached, it
fetches the OSF file and checks it against the same MD5.

/// details | By hand, the two files and their checksums

```sh
hic register demo_rad21 https://hicagent.japaneast.cloudapp.azure.com/data/demo/dRAD21_UT.mm10.mapq_30.mcool \
  https://hicagent.japaneast.cloudapp.azure.com/data/demo/dRAD21_IAA.mm10.mapq_30.mcool --assembly mm10 \
  --condition dRAD21_UT.mm10.mapq_30=UT --condition dRAD21_IAA.mm10.mapq_30=IAA
```


| Map | MD5 | Size |
|---|---|---|
| UT | `2ff91a7def1a9dd3e1f9b62d89d579a7` | 102 MB |
| IAA | `40087388c443aae19110fdf099738c06` | 296 MB |

On the project site, and on OSF (the same files):

```text
https://hicagent.japaneast.cloudapp.azure.com/data/demo/dRAD21_UT.mm10.mapq_30.mcool    https://osf.io/u75pd/download
https://hicagent.japaneast.cloudapp.azure.com/data/demo/dRAD21_IAA.mm10.mapq_30.mcool   https://osf.io/5xaut/download
```

///

**Next:** [Reading a result page](results.md).
