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
2026-12-10 09:59  session 20261210-095925-b6d8 (hic demo, done, 1 call): "Do the A/B compartments change when cohesin is removed (IAA) compared…" — ~/my-project/hic/sessions/20261210-095925-b6d8/answer.md
2026-12-10 10:07  session 20261210-100703-50f8 (claude, done, 2 calls): "Do the A/B compartments change when cohesin is removed (IAA) compared…" — ~/my-project/hic/sessions/20261210-100703-50f8/answer.md
2026-12-10 10:07  session 20261210-100710-1923 (remote agent, done, 1 call): "Does the slope of P(s) change after cohesin loss?" — ~/my-project/hic/sessions/20261210-100710-1923/answer.md
All of it, with the pages, figures and problems: hic ui
```

A **session** is one question with its calls and answer: from `hic ask`, `hic demo`, `hic serve`, or an agent's own
chat that ran `hic session start`. A bare `hic` names the last one. `hic ui` shows the same history in the browser:
each question with its answer, each call with its result page, problems and figures. A session that ends in
`hic ask` or `hic serve` also gets a **report**, `report/report.html` in the session folder: the answer beside the
calls, which rule or setting settled each data-dependent choice, each problem once, the choices left open (open forks)
and figures drawn from the output
tables. No model writes any of it.

## Write the methods

`hic methods <session>` drafts a methods section from the call log of that run, not from what a model remembers:

```text
# Methods: Do the A/B compartments change when cohesin is removed (IAA) compared with untreated cells (UT)?

Contact maps of dataset demo_rad21 (mm10, IAA 1 map, UT 1 map) were analysed with hicrun 0.9.0 (HiCAgent; commit c40c0b2084) and its asset set (commit fbcfa65ec9, content edab2bfebee6). The registered query compartment_comparison ran with reference=UT, condition=IAA (the other parameters at their defaults: others=all, samples=all, resolution=100000, chroms=autosomes, …). It ran the measures map_weights, map_depth, compartment_eigenvector, …: 100 jobs (64 computed, 36 reused from earlier identical jobs), each the measure's registered recipe in a container image (custardpy-slim-3.6.1: Python 3.10.13, cooler 0.9.3, cooltools 0.7.0, …). …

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

The package (the export bundle) is standalone: it holds the result pages and answers (open `results/index.html`), the record of every call and
input, and two scripts. `reproduce.sh` reruns every job with the recorded library commit, image digests and
parameters; `verify.sh` compares the new outputs with the recorded digests (Cooler files by content). A colleague
replays it with HiCAgent installed and no agent:

```console
$ cd bundle && ./reproduce.sh ~/replay-work ~/replay-inputs
Checked 5 input/reference file(s) and 1 image pin(s).
Replay budget: 8 cores (set cores: in the hicrun config or HICRUN_CORES to change it).
Replaying job 4/61: map_depth (IAA)
…
Replaying job 61/61: compare (strength_baseline-beside)
MATCH Job 1 map_weights/UT cool
…
Job 10 (map_weights): no original output digests to check
…
MATCH Job 61 compare/strength_baseline-beside units
197 matching output digest(s), 0 different or missing.
```

Input maps with a public URL are downloaded and checked against their recorded digest. The genome files (the GC
table, the genome) are not in the package: give a folder that holds them at the paths `inputs.json` lists, as the
second argument. Local paths and credentials are masked in the exported text.

**Next:** [Defaults and the library](customize.md).
