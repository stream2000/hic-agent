---
title: Your own data
status: current
source: "src/hicrun/register.py; src/hicrun/data.py; data/registry/FIELDS.md"
---

# Analyse your own maps

HiCAgent reads contact maps as a **dataset**: one registration file that names each map, its condition and, where
there are any, its biological replicates and pairs. The comparison step tests over that design, so the registration
is where you say what an independent replicate is. HiCAgent never changes your files.

## Supported formats

| Format | Notes |
|---|---|
| `.mcool` | multi-resolution cooler; each stored resolution is a layer an analysis can read |
| `.cool` | one resolution per file |
| `.hic` | Juicer; an analysis that needs a cooler converts it once (`hic_to_cool`) and reuses the copy |

One file is one sample. Maps balanced with ICE are checked before use; a map whose weights are unusable is balanced
again once on a copy.

## Register the maps

Give the files where they are; `hic register` never copies them. In your project folder:

```console
$ hic register rad21 maps/UT_rep1.mcool maps/IAA_rep1.mcool --assembly mm10 --replicates biological
hic register: reading untreated.mcool (0.1 GB) ... mcool, 10 resolution(s) 1000-5000000 bp, 2 s
hic register: reading auxin.mcool (0.3 GB) ... mcool, 10 resolution(s) 1000-5000000 bp, 3 s
hic register: conditions and replicates read from the sample names: UT_rep1 UT 1; IAA_rep1 IAA 1 (--condition and --replicate set them instead)
hic register: the numbered replicates are registered as biological (biological_unit: each its own unit)
~/.hicagent/registry/rad21.yaml

$ hic samples rad21
Dataset('rad21', 2 samples, assembly mm10)

sample    condition  unit      unit_basis                  replicate  resolutions
UT_rep1   UT         UT_rep1   registered biological_unit  1          1000,5000,10000,30000,50000,100000,250000,…
IAA_rep1  IAA        IAA_rep1  registered biological_unit  1          1000,5000,10000,30000,50000,100000,250000,…
```

Here the two files are symbolic links named after the samples; a link is named by its own name, so it reads the
target where it is.

- **Names.** Each sample is named by its file stem. Files that share a name, as pipeline outputs do
  (`<sample>/mcool/contact.mcool`), are named by the folders that tell them apart. A name of the form
  `<condition>_rep<N>` gives the condition and the replicate; otherwise give `--condition <sample>=<label>` and
  `--replicate <sample>=<N>`. Check what `hic register` prints against what you know.
- **Replicates.** `--replicates biological` says the numbered replicates are independent (each counts as one unit in
  a comparison); `technical` says they are repeats of one source (a condition's replicates are one unit). Give it only
  when you know; without it the comparison counts each library and says the units are unknown.
- **Public maps.** A public `http(s)` URL instead of a file is downloaded once into `~/.hicagent/data/<name>/` and
  recorded, so an exported run can fetch it again.
- **Assembly.** `--assembly` is read from the files when they say it; give it when they do not.

`hic register rad21 --check` checks the registration against the files later.

## Replicates, units and pairs

`hic register` writes conditions, replicates and whether they are biological. The other design fields go into the
registration file (`~/.hicagent/registry/<name>.yaml`), which you edit by hand:

| Field | When to set it |
|---|---|
| `biological_unit` | several libraries come from one donor, animal or clone: they are averaged into one unit before testing (`--replicates` writes the simple cases) |
| `paired_control` | a treated sample was paired with a control in the experiment: per-sample changes use the pair |
| `batch`, `cohort` | samples were made in batches or come from cohorts that hold both conditions: the test compares inside each |
| `series` | a time course: three or more time points are also tested for a trend over their order |
| `files.features` | published TAD or loop calls that come with the data |

Without `biological_unit`, each library is its own unit and the result page says the units are not registered. With one
unit per condition, the result page states that a difference is between these two maps, not yet between the
conditions. Every field, and a minimal file written by hand, is in
[Dataset registration fields](../data/registry/FIELDS.md).

## Ask about them

In your agent's chat, opened in your project folder, name the dataset or the files; or from the terminal:

```sh
hic ask "Do TAD boundaries weaken after auxin?" --data rad21
```

An agent given files that are not registered runs `hic register` itself. Without an agent:

```sh
hic describe boundary_comparison --detail
hic query boundary_comparison rad21 reference=UT condition=IAA
```

**Next:** [Reading a result page](results.md).
