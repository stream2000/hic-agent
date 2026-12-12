# Changelog

## 0.11.0 (2026-12-12)

### For people who use the engine

- **Catalog and results**. One `hic describe --detail a b c` shares the output budget and gives one
  continuation with the remaining count. Query results expose individual comparisons and failures.
  Wait, methods and report respect session scope. Reused result paths are marked in the log.
- **Depth and comparisons**. Per-bin features alone raise the Rao resolution problem. Pile-ups show the
  depth range and pooled support. Cards name inputs remade on draws. Multi-condition draws give pair
  targets. Comparisons show whole-map counts, nuclear trans share, effect intervals and paired weights.
  The reference spread check applies to every measure. The run counts contrasts by how many strata exceed it.
- **Loops**. Missing default dots layers use the nearest shared layers in 4–28 kb. A single entry fixes
  the resolution. Strength and recovery show selection shares and caller-specific directions beside the
  union. Recovery separates raw reference levels from fractional overshoot.
- **Compartments**. Read own and fixed E1 together, with both retention denominators and chromosome r
  ranges. Matched own and held-out strengths use the compared pair. Segment changes show raw and unit
  RMS scales for each weighting, with opposite directions marked.
- **Boundaries and profiles**. Reuse one reference for multiple loci. Fixed-domain strength by distance
  now accompanies re-called counts and sizes. Profiles give numerical centre and flank readings, explain
  insulation signs and distinguish minimum prominence from delta strength. Stripe windows give their own
  support. Interval checks identify conflicting aliases, missing track chromosomes and partial gene coverage.
  `end_background_above` controls display of the chromosome-end background.
- **Decay and chromosome contacts**. Coverage labels distinguish diagonal filters. Pages give fit limits,
  the far-cis comparison with trans and within-map autosome length correlations. P(s) maxima identify the
  count space. Measured median minutes per 100 kb job are 1.02 for slope, 1.06 for curve and 0.41 for DLR.
  `drf` explains single and pooled controls and shows the control–control correlation.
- **Redrawing results**. Use `hic figure render` to export PNG, SVG or PDF from saved tables.
  Switching map layout or colour limits reuses the computation. Figures use the recorded reference and
  label each equal-depth draw separately. Ratio panels preserve the measure's median filter.
  Map and profile images now live in the call's `figures/` folder. Python callers can still use
  `job.files` for the generated images. Earlier map tables may lack the axes needed for an exact redraw.
- **Python outputs**. Select result sections and session collectors with `hicrun.outputs.use`.
  An optional figure can fail without invalidating the analysis.
- **Figures**. Region panels find tracks in the same session. Boundary profiles match the call, layer
  and window. Captions identify track sources. Saddle limits count maps across layouts.
- **Files and reuse**. Folder names escape separators and controls, preserving labels in records.
  Reference lookup falls back by assembly. Registered SIFs are checked on first use. The conversion cache
  rechecks fresh `.hic` rewrites even with unchanged size and timestamps. Loop reuse tracks the full recipe
  and imported helpers. Replay distinguishes jobs with no files from missing digests.
- **Live session view**: active runs (`queued`, `running`, `paused`, `asking`) open on a conversation thread with
  folded tool stretches and a bottom dock (current step, background `hic` call progress, queue position, or reply box).
  Active pages update in place and switch to **Overview** when finished.
- **Reviewer Overview and call pages**: Overview adds **To keep in mind** (distinct problems once each), **Choices**
  (analysis-choice table, agent settings first, defaults folded), **Made outside the library** (agent scripts and
  unattributed outputs), and per-figure provenance notes; **Log** shows the same thread. Call pages title by analysis
  with a copyable command, show Choices as a table, and read their session's saved snapshot.
- **On-demand server and clean URLs**: `hic ui` and `hic serve` render pages on demand and serve files directly at
  work-folder paths. Routes use `/`, `/sessions/<id>` (`/figures`, `/log`, `/files`, `.zip`), `/calls/<n>`,
  `/datasets`, `/analyses`, and `/settings`, with short `/<id>` redirects; offline exports keep relative links.
  Restarting `hic serve` preserves queued, paused, and asking runs.
- **Public static UI export**: `hic ui --build --public [--session ID ...] [--max-asset-kb N]` writes a clean static
  site for selected sessions without local paths, server commands, credentials, cost/submitter metadata, unreferenced
  datasets, or oversized job tables.
- **Latest channel and versioned docs**: `/latest/install.sh` tracks `dev`, and the documentation site serves both the
  tagged stable release (`/docs/`) and `latest` (`/latest/docs/`) via a version selector.

## 0.10.1 (2026-12-12)

### For people who use the engine

- `hic serve`: when a call the agent handed over to a `hic wait` ends before the agent ends that turn, the agent is
  resumed at once with the call's page. Before, the run ended with the agent's one line "waiting on these calls" as its
  answer.
- `hic version` (or `hic --version`) prints hicrun's version and commit, the first line of `hic doctor`.

## 0.10.0 (2026-12-11)

Everything since 0.9.0. It was published in rounds before this release took a number; from 0.10.0 on, each release
has its own version (0.10.1, 0.10.2, ...), and the project site's `version.json` names the commit that is live.

The compartment, boundary and domain, and loop analyses were reworked against published practice and the standard
pipelines, and the runtime no longer judges readings: a call's page prints what the assets declare and the recipes
computed. Then what an agent reads before and after a call was made cheaper to read, with no fact left out. The
contact-decay and nuclear-organization measures were then settled the same way, against published analyses and
the tools they used, and a library value's own background (the same reading among the maps of one condition) moved
into the value's sentence. Last, HiCAgent became easier to install and to live with: one install line with no
root, images and references fetched on first use under Apptainer, Docker or Podman, a light substitute image for
new installs, the agents found and given the skill, and commands for waiting, coming back, writing the methods and handing a run to
a colleague.

