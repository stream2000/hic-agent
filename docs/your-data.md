---
title: Your own data
status: current
source: "src/hicrun/register.py; src/hicrun/data.py; data/registry/FIELDS.md"
---

# Your own data

From here your agent can take over: start it in your project folder (`cd <project>`, then `claude` or `codex`) and
tell it where your contact maps are and what you want to know. The commands below are what it runs; you can type them
yourself too.

HiCAgent reads contact maps as a **dataset**: one dataset file that names each map, its condition and, where there
are any, its biological replicates and pairs. The comparison step tests over that design, so the dataset file is
where you say what an independent replicate is. HiCAgent never changes your files.

## Supported formats

| Format | Notes |
|---|---|
| `.mcool` | multi-resolution cooler; each stored resolution is a layer an analysis can read |
| `.cool` | one resolution per file |
| `.hic` | Juicer; an analysis that needs a cooler converts it once (`hic_to_cool`) and reuses the copy |

One file is one sample. Maps balanced with ICE are checked before use; a map whose weights are unusable is balanced
again once on a copy.

## Describe your samples

`hic register` records which file is which sample, condition and replicate (a sample sheet) as a dataset, without
copying the files. Give the files where they are. In your project folder (where you run `hic` and your agent):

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

Here the two files are symbolic links named after the samples; a link is named by its own name, so it reads the
target where it is. With one map per condition there is nothing for `--replicates` to say: the result page states that
a difference is between these two maps.

With replicates, from a pipeline that writes one folder a sample (CustardPy's `<sample>/cool/contact.bwa.q30.mcool`):

```console
$ hic register huvec <CustardPyResults>/Cooler_hg38/*/cool/contact.bwa.q30.mcool
hic register: sample names from the folders that tell the files apart: Control_rep1, Control_rep2, TNF_1h_rep1, TNF_1h_rep2
hic register: conditions and replicates read from the sample names: Control_rep1 Control 1; Control_rep2 Control 2; TNF_1h_rep1 TNF_1h 1; TNF_1h_rep2 TNF_1h 2 (--condition and --replicate set them instead)
hic register: found in the sample folders under <CustardPyResults>/Cooler_hg38, registered with the maps:
hic register: Control_rep1: pipeline QC qc_report/pairtools_dedup.stats.txt; loop calls hiccups_SCALE, mustache_5kb; significant contacts (Fit-Hi-C) fithic_contacts_25000
...
hic register: the replicates are not said to be biological or technical, so a comparison counts each library as a unit and says the units are unknown; --replicates biological (or technical) says it
```

If the two replicates of each condition are independent cultures, say so: the same command with
`--replicates biological` updates the dataset, and a comparison then tests over two units a side.

- **Names.** Each sample is named by its file stem. Files that share a name, as pipeline outputs do
  (`<sample>/mcool/contact.mcool`), are named by the folders that tell them apart. A name of the form
  `<condition>_rep<N>` gives the condition and the replicate; otherwise give `--condition <sample>=<label>` and
  `--replicate <sample>=<N>`. Check what `hic register` prints against what you know.
- **Replicates.** `--replicates biological` says the numbered replicates are independent biological replicates (each
  counts on its own in a comparison); `technical` says they are repeats of one source (a condition's replicates count
  once). Give it only when you know; without it the comparison counts each map and says it does not know which are
  independent.
- **Public maps.** A public `http(s)` URL instead of a file is downloaded once into `~/.hicagent/data/<name>/` (the
  `data` setting) and recorded, so an exported run can fetch it again.
- **Assembly.** `--assembly` is read from the files when they say it, and refused when the maps' chromosome sizes
  contradict it. When the files do not say it, `hic register` says `assembly unknown` on its last line with the
  command that gives it (`hic register <name> --assembly <build>`); analyses that need the genome cannot run until
  then.
- **Registering again.** Under the same name, with the same files or none, `hic register` changes only what you give
  (an assembly, a condition, `--replicates`) and prints what changed; sample names, hand-written units and design
  fields (`paired_control`, `batch`, `series`), notes and feature files stay. Other files under a taken name are
  refused: to add a sample, describe the whole set under a new name, or add the sample to the dataset file by hand.
- **Several samples.** `--condition` and `--replicate` are given once per sample.
- **Pipeline folders.** For a map in a CustardPy sample folder it also records the pairtools QC beside it
  (`hic measure library_batches <dataset>` prints the mapped, duplicate and valid-pair fractions) and the loop calls already made
  (HiCCUPS, Mustache) and Fit-Hi-C's significant contacts as feature files.
- **From your laptop's app.** Through `hic serve`, tell your agent where the contact maps are on the server (or their
  public URLs): it runs `hic register` there with `hic_run` and `argv=["register", "<name>", "<path on the server>", ...]`,
  the same command with the same checks, and the dataset is the server's ([From your laptop's app](serve.md#from-your-laptops-app)).

`hic register rad21 --check` checks the dataset file against the files later.

## Replicates and pairs

A comparison tests over independent biological replicates (a "unit" on the result page: one donor, animal or clone).
`hic register` writes conditions, replicates and whether they are biological. The other design fields go into the
dataset file (`~/.hicagent/registry/<name>.yaml`), which you edit by hand:

| Field | When to set it |
|---|---|
| `biological_unit` | several maps (sequencing libraries) come from one donor, animal or clone: they are averaged into one unit before testing (`--replicates` writes the simple cases) |
| `paired_control` | a treated sample was paired with a control in the experiment: per-sample changes use the pair |
| `batch`, `cohort` | samples were made in batches or come from cohorts that hold both conditions: the test compares inside each |
| `series` | a time course: three or more time points are also tested for a trend over their order |
| `files.features` | published TAD or loop calls that come with the data, or the loop calls of a pipeline's sample folder (`hic register` records them) |

Without `biological_unit`, each map is its own unit and the result page says the units are not recorded. With one
unit per condition, the result page states that a difference is between these two maps, not yet between the
conditions. Every field, and a minimal file written by hand, is in
[Dataset file fields](../data/registry/FIELDS.md).

## Ask about them

In your agent's chat, opened in your project folder, name the dataset or the files; or from the terminal:

```sh
hic ask "Do TAD boundaries weaken after auxin?" --data rad21
```

An agent given files that are not in a dataset yet runs `hic register` itself. Without an agent:

```sh
hic describe boundary_comparison --detail
hic query boundary_comparison rad21 reference=UT condition=IAA
```

**Next:** [Reading a result page](results.md).
