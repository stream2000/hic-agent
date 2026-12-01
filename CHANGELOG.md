# Changelog

## Unreleased

## 0.9.0 — 2026-12-01

The first release of the light runtime. HiCAgent 0.1.0 compiled a request into a plan and ran it through an MCP
server; 0.9.0 is `hicrun`, plain Python with one command line, `bin/hic`, that runs each measure's recipe in its
registered image and caches every job by its content. Most of the work since 0.1.0 went into what an agent reads
before and after a call: how it finds an asset, what a call returns, and how a choice the data cannot settle is shown
instead of hidden in a default. The asset set (the `assets/` submodule, the hicagent-assets repository) was rebuilt
for this runtime and is released with it.

### Results that can change

- **Everything runs through the new runtime and the rebuilt asset set.** Numbers follow each measure's stated default
  and the standard tool it was compared with, not the 0.1.0 engine. For 0.1.0 behaviour use the tag `v0.1.0` (the
  engine is also kept at `legacy-engine-final-20261127`).
- **Counts of called features are read at equal depth.** A measure whose numbers follow sequencing depth (loop,
  boundary and domain calls, insulation variance) is redone on maps drawn to equal depth when the compared depths
  differ; its main reading is then the equal-depth value, and `hic compare` reads `<main>_equal_depth` by default. To
  get the full-depth value back, read the full-depth column (it is beside the main one, and
  `hic compare --value <column>` compares it) or pass `depth_draws=0`.
- **ICE weights are checked and recovered once per map** (`map_weights`), and compared maps are read on one balancing:
  when one map has only per-chromosome weights, every compared map gets them. Saddle and compartment readings can
  move slightly on maps whose stored weights were incomplete. `scope=` on `map_weights` names the balancing; trans
  readings need genome-wide weights.
- **Which reading leads changed in several measures**, each with the other reading beside it in the same table:
  - `loop_strength` leads with the aggregate (summed observed over summed expected, as Juicer APA), the per-loop median
    beside (`center_oe_median`); `loop_anchor_pair_contacts` leads with scaled contacts, `center_oe` beside;
    `site_pair_contacts` leads with coolpup.py's enrichment over shifted pairs, `center_oe` and `scaled_contacts` beside.
  - `compartment_comparison` and `e1_concordance` read switching on the conditions' mean E1 (every bin, by starting
    class); the switches every sample shows are an `also` reading (`switched_consistent`), no longer the main one.
  - `chromosome_pair_enrichment` fits its expected by quasi-independence on the trans margins; `expected=product` gives
    the earlier product of totals (it is also printed beside).
  - `boundary_comparison` leads with the median per-boundary effect and sets the specific boundary counts against each
    other with a binomial test; `expression_change_by_compartment_switch` leads with the effect size and its block
    interval.
- **Defaults that moved:** `reference_boundaries` takes the stored resolution nearest 25 kb (`resolution=25000` for the
  fixed value); `insulation_variance` draws to equal depth by default (`depth_draws=0` to turn it off); `decay_curve`
  counts a maximum as found only where its prominence reaches `reliability_factor` (3.0; a smaller value admits
  more).
- **When two readings are said to differ.** A direction or an order between two readings holds only where the call's
  own spread settles it: the chromosome-block interval is read first, a range over fewer than three replicate pairs or
  three values a side is no spread, two readings that both hold 0 are no fork, and an observed/expected ratio is read
  against 1. Some "depends on choice" and "apart from 0" statements of earlier versions change or go; the numbers in
  the tables do not.

### For people who use the engine

- **Finding an asset is three commands.** `hic list [keyword]` prints every query and measure, one line each, grouped
  by analysis keyword; `hic describe <name> ...` says what each candidate answers and what it does not (and which asset
  does); `hic describe <name> --detail` gives the rest of the definition page before a call is written. `hic find`,
  `hic catalog`, `--brief`, `hic wait` and the analysis families are gone.