### Results that can change

- **Compartments.** E1 is computed per whole chromosome by default (per arm is the registered alternative), from one
  decomposition per region of the observed/expected matrix (`matrix=pearson` decomposes the correlation matrix),
  signed by an orientation track (GC by default, or gene density); a region no track signs has no E1 and is named.
  Compartment strength is the saddle product AA x BB / AB² over the autosomes, its two sides beside it; the own-E1
  strength is held against held-out corners by a two-step rule. Switching is read over biological units, and the
  regions where two maps' axes are different structures are named and left out of the counts. `compartment_switching`
  and `compartment_segregation` answer the two questions; `compartment_comparison` runs both. The compartment queries
  do not draw to equal depth by default.
- **Boundaries and domains.** Insulation boundaries are called at a 500 kb window on the bin grid (the window
  printed), at the layer nearest 40 kb; DI-HMM stands beside insulation and a fork opens where their conclusions
  differ (DI-HMM boundaries match as regions). Counts are read at one shared strength cutoff with a half and a double
  beside; a boundary specific to one condition is read at fixed positions for how much of its dip the other keeps
  (thirds of the reference's dip), floored by what two replicates of one condition give. TADCompare runs on the
  pooled maps and on single map pairs across and within conditions (`pooled+units`); a direction is said only where
  every registered pair lies on one side, or the pairs across conditions depart further than those within. Domain strength is contact inside against between adjacent domains at the same distance;
  `insulation_variance` reads the interquartile range after the slow variation. Genes near boundaries are counted by
  gene body with TSS beside, IDs matched with and then without version suffixes. `domain_score`,
  `adjacent_domain_contacts` and `directionality_index` are gone (the DI track is `dihmm_domains`' `track` table).
- **Loops.** `loop_calls` calls with cooltools dots at 10 and 25 kb united by default; Juicer HiCCUPS is the
  alternative (`caller=hiccups`), with its cost on the page. `reference_loops` makes its set from each condition's
  pooled calls (one cached `loop_calls` job per condition and layer), the union by default, or reads given calls.
  `loop_strength` reads centre O/E (3 x 3) with APA P2LL, scaled contacts and the loops 30 bins apart beside;
  `site_pair_contacts` reads the pairs over shifted controls, convergent pairs by default where the sites carry motif
  strands, the sites every set holds by default (`site_sets_combine: shared | each | any`). A loop set carries the maps
  it was selected on (`selected_on`) and a reading on maps that selected it gets a gate. `object_change` reads each
  map's own bins and gives a same-depth count floor; `region_pair_contacts` reads `per_million` over balanced totals
  (`balance_scope`). `loop_span_features` is gone.
- **Chromosomes.** The boundary, domain and loop measures read the autosomes and X by default (`all_nuclear`); a
  reading summed over chromosomes gives the autosomes and X a row each where X is read. Objects of two calls are
  joined on the chromosomes both read, and the page says what was left out.
- **Grouped contrast.** `feature_association` gives the odds ratio of its top and bottom groups beside the same ratio
  within strata of the starting value (Mantel-Haenszel) and on the change's other scale.
- **compare** gives both one-sided p values and the two-sided one, each with its floor. Two units a side is a test
  (2 vs 2: smallest two-sided p 1/3); one unit a side gives no p, and each value against the reference range. The
  strata decide which row is primary: a registered pair controls a batch only when its two libraries lie in one;
  where the two sides share one batch, the test inside it is primary and the test over all units stands beside it;
  where they share none, no row is primary and a design problem says so. Primary rows can move where batches are
  registered.
- **Block intervals** come from one sampler in the asset set (`_stats.block_interval`); the ends of seeded intervals
  move slightly (up to about one point of a share), the estimates do not.
- **`site_track_profile`** reads its change against the sites' own flanks (`vs_flanks`, main) and against the same
  sites shifted along each chromosome (`vs_permuted`); the two answer different questions and open a fork where their
  directions differ. The change at the sites on the track as supplied (`center`) stands beside; the shifted null is
  in `contrast.tsv`. `contrast_by_flank.tsv` reads the flank comparison at a half, a quarter and an eighth of the flank
  too, and the main row says whether each row's direction holds at every width.
- **Contact decay.** The P(s) curve and slopes read balanced contacts per valid pixel; the curve's later maximum
  (`ps_max_bp`) reads raw counts per possible pair with its prominence over the local scatter. `decay_slope` reads
  each scale (0.1-1 Mb, 1-10 Mb, past 10 Mb) with `cis_far_over_trans_*` beside; `decay_ratio` gives raw cis shares and
  distance quantiles. The autosomes stand beside the main reading and X (or Z) is its own reading, the other parts in
  `parts.tsv`; a part too short for a fitting range is left empty with the reason, and so is a balanced cis-to-trans
  ratio on maps whose weights were balanced on cis only.
- **DLR, ICF and OCI.** `distal_local_ratio` counts as HOMER does with coverage normalization by default (`counting=raw`
  for HOMER `-raw`; both matched to HOMER bin by bin), with the near-diagonal band left out beside.
  `open_chromatin_index` counts both ends of each read pair and smooths along
  the probes with SeqMonk's inclusive window.
- **Nuclear organization.** `region_pair_contacts` gives four readings side by side (same-distance O/E, contact share
  per million, against the two flank squares, against equal-sized corner blocks), reads the pixels every map has by
  default, and uses other chromosomes' same-distance background where a box covers most of its own;
  `cis_trans_probability` gives the all-contact and long-cis denominators side by side (no long-cis share above 20 kb
  bins); `chromosome_pair_enrichment` defaults to quasi-independence and checks a group boundary at half and double
  block length; `interval_class_contacts` matches by distance to chromosome ends or centromeres or by fixed strata, on
  common support by default. Phased maps carry their homolog contigs (`contig_base`) into jobs; `map_depth` gives
  `homolog_contacts`.
- **Compartment comparison.** Class contacts are read per map (mean O/E of each map's A-A, B-B, A-B pixels, a value
  per unit) with the pooled per-pixel log2 change beside. With two reference units or more, the fixed reference
  classes are also pooled without each reference unit in turn (a pair's two maps read on the same classes): that
  number stands beside the fixed-classes reading, and where the two have opposite signs a validity problem says so.
  The depth ratio is given by batch (by pair).
- **The class transition table.** `compartment_quartile_classes reference=<E1 track>` counts every bin by its
  quartile class on the reference and on the map (Strong A, Weak A, Weak B, Strong B; and A/B as the median split),
  as the lab's CompartmentSwitching figure does (`transitions.tsv`, `same_class_share`); it equals that notebook's
  cross-tab on CustardPy's own class files. `compartment_switching` and `compartment_comparison` run it for every map
  against the reference's pooled map: the switching section gives the share in the same class per condition (the
  reference's own maps first) and where each reference class went, and the figure `compartment_transitions` draws it.
- **Loops and boundaries.** `loop_retention` gives the same share among the other maps of the set's condition in the
  value's sentence, and the boundary retention readings give what two replicates of one condition miss of each other
  the same way; `loop_strength`'s two denominators (centre O/E and scaled contacts) open a fork on a comparison where
  their directions differ. Loop corners matched to domain results are checked on each table. `pseudobulk_expression`
  reads a count matrix cut short to its last complete gene, on the genes both libraries hold.
- A measure that reads only cis contacts no longer gets the balance problem on a map whose genome-wide ICE did not
  converge: it gets a Choices line. Measures that read balanced trans contacts declare it (`balanced_trans`).
- Where a bin size has no GC table, GC comes from the assembly's `genome.fa`.
- **Equal depth of group measures.** A row pairs with its drawn counterpart on its registry fields and settings (and
  the text columns the drawn rows share), not on text columns that move with depth. `_equal_depth` columns of group
  loop measures that were empty now hold values, and `compare`'s default reads them there. Rows left unpaired and
  columns empty in every row are named on the card's Equal depth line.
- **Compute image.** The measures still run in `custardpy-3.6.1` (a 27.6 GB download), the configuration the
  evaluation ran. `custardpy-slim-3.6.1` (1.4 GB), built from it with the same package builds, is an opt-in
  substitute: with `prefer_light_images` on (the installer writes it on in a new config file; off in the runtime and
  in an existing file), 71 measures and the compare step run in it. On the reference data 64 of them and compare gave
  byte-identical outputs, and 7 byte-identical tables with Cooler files equal in content. `loop_calls` is not listed
  (GPU HiCCUPS needs nvcc). A substituted job is keyed by the slim image and records `substitute_for`; the result card,
  `hic methods` and `hic doctor` say so. Job keys hold the image's registered sha256 under any engine, as before, so
  existing caches hit; job.json and the ledger record the digest that ran as `image_digest` (was `image_sha256`).
- **DI-HMM** takes the whole bins that fit in `di_window` (CustardPy's floor: 66 bins at 30 kb, 62 at 32 kb) where a
  window that is not a multiple of the bin was refused; a window shorter than one bin is refused with the bin size.
- A query's result folder is keyed by the dataset too: two datasets with the same parameters no longer share one.
- GC for compartment orientation comes from a dataset's registered genome FASTA before a table the runtime
  generated; a GC table you supplied keeps priority.

### For people who use the engine

- **Agents run with full access; no allow rules, no restricted mode (12-11).** `hic ask` and `hic serve` run Claude
  Code and Codex as the person's own agent with full access. A person's own Codex is started the same way
  (`codex --sandbox danger-full-access`); `hic doctor` and the FAQ say so. The Codex rules file
  (`~/.codex/rules/hicagent.rules`) is no longer written; `hic setup agents` (the installer runs it) removes the one an
  earlier version wrote. A `hic serve` profile that still sets `own_code` is refused with a line that says to remove it.
- **One place for a session's figures and tables; the answer shown as written.** When a call of a session ends, its
  figures and the tables its page names are placed in the session's `figures/` and `tables/` (hard links, named
  `call-<n>-…`); the agent's own are written there, and pictures or tables its answer names from elsewhere join them
  when it is recorded. The session page, the report, the Figures tab, `hic_job`'s figure list and `figure=N`, and the
  zip all read that folder, so a figure appears once (the report draws no figures of its own and links the folder's
  where they are). The answer is shown as the agent wrote it: its calls as markers linking to one line per call (what
  it read and how, its state, its problems, its result page), its pictures numbered; the "In short" box, the per-question
  layout, the headless layout, record panels and folds are gone. A question is called stopped only when the record
  says so. The Data of a session is its dataset names; the files it was given are listed in its README only. The
  Download zip is the session folder and the result pages of the calls the answer cites (`hic export` makes the replay
  bundle). A numbered list keeps its numbers across a table, an answer's table headings wrap, the agent's question
  card renders its `code`, and `library_qc` keeps each legend inside its panel.
- **The report's links work wherever it is opened.** `hic ui` and `hic serve` serve a session's report at
  `sessions/<id>/report/report.html`, with its `figures/`, `tables/` and `calls/` beside it as in the session folder,
  so its pictures show (they were all missing under `hic serve`). A call's result page is placed in the session's
  `calls/` when the call ends and the report links it there, so the zip holds it once; "More figures" lists only the
  figures the answer does not show; and `hic compare` links its measure's figure rather than drawing the same one again.
- **From a trial with CustardPy users.** An agent whose own sandbox stops `hic` says what access it needs instead of
  redoing the analysis. `hic serve` runs as many questions at a time as the machine has 16-core shares (at
  least 2; `serve_max_jobs` still wins), a queued question's reply and page say what it waits behind, and the links
  in its replies use the address the agent reached it at, so a tunnel on another port needs no `serve_public_url`.
  `hic register` prints a proposed `--condition … --replicate …` line when sample names read as replicates
  (`Hap1-A/B/C`, `Control_1/3`), lists the sample names when a `--condition` names none, and records Arrowhead's
  contact domains beside the loop calls. `hic samples` folds the feature files to one line a kind (`--detail` gives
  each path). Maps handed over with a question reuse the dataset that holds exactly them, and a new one is named after
  its folder, not `ask-<session>`. A wide answer table on the session page uses the whole column. The FAQ's
  Troubleshooting part says what is going on before what to do, and what to tell the agent.
- **HiCAgent is now under the MIT License** (it was Apache-2.0), the runtime and the asset set alike: `LICENSE`,
  `NOTICE`, the package metadata and the agent plugins say MIT. The third-party resources listed in `NOTICE` keep
  their own terms.
- **An agent that cannot start says what to do.** "Logged in" is what Claude Code (`claude auth status`) and Codex
  (`codex login status`) say themselves, not that a login file exists. `hic doctor`'s Own code starts each headless
  agent once as a run would (`--version`, in the Apptainer sandbox) and names the step that fails. A Codex installed
  with npm runs in the sandbox (the native program its `codex.js` runs is bound, not the script). `hic serve` refuses a
  profile that cannot start at submit, on the page and over MCP; the Submit page shows it as unavailable; a job that
  could not start shows Needs action. Each says the reason and one fix: who acts, the command, then what happens.
  Codex with own code off on a machine without user namespaces says so (not "no sandbox"). The Submit page and
  `hic_profiles` list the models each agent can use here, read from the agent and its configuration.
- **`hic demo` is removed**: `hic register` takes the example maps' public URLs and the agent answers the question;
  say the sentence in `docs/your-data.md` ("Example data") to your agent instead.
- **The person talks, the agent types.** `hic` with no arguments, the installer's last screen, the README, the install
  and your-data pages and the project site start from what to tell your agent, with one sentence to say; the typed
  commands are folded. The Quick start is one agent-led walk on the demo maps with three cards, and a new Examples
  page shows each use case in full on published maps. The agent asks before comparing conditions when the user has
  not said whether the replicates are biological or technical, or the files do not say the assembly.
- **The session's report without a step.** `hic session answer` makes the session's report and figures, as `hic ask`
  and `hic serve` do; `hic report --public` cuts absolute paths in the question, the answer and the problem lines; a
  failed call no longer costs a figure its map; `hic methods` leaves out failed calls and settings a call did not
  read.
- **One session at a time on a shared server.** `hic history` and `hic problems` read your own session by default (a
  headless run's, or the open question of a chat; `--session ID`, `--all` for the whole work folder), and the MCP
  `hic_history` and `hic_problems` take `session=` (the id `hic_run` or `hic_submit` gave) or `all=true`, refusing to
  mix users' calls when the server holds several sessions and neither is given. A session's figures are numbered in
  one list, the pictures its answer names first in its order: `hic_job`'s list and `figure=N`, the session page and
  the report all use it. A `<br>` an agent writes in a table cell is a line break, not text. The session zip also
  holds the tables the answer and the result pages of its cited calls name (a query step's per-chromosome table),
  not every job file.
- **Interactive or headless, chosen at submit.** A question handed to `hic serve` (Submit page, Advanced: How it
  runs; `hic_submit run=`) or `hic ask` (`--headless`) runs **interactive** (the default: the person comes back, the agent
  may stop with "Question for you:" under `hic serve` and draws figures that help a reader) or **headless** (it runs to
  the end with no questions, takes the reasonable default where it is unsure and writes it under "What it depends on").
  The choice is recorded (`run` in the session record). The prompts differ in a few lines only, and the library does
  the same either way. A headless session's page leads with the conclusion, then the analysis process (the agent's
  steps in order, then the section's calls in order from the records: what each computed on, library rules, what to
  keep in mind), then what it depends on, figures folded; `hic session answer --help` says how to write it.
- **A report a bioinformatician reads.** The session page and the report are the agent's answer, laid out by
  question, joined to the run's records: the conclusion first, the figure it rests on beside what was done and what it
  depends on, and each number the agent cites, "(call 9)", a marker that opens that call's record in place (what it
  computed on, the choices set by the agent or a library rule, what to keep in mind, its main reading, a link to its
  page). Under each figure and table a line says, from the records, what its calls computed on (maps, chromosomes,
  resolution, depth, the settings the agent changed). A call that failed and was run again is the earlier try of the
  call that ran it, out of every count; a caveat of the design several calls share is said once; what no answer
  cites (other calls, other figures, the run as a whole) is folded at the end; "In short" lists each question's
  conclusion. `hic session answer --help` says how to write the answer (the start and ask lines, the `hic ask`
  prompt, the skill, USAGE and the MCP guide point to it, and `hic_run argv=["session", "answer", "--help"]` gives it
  remotely); `hic session answer` and `hic_run answer=` refuse an answer that cites a call the run log does not have
  or a file that is not there. Settings and counts read as a person writes them (500 kb, chr21:24–32 Mb, 9,632, ~9,630
  for a count stored to three figures). The "What it rests on" table and its folded tables are gone.
- **Replicates side by side, differential contacts drawn.** `contact_map` and `contact_correlation_map` with
  `units='samples'` draw one map per library (before, the replicates were merged whatever the units), and
  `region_tracks` gives each library its own row with its own loops. A new `differential_overview` figure draws a
  `differential_contacts` call: its MA plot and a genome overview of the fold change with the calls marked. On the
  pages, figures of one kind share one caption and a wide figure takes the whole row.
- **Figures as the call ends.** A call whose analysis has a library figure draws it when it ends, into its folder
  (`figures/<figure>.png`), and its result page names it under Figures (a query those of its steps, a comparison
  those of the measure it compared); the call's web page shows it under the result, and the session's report takes it
  as drawn. A figure is drawn in the analysis image when hicrun's own Python has no matplotlib (the installer's
  holds PyYAML only; before, such an install drew no figure at all). There is one behaviour: `HICRUN_MODE` and the batch/interactive distinction are gone, and every finished
  session gets its report. `hic figure render <figure> <call>...` takes calls (run log numbers, ids, folders) as well
  as job folders, writes into the session's `figures/` in a session, and its help lists what each figure draws from;
  `hic_run` runs it for a remote agent. `region_tracks` draws several regions side by side (one column each: the calls
  of one setup at other loci), rings the registered loop calls (HiCCUPS, Mustache) and their anchors, and draws the
  ratio readable by default (empty pixels blank, at most 100 bins across, a 3x3 median; parameters turn each off).
  `loop_pileup` and `domain_pileup` take up to eight conditions (the ratios in a second row). `compartment_saddle`
  draws one saddle a condition (its maps' mean), each map's strength as a dot and each chromosome's strength under
  them (an empty saddle cell no longer costs the figure). `decay_curve` draws each condition's mean with its maps'
  range and the ratio to the control (each map to its registered paired control where there is one). Two new
  figures: `library_qc`, the per-sample QC (read pairs, duplicates, valid pairs, cis and trans, cis by distance) of
  `library_batches`, and `boundary_profile`, the insulation around the reference boundaries per condition with the
  boundary counts by map (`boundary_comparison`). A job two calls share is drawn once, and the report names the call
  and analysis of each picture a call made itself and leaves out the line of a figure that could not be drawn. The
  `--detail` page of a measure or query names its figure.
- **Pipeline QC.** Juicer's statistics beside a `.hic` in `aligned/` are a map's pipeline QC, and `library_batches`
  reads pair orientation by distance from pairtools stats (`orientation.tsv`, the FR share below 2 kb).
- **Defaults on fewer layers.** Where the maps do not all store a layer of `loop_calls`' default `dots_resolutions`
  (the demo has no 25 kb layer), the call uses the shared layers and says so in Choices instead of failing.
- **Definition pages.** `hic describe <name> --detail` names every parameter with its default under the description,
  and the other parameters come before the readings.
- **What a person reads.** Reading a result page opens with the session page in `hic ui`; the session page's Choices
  table keeps its names whole; the empty Sessions page says to start the agent in the project folder and ask;
  `hic serve --help` no longer suggests a stock password; the Quick start cards show readable crops.

- **The call result has four parts**: Problems (gates only, each with what it means in full and `->` what to do),
  Choices (one line: yours, decisions left at a default, the rest), Result (one table per section, `reading | value |
  basis or range`) and More (the files). The answer block, the agree lines and "depends on choice" are gone. Two
  readings of one thing stand side by side, and where they differ in sign the third column says `opposite sign to
  <reading>`; a `settled:` line says where the call's data chose; a fork (`F<k> open`) is opened where two
  declared ways to read one thing conclude differently: a query's declared conclusions, or on a measure page or a
  comparison the direction of the rows the two share (by the row's interval) or their order; where they agree they
  are one sentence with each its numbers. `PROBLEMS.md` beside the run log gathers the run's problems and open forks.
- Each Result row is named by what it reads (`(main: ...)`, `(...)`, `(differs by ...)`).
- A call over two or more conditions where some condition has one unit gets one design gate, `one unit a condition`.
- A comparison's design line says where each side lies in the batches, the units the primary test leaves out and
  what it reads; `comparison.tsv` gains `differs_by` and `n_assignments`.
- A condition name the registry does not have is refused with every condition and its samples; hicrun called inside
  a container is refused with the reason. `factors=` (the 2 x 2 interaction) is gone from `compare`.
- The comparison row over all units (`batch not controlled`) gives its units against the reference range, as the
  primary row does.
- `hic samples` lists each sample's registered feature files (a published loop list, peaks) in a `features` column
  and by path below the table; they are given to the measure that reads them, and no reading stands beside on its
  own any more.
- An input a measure makes itself when it is not given (`reference_loops` makes its calls with `loop_calls`) is named
  in Choices, and its problems are printed in full. A failed job's error line keeps up to 1200 characters.
- A reading along the values of a choice (`across`) gives each sample at each value; an empty row says `no value` and
  why. A dict is taken only where an input's Python forms give `{name: table}` (named files) or `{sample: path}`.
- **A call says when it starts what runs**: one line on stderr with the jobs to run and those already computed, the
  cores, the rounds, a job's measured time, and an expected end where this work folder has timed the measure before
  (none when equal-depth draws follow). Each query step that runs jobs prints its own line.
- **`hic describe --api`** prints the call contract of `import hicrun` (signatures, the values each argument takes,
  the fields and methods of datasets, samples and results), generated from the code. `--detail` gives each input's
  Python forms; an argument error names them and one valid call, and an unknown parameter's error says the call is
  valid without it.
- `hic describe` with several names prints pages whole up to about 6,000 tokens and names the rest with the command
  that prints each, so no page reaches the agent cut; a text a page above printed word for word is named (`as on
  <page> above`).
- A per-sample reading over several conditions lists its rows by condition in the call's order (up to three by name,
  else their range with the rows at its ends named); other readings list every row up to eight. A `column=value`
  part every row of a condition names alike is said once after the condition.
- The status no longer prints `0 open forks`. A decision taken on a fact of this call carries the fact on the
  Choices line (`depth_draws=0 [maps differ in depth: depth ratio 12.7, ...]`).
- `compare`: the primary row says where its units lie on the row beside it when that differs; where a contrast is
  read on two sets of units, its beside and across rows start with the units they read. A beside or across reading
  with no value in any row is listed under `not compared` instead of refusing the call; `compare` on a column empty
  in every row stops and says so.
- `PROBLEMS.md`: a problem several calls raise with their own numbers keeps one line per call, and the meaning they
  share follows once (`For each:`).
- The compartment query pages print the strength change in each distance band beside the all-distance row, and with
  `others=` each other condition's row carries its tested strength change against the reference.
- **compare by row key**: a measure that declares `id_columns` is compared key by key (`where=` with exact values,
  `*` patterns or lists), the primary p of every key and contrast in one BH family, up to 12 key x contrast rows a
  page; `result.by_key` gives each key's result. Chromosome sensitivity (the effect with each chromosome dropped in
  turn) appears where the measure declares additive blocks. The Depth section states its scope and denominator.
- **Ordered conditions**: where the registry orders three or more compared conditions (`series: {time: <field>}`),
  `compare` adds the trend over the order (Jonckheere-Terpstra over units) and each step between neighbouring levels,
  by stratum (`order` section, `order.tsv`, `result.order`).
- A value read against a background prints it in its own sentence (`0.52 vs WT among themselves 0.47`).
- A registered input for the dataset's assembly (a gene annotation) is bound when it is the sole match and left out;
  with several, the problem names them and the call for one. `map_halves` labels halves `<sample>_half1@<split>`.
- `boundary_comparison` no longer carries the per-pair TADCompare `one unit a condition` gate to its page where its own
  tests read two units a side or more; `genes_near_boundaries` takes `background_boundaries={set name: boundaries}`.
- **Install and setup.** `curl -fsSL <origin>/install.sh | bash`: no root, Python by uv, `hic` in `~/.local/bin`,
  everything under `~/.hicagent/` (`config.yaml`, `images`, `references`, `registry`, `work`); `--uninstall` removes
  only what the installer recorded. `hic doctor` says what is ready and the command for what is not (`--disk` for
  sizes); `hic demo` runs a public Micro-C question end to end (about 8 minutes the first time). The config is
  `HICRUN_CONFIG`, else `~/.hicagent/config.yaml`, else `/etc/hicrun/config.yaml`; environment variables still win.
- **Engines and first use.** Apptainer, Docker or Podman (`engine:`); an image a job needs is downloaded and
  checked by sha256 (Apptainer SIF, or an OCI archive for Docker and Podman), and an assembly's references (hg38,
  hg19, mm10, mm39) are prepared the first time, with the download size and free disk printed first. `hic setup
  images|references` does it ahead; `hic clean` frees only what hic fetched. Podman has not been run end to end.
- **Agents.** `hic setup agents` gives Claude Code, Codex and the other found agents the skill (it pre-approves
  the analysis subcommands only); `hic ask "<question>" --data a.mcool b.mcool` runs one without a chat (Codex on
  Apptainer needs `--full-access`).
- **Day to day.** `hic register <name> <files>` makes your maps a dataset; `hic wait` follows a call started in
  the background (a line a minute); `hic history` and a bare `hic` find earlier sessions; `hic ui` shows every
  call in a browser; `hic methods` drafts a methods paragraph from the ledger; `hic ledger` prints a table on a
  terminal (JSON lines when piped or with `--json`); `hic python <script>` runs your script with `import hicrun`.
- **Sharing a run.** `hic export <session> <folder>` writes a bundle with the pages, the ledger's jobs and a
  `reproduce.sh` that reruns the recipe jobs and checks each output (Cooler files by content); any missing record
  or unchecked output makes the check fail. Maps and references are external inputs with their checksums and URLs.
- **Chat sessions.** In an agent's own chat, `hic session start "<question>"` (`ask` for a follow-up) and
  `hic session answer` frame a question, so `hic ui`, `hic history` and `hic export` show the question, its calls and
  the answer as they show a `hic ask` session; the skill tells the agent to run them.
- **Docker's containerd image store** (Docker Desktop, Docker Engine 29): an image loaded from a checked archive is
  found by the ID the load gave and run by it. Downloads and pulls print one progress line. `hic doctor` reports a
  credential helper in `~/.docker/config.json` that is not on PATH.
- **Failures.** A known failure prints one line with what to do (`--debug` or `HICRUN_DEBUG=1` for the traceback); a
  session that ends on an error, or whose process is gone, reads `failed`; `hic ui` takes the next free port.
- **The pages of `hic ui` and `hic serve`.** A console: a side navigation (Sessions, Submit, Datasets, Analyses,
  Settings), then each page's breadcrumb, title and actions, a line of what it is (agent and model, own-code mode,
  data, time and cost), "On the server: cd <folder>" with a copy button, and tabs that are pages of their own (a
  static copy works without script). Sessions is one table, running first, with a status filter and a search; a
  session has Overview (the answer, what it rests on, recent calls, its files; while it runs, the call running now and
  the steps so far), Calls, Figures, Files and Log; a call has Result, Tables, Figures and Files. The Files tab lists a
  session's folder and its calls' files and opens each read-only by kind (a picture, code with line numbers, a table's
  first 200 rows, Markdown), only what those lists hold. Colour marks only what asks for attention: a problem, a
  failure, a run going on. The report is the same page without the navigation.
