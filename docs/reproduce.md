---
title: Coming back and replaying
status: current
source: "src/hicrun/ui/history.py; src/hicrun/methods.py; src/hicrun/export.py; src/hicrun/setup/session.py"
---

# Coming back and replaying

Every call on your contact maps is kept in `./hic` in your project folder (`hic doctor` names it): its result page, its tables and a line in the **call
log**, which records each job's script and image digests, inputs, parameters and output digests. The commands below
read that record; none of them needs the agent.

## Find a run

```console
$ hic history
2026-12-10 10:07  session 20261210-100703-50f8 (claude, done, 2 calls): "Do the A/B compartments change when cohesin is removed (IAA) compared…" — ~/my-project/hic/sessions/20261210-100703-50f8/answer.md
2026-12-10 10:07  session 20261210-100710-1923 (remote agent, done, 1 call): "Does the slope of P(s) change after cohesin loss?" — ~/my-project/hic/sessions/20261210-100710-1923/answer.md
All of it, with the pages, figures and problems: hic ui
```

A **session** is one question with its calls and answer: from `hic ask`, `hic serve`, or an agent's own
chat that ran `hic session start`. A bare `hic` names the last one. `hic ui` shows the same history in the browser:
each question with its answer, each call with its result page, problems and figures. A session also gets a
**report** when it ends in `hic ask` or `hic serve`, and each time an agent records its answer in its own chat
(`hic session answer`). It is `report/report.html` in the session folder: the answer as the agent wrote it (`hic session answer --help` says
how), with each call it cites linked to that call's line, followed by any other figures, **To keep in mind** (each
distinct problem once, naming its calls), **Choices** (what the agent set and what the library settled), **Made outside
the library** (agent scripts and unattributed outputs), and one line per call made from the records (what it read and
how, its state, and its `RESULT.md`). Its figures are the session folder's `figures/`, linked where they are.

## Write the methods

`hic methods <session>` drafts a methods section from the call log of that run, not from what a model remembers.
It opens with a paragraph a paper can take (the data, the analyses by what they measure, the tools and their
versions, the settings the run gave), then the details it is drawn from:

```text
# Methods

Hi-C contact maps of dataset demo_rad21 (mm10, IAA 1 map, UT 1 map) were analysed with HiCAgent (hicrun 0.10.1, commit c40c0b2084; asset set commit fbcfa65ec9). The analyses measured A/B compartments and subcompartments (compartment_eigenvector, compartment_strength, …) and map depth, preparation and reproducibility (map_weights, map_depth), through the registered query compartment_comparison. Each analysis ran its registered recipe in a container image: custardpy-slim-3.6.1 (Python 3.10.13, cooler 0.9.3, cooltools 0.7.0, …). Settings given in the run: compartment_comparison reference=UT, condition=IAA; every other parameter took the asset set's documented default, listed below with its source.

Drafted from the records of session 20261210-095925-b6d8, 2026-12-10, which asked: "Do the A/B compartments change when cohesin is removed (IAA) compared with untreated cells (UT)?" The details below are what the paragraph is drawn from; the readings and what they mean are on the result pages.

## Calls
## Parameters as run
## Software
## References
```

It lists every parameter as each job ran, the software and image digests, and the citations each analysis gives;
`--bib` adds BibTeX. It is a draft: check it against the result pages.

## Export and replay

```console
$ hic export 20261210-095925-b6d8 bundle --zip
61 distinct recipe job(s), 197 output digest(s)
~/bundle.zip
```

The package (the export bundle) is standalone: it holds the result pages and answers (open `results/index.html`
directly from disk with no server), the record of every call and input, and two scripts. `reproduce.sh` reruns every
job with the recorded library commit, image digests and parameters; `verify.sh` compares the new outputs with the
recorded digests (Cooler files by content). A colleague replays it with HiCAgent installed and no agent:

```console
$ cd bundle && ./reproduce.sh ~/replay-work ~/replay-inputs
Checked 5 input/reference file(s) and 1 image pin(s).
Replay budget: 8 cores (set cores: in the hicrun config or HICRUN_CORES to change it).
Replaying job 4/61: map_depth (IAA)
…
Replaying job 61/61: compare (strength_baseline-beside)
MATCH Job 1 map_weights/UT cool
…
Job 10 (map_weights): completed with no declared files
…
MATCH Job 61 compare/strength_baseline-beside units
197 matching output digest(s), 0 different or missing.
```

A job with no declared files has nothing to check. `UNCHECKED` means an expected file lacks its original
digest and verification fails. Text tables must match exactly. Changing numerical thread counts can move
the last digit of an eigenvector. For exact replay, start with the recorded core budget and numerical environment.

Input maps with a public URL are downloaded and checked against their recorded digest. The genome files (the GC
table, the genome) are not in the package: give a folder that holds them at the paths `inputs.json` lists, as the
second argument. Local paths and credentials are masked in the exported text.

**Next:** [Defaults and the library](customize.md).