- **Every call writes one result, `RESULT.md`, and prints it whole when it ends**: its status, then Problems (failed
  jobs, maps left out, a rule that could not run, a design whose p does not count units, two readings that read
  otherwise), Choices (your changes, defaults, what an `auto` rule picked, decisions left at a default), Result (where
  the answer is, with this call's numbers) and Files. The run log, `<work>/RUNLOG.md`, has one line per call that names
  each problem by kind and object; the run log and each result name the asset set used, with a digest.
- **The Result says which reading to read and what stands beside it.** `Main` is the main reading with its own
  interval; `On these data` lines under it give what the jobs computed on their own data about which reading fits
  these maps; `Beside` is another way to read the same question and says how often it agrees; `Also` answers another
  question; `Against <row>` sets every row against a named one; `Across <choice>` reads the same number at each value of
  one choice computed in the same call, and a value that turns it (its sign, or the order of the conditions) is a
  problem listing every value's numbers. A reading made only under some calls says when it is made.
- **`hic compare` tests one value over the registered design**: biological units (libraries of one unit averaged),
  strata (rank-sum within, van Elteren across), registered pairs (exact sign-flip), `within=`, `level=` and `factors=`
  (a 2 x 2 design), each p with the smallest p the design allows. Given a measure's result it also compares the
  readings joined to the compared one by forks and the effect at every value of an across choice. Where each stratum
  holds one map a condition, it prints the stratum difference at the reference as the yardstick of the change;
  `pair_by='chrom'` (or `('chrom1', 'chrom2')`, with `weight=`) pairs the change by chromosome within each map. Both
  are columns of `comparison.tsv`.
- **Depth:** every measure that reads maps reports each sample's total and cis contacts, its map resolution and the
  depth ratio; `depth_draws=1` redoes any measure at equal depth.
- **Inputs:** cooler/mcool and Juicer `.hic` (converted once per map and resolution); a registration's nuclear
  chromosomes and map normalization reach every job; a file another call wrote can be passed by path and is read by
  content where a definition says so.
- **Settings** (`CONFIG.md`): `HICRUN_CONFIG` or `/etc/hicrun/config.yaml`; references and images default under
  `~/.local/share/hicagent/`; `HICRUN_GPU` runs GPU HiCCUPS; `plan_only` checks and keys calls without running any
  job; `cache:` and `heavy_store:` (`HICRUN_HEAVY_STORE`) answer heavy jobs (`.hic` conversion, loop calls, site-pair
  pile-ups) from read-only folders of earlier runs, the store across work folders, recorded in the ledger and in
  `jobs.tsv`. All are off by default.
- **Documents:** `src/hicrun/USAGE.md` (what an agent reads), `docs/interaction-design.md`, `CONFIG.md`,
  `docs/TESTING.md`, and Chinese mirrors of the main documents under `docs/zh/` (`scripts/docs/zh_status.py` lists the
  stale ones).

### For people who write assets

- **A measure is a YAML definition and a recipe** that calls the standard tool in one registered image
  (`images.yaml`); a verified query composes measures in plain Python. The set is the assets repository's root. Each
  new or changed measure is compared with a direct run of the standard tool, and `reference:` names it.
- **Every parameter has a `level` and a `source`**, every accepted value a sentence saying when to use it; shared
  meanings live in `parameters.yaml`. A choice settled by the literature is a default (`decision:` where a wrong value
  once changed a conclusion); one settled by a published rule on the data is `default: auto` with its `auto:` block;
  one nobody can settle is shown, not fixed.
- **Readings and problems** (`AUTHORING.md`): `readings:` names the main reading and the readings `also`, `beside`
  (a fork says `differs_by`, and `of:` its base) and `across` the values of one choice, with the fields that say how
  they are set against each other (`sense`, `least_difference`, `test` with chromosome `blocks`, `ranks`, `against`,
  `neutral`, `found_when`, `absent`, `why_empty`, `defined_where`, `lower_bound`; `ranks: false` for an across of
  scales or subsets). `problems:` declares checks over a call's own counts; `refuse:` turns down a parameter
  combination before any job runs; `facts.on_these_data` prints a job's criterion under the main reading.
- **Inputs a measure owns:** `inputs_at` remakes a given result at the measure's own setting (and, with `beside:`, at a
  second one); `depth_sensitive` asks for equal-depth draws; inputs can be `named files`, `optional` or read `by
  content`; a group result passed on is its first declared output; `stratum_field` gives a group measure each sample's
  stratum; a genome can be a `.2bit`.
- **Finding:** `keywords.yaml` holds the analysis keywords; every asset names one or two, a `question` and a
  `not_for`. Method notes (`methods/`) settle decisions that cut across measures.
- **The set:** compartments (eigenvector with a gene axis, strength along corner extents and distance bands,
  split-half, segments and `compartment_segment_change`, edge proximity, subcompartments, quartile classes), domains and
  boundaries (insulation equal to cooltools, held-out depth and local dip, per-boundary recovery at fixed positions,
  consensus retention with its bounds, `boundary_comparison`, multiscale insulation, boundary clustering, genes near
  boundaries), loops and site pairs (HiCCUPS on GPU or CPU, aggregate strength with classes, recovery shares, site pairs
  by distance class and site set, `track_peaks` with MACS3, anchor overlap), contact decay (slopes along every decade,
  ratios, maxima with their prominence), nuclear organization (chromosome-pair enrichment with its block,
  region-pair and interval-class contacts, `common_mask`, `anchor_set_partners`), differential contacts (diffHic),
  per-object change (`object_change`, three definitions of a weakened object side by side), replicate reproducibility
  and map QC.
- **Checks:** `checks/run.sh <images> <core checkout> <scratch> [check ...]` runs the set's checks in their images,
  side by side, or only the named ones; `check_decision_fields`, `check_param_guidance` and `check_keywords` check the
  definitions.

### Removed

- The 0.1.0 engine: the MCP server, the compiler, plans and bindings, the compiled pages, the old library and catalogue
  code (`src/hicagent`), its tests, scripts and docs. It is in git history at tag `legacy-engine-final-20261127`, with
  its changelog up to release 0.1.0.
- One test tier remains, `scripts/test/tier.sh core`, over `tests/`.