- **The session folder.** `<work>/sessions/<id>/` has one layout: `README.md` (what is where, written by hic from the
  record: the question, agent, model and own-code mode, the answer, each call's folder and result, each script with
  what it reads and writes, each figure and table, the lines that rerun it), `answer.md`, `scripts/`, `figures/`,
  `tables/`, `report/`, `log/` (prompt, transcript, logs) and `session.json`. The headless agent's prompt gives it the
  layout, and what it leaves at the top is moved into place when the run ends. The zip and `hic export <session>`
  unpack to the same layout with the README on top; `hic ask`, `hic_job` and `hic_run` say the folder on the server.
  Older sessions read as they are.
- **Depth as a choice the data decide.** Where the compared maps differ in depth by 2× or more, the compartment
  queries' and `compartment_strength`'s own-E1 strength marks `depth_draws=0` as `(default, the data decide)` with the
  ratio and the call to rerun at equal depth.
- **`hic serve`.** HiCAgent as a service on the machine that holds the data: a Submit page, an MCP endpoint
  (`hic_submit`, `hic_job`, ...) through which a remote agent submits questions, and a queue of headless agents (Claude
  Code, Codex; Agy experimental; the model is a choice) that each run a question as a session with a work folder of its
  own. A running session shows a light page; a finished one gives the answer, what it rests on (decisions, problems to
  handle, open forks) and the figures worth looking at, and a standalone report (`hic report`). A job can fix
  parameters and take another library version the laboratory lists (`serve_asset_refs`); "Run again with other
  settings" opens the form with a session's question, agent, model and own-code mode. The model and the own-code
  mode are chosen at submit (`hic_submit model=` and `own_code=`; empty is the profile's): any model the agent's login
  serves, and only the modes that run on this machine; a profile whose `own_code` is set keeps it. `hic_job` with
  `wait=50` names the call running and for how long, in one short line when nothing moved; it lists the session's own
  figures with the report's. A remote agent can run `hic query`, `hic measure` and `hic compare` on the server
  itself with `hic_run` (the server owns the process, so no shell timeout of the agent ends a long call) and read the results with the
  read-only tools, and read the code behind an analysis with `hic describe <name> --code` (`hic_describe` with `code`); its calls are recorded as a chat session. An answer returned by `hic_job` is cut at a blank line, not inside a
  problem. `hic_run` returns the call's result page (not the lines the steps printed on the way). A headless agent may give a shell call up to 2 hours. `hic serve` answers requests in threads, so a call that waits (`wait=50`) does not hold up the others. A remote agent takes results home: `hic_result` `page=files` and `file` read the tables a call wrote a page at a time and return its figures as images, `hic_job` `figure=N` returns a job's figure, and `/export-<session>.zip` (linked from `hic_job` and the session page) downloads the run bundle. `hic_job` reads a long answer in parts (`from`), and the MCP instructions and `docs/serve.md` say how to use the service from an agent (what to give as the question, how to wait). It listens on 127.0.0.1 and has no accounts.
- **Your own data, from where it is.** `hic register` names files that share a name (a pipeline's one folder a
  sample, such as CustardPy's `<sample>/cool/contact.bwa.q30.mcool`) by the folders that tell them apart, names a
  symbolic link by its own name, reads condition and replicate from names like `Control_rep1`, takes `--condition` and
  `--replicate` by sample name, and checks the names before it reads a file. It takes public URLs too: each is
  downloaded once into `~/.hicagent/data/<dataset>/` and recorded. `--replicates biological|technical` says what the
  numbered replicates are (written as `biological_unit`), so a comparison counts its units from the registration
  instead of saying they are unknown; not given, it says so as before. The installer no longer writes `work`: results, the run log and
  sessions go to `./hic` in the folder a command runs in, one per project. `hic wait` takes several calls, as its own
  "run `hic wait <ids>` again" line names them. A headless agent's shell call defaults to 2 hours, so an analysis it
  starts in the background is no longer stopped at 10 minutes; the skill says to give such a call the longest timeout.
  The MCP instructions no longer promise an answer in ten minutes. `hic history` through the MCP endpoint of `hic serve`
  no longer fails. The stdio MCP server `hic mcp` is removed: an agent on the same machine has the shell and the
  skill, a remote one the endpoint of `hic serve`. From a CustardPy sample folder `hic register` also records the
  pairtools QC (`library_batches` prints the mapped, duplicate and valid-pair fractions beside the composition it
  reads from the maps), the loop calls already made (HiCCUPS, Mustache) and Fit-Hi-C's significant contacts as feature files that
  `reference_loops` and `loop_strength loops=` take; the loop readers take Fit-Hi-C's merged lists and Mustache's.
  Files that do not record their assembly are registered as `unknown`, not guessed: the last line says so with the
  command that gives it (`hic register <name> --assembly <build>`), and a call that needs the genome's references
  says it again; an assembly the maps' chromosome sizes contradict is refused. Registering under the same name again (the same
  files, or none) changes only what is given and prints what changed; other files under a taken name are refused with
  how to go on. A call that the agent of `hic ask` or `hic serve` left running is stopped when the run ends. `hic query` and `hic measure` typed in a shell run in a process of their own, so a
  killed shell (an agent's time limit, a closed terminal) leaves the call running and `hic wait <id>` picks it up;
  Ctrl-C still stops it. `cores=<n>` sets the cores of one call. `hic wait` prints a line only when the call moves
  on; `hic history` and `hic session` count calls alike and name the killed ones; `hic compare` takes a measure's
  call (folder, run log number or call id) and reads its readings as the result object does; `hic doctor` prints
  the settings only with `--settings` and ends with the next step for this machine (`--next`), which is also the
  installer's last screen; `hic --help` groups the commands. The installer asks nothing at its end. The headless agent
  of `hic ask` and `hic serve` is the agent the evaluation measures: Claude Code (permissions skipped) and Codex (full
  access) run code of their own in the same Apptainer sandbox, launched as the evaluation launches them (`own_code`
  per profile, the same for both; where no sandbox starts, Claude Code keeps hic's commands, Codex its own sandbox
  under Docker or Podman and is refused under Apptainer; `hic doctor` and each run's first line say which). `hic ask
  --full-access` and `ask_full_access` are gone.
  From a laptop: `hic serve` prints where its pages and endpoint are, and `hic serve --print-mcp-config` the tunnel
  and the lines that register the endpoint in Claude Code, Codex and the Claude app. The endpoint is laid out as the
  skill is: a few lines of instructions and a sentence a tool at start, the guide (`hic_run argv=["guide"]`, the
  skill's own guide after a preface that maps commands to tools) when the agent first analyses. `hic_run` registers
  maps (`register`), a finished call gives the session page link and its zip, `hic_result page=files` lists and
  reads a call's job tables, every reply gives work-folder paths relative, and `hic_jobs` and `hic_settings` are gone
  (`hic_history` lists the jobs). `docs/install.md` opens with where to install for each situation.
- **Figures for people.** A session's report draws `loop_pileup` (aggregate loop O/E per condition and their ratio),
  `domain_pileup` (rescaled TADs), `region_tracks` (each condition's map as a triangle, their log2 ratio, and the
  insulation, E1, DRF and DI tracks of the same session under it, one line per sample) and `scc_heatmap` (replicate
  similarity with its clustering), one of each before a second of any; decay curves are coloured by condition. A
  figure may read several measures and the tracks of others. `contact_map` and `contact_map_ratio` take `shape`
  (square or triangle); `compartment_profiles chrom=genome` draws every chromosome. An equal-depth region map of
  merged replicates is no longer balanced genome-wide before it is drawn (the same tables, 153 s against 730 s on
  one trial region).
- **Figures.** A new asset class: `assets/figures/` holds figure definitions (a script over the tables of a session's
  jobs) and `assets/reports/default.yaml` says which are drawn for which analyses; `hic figure list|render` and the
  report make them after the run, so nothing the agent reads changes. Three come with it: the decay curve, the
  insulation profile, the compartment saddle.
- **Changing the library.** `docs/assets.md`: the library is a git repository; change it on a branch, check it with its
  tests, run the same question with the branch, compare the two result pages.
- **Speed.** The YAML of the definitions is read with libyaml where it is installed.

### For people who write assets

- **Readings declare only what the page prints**: `of`, `neutral`, `basis`, `absent`, `why_empty`, and `change: true`
  for signed changes (a sign fact needs both readings signed). `sense`, `least_difference`, `test`, `ranks`,
  the old `against`, `found_when`, `defined_where` and `lower_bound` are gone: intervals, tests, shares and q are the recipe's
  columns, named in `basis`. The first clause of a reading's `answers` names its row.
- **Queries return records**: `hic.gate`, `hic.reading` (with its `conclusion`) and `hic.fork` (open or settled). A
  query reads a comparison through `hicrun.result.compared_row` and checks conditions with `Dataset.check_conditions`.
- New reading fields: `against: {column, label}` (the number a value is read against, printed in its sentence;
  `{column}` in the label takes the row's value), `fork:` on a beside reading with `differs_by` (two established ways
  to read one thing: compare and the measure page open a fork where they differ), `direction: true` on a signed across
  reading, and `by_chromosome` on the main reading (additive blocks for chromosome sensitivity).
- `registered_inputs: {<input>: {type, role, missing}}` binds a registered set of the dataset's assembly to an input,
  and a problem's `registered_input` names the input it explains. A `{name: table}` input whose names are registered
  samples carries their conditions into the job (`input_groups`).
- New definition fields: `input_tables` (the table of a given result an input reads, or by the measure that produced
  it), `id_columns`, `balanced_trans`; `when_source` for a gate's threshold. A gate's `means` is printed whole.
- New definition fields for inputs made and handed on: `made_by` (`params` or `all`, `when`, `each`), `pooled_by`
  (one job per condition), `inputs_when`, `equal_depth_branch: as_given`, an output's `label_column` and
  `united_by`, and `joined_inputs` (the chromosomes each joined input's call read, in `input_chroms`). A text column
  named in a reading's `basis` is printed as written. `inputs_at` no longer takes `grid`.
- `recipes/_selection.py` reads the `selected_on` column shared by loops, boundaries and compartments;
  `_hic.read_job` gives a job's maps the first map's chromosome names; `_hic.chromosome_parts` splits a reading into
  the autosomes and X.
- `recipes/compare.py` computes every number of a comparison; the runtime's `blocks.py` is gone.
- `cost` states measured minutes: `minutes_per_sample_100kb` is the median of recorded jobs at 100 kb and
  `minutes_range_100kb` their 10th to 90th percentile.
- A query that runs a step on a part of its design declares the step gates its own tests answer,
  `QueryResult(replaces=[...])`; they stay on the step's page.
- **Tests** are pytest in the assets repository: `scripts/test/integration.sh <images> <core> [-k ... | --row <id>]`,
  one row of `tests/cases.yaml` per recipe call with archived outputs and `records.json`, `--record --row <id>` to
  write a row, `--references` before a release. `checks/run.sh` is gone.
- **Images** (`images.yaml`): `source:` gives `docker`, `url`, `build`, and for Docker and Podman `oci_url`,
  `oci_sha256`, `oci_image`. `same_results_as: {image, measures}` lists the measures an image gives the same outputs
  for as another (equal in content in both arms of `--references`); with `prefer_light_images` on, the runtime and
  replay run them there. The asset tests run in each measure's own image, under `HICRUN_ENGINE`'s engine, and in the
  substitute with `HICRUN_PREFER_LIGHT_IMAGES=1` (AUTHORING, Images).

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
