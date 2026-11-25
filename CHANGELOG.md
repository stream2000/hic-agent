# Changelog

## Unreleased

### Engine

- `presentation: classic | layered` (config key or `HICAGENT_PRESENTATION`; default `classic`; `hicagent/layered.py`): under `layered` the
  result folder also holds `ANSWER.md` (per asked part, every reading of the summary step with its table and reading tag, counts
  where a reading has many rows, the flags on those numbers, the parts nothing answers), `cards/<measure>.md` (the card text as
  `detail(section="cards")` returns it; `cards.md` becomes their index), `tables/INDEX.tsv`, `data-notes.tsv` (one row per note the
  selection or the data produced, with the sample and chromosome it names), `LIMITS.md`, `METHODS.md`, `CITE.md` and `TRUST.md`; the
  README keeps its sections and order, points at `ANSWER.md`, and its "How far to trust it" is counts plus `TRUST.md`. The `run`
  reply is the status line, the report for the user, the banner of a partial run and the pointers and counts; a plan's "Steps to
  run" moves to `plan/<plan_id>/STEPS.tsv` beside `PARAMETERS.tsv` and `LIMITS.md` in the caller's directory. Under `classic` nothing
  new is written or said (a listing of the folder is read by the agent, so a file there would be the treatment): the replies, the
  folder and the receipt are as before. The receipt, provenance, card text, plan page and `detail` are unchanged under both.
  Tests: `test_layered_files.py` (the class lint: every part has a block and every reading of its measures is named with its table;
  the README keeps its sections; classic writes nothing new).

- Plan page (`how.chroms_source`, kind `homologs_pooled`; class: two homologs of one declared base chromosome in one `chroms` value, general): a run
  over chrXmat and chrXpat together gives a table that names a chromosome a row for each homolog, but a value the run gives once
  (a pair's value, a verdict, a median over all positions or distances) pools them, and the Q13 EC-n9b answer read insulation and decay
  that way and could not say which X changed. The plan now says so and names the route: one run per contig (`chroms: [chrXmat]`, then
  the other), which the insulation measures already run on (a `contig_base` contig reads its base's tracks). Class test:
  `test_contig_base.py` (the rows, the line, and that every kind of row has its own line).

### Measures

- The library as a file (lane L2; presentation `layered` only, `classic` replies are as before). Every core measure has an asked
  quantity, declared once in `composition.yaml` (`same_quantity:` phrase -> measures with their method; `no_quantity:` with the
  reason), and the measures under one phrase with a method each are different methods for one quantity. A measure's `label`
  (`field_standard`, `alternative`, `lab_default`) and `label_basis` (papers and words; never read off a group, never a paper's
  result) are in its file. With `presentation: layered` (config key or `HICAGENT_PRESENTATION`) `find` writes `library.tsv` into the
  workspace (family, measure, title, quantity, method, label, label_basis, same_quantity_other_methods, unit, data_lacks; the
  catalog's fixed order, nothing ranked) and replies with the questions, one line per parameter set, and the measures of the
  quantities the request names (grouped by quantity, in catalog order, each with method and label), a line saying it filtered, which
  quantities and request words matched and where the full list is, and the reminder to describe two candidates; no match gives the
  families. `describe` has a `same_quantity` entry under `layered`. Under `classic` nothing of this is read (a test refuses the
  read). Lints and regressions in `test_same_quantity.py`.
- "secondary reading" is gone from the set's text (class: a reading named by its position, not its source; general): the own-E1
  grouping reading (Schwarzer 2017), the AA x BB / AB^2 formula on each sample's own classes (Gu 2026), the union-of-calls loop
  strength, the P(s) loop-size reading, the either-end flag reading; a test refuses the phrase in `sets/`. A summary row may carry
  `source:`.
- `key: true` on a summary row (class: a measure whose rows all carry a region says "no single number; read its card"): the row's
  values reach the card's opening line with their table. `cis_trans_probability` declares the plateau distance and the cis/trans
  ratio at the longest distance; the 42 other measures with no region-less row are listed with a reason in the test.
- `crossed_insulation_pairs` (class: a column name implies a pairing or identity the row does not have; general): in the `across`
  rows `sample_a` is the control that called the positions and is not measured there, and `median_a` was the mean of the other
  controls, which an agent script read as the donor-matched medians (-0.039 against the true -0.057 / -0.050). The columns are now
  `calling_control`, `a_measured` (false in those rows), `level_median_depth` (was `median_a`) and `median_depth_b` (was
  `median_b`); `pair_contrast` reads the new names and gives no `paired_change` where `a_measured` is false (it used to print the
  level of the other controls as the paired change). `boundary_insulation_change` has a card line that the across rows are not
  donor-matched and that no donor-matched insulation difference is delivered (the per-sample medians of `compare_positions` and
  `held_out_boundary_depth` give it; not built). A lint over delivered column names (`test_delivered_column_names.py`) refuses a
  table that has `sample_a` and a per-side value column without `a_measured`, unless every row is measured (listed with the reason).
- `insulation_differential` (J, general): the card now says "the call set depends on depth: N at full depth, M at equal depth"
  when the equal-depth count is below one third of the full-depth count (a stated library choice, with its basis; nothing is
  said without equal-depth draws). The check found lost power, not a normalisation defect (the standard error of the paired
  difference rises at equal depth, effect sizes and mean insulation agree), so no source fix. The row option
  `depth_dependence: {below, basis}` is general (`measure_schema.py`, `cards.py`). No library measure reads its positions.
- `tadcompare_boundary_classes` (TADP, general): when the design pairs the samples (the registry's paired_control, or a shared
  batch; one control sample per compared sample), TADCompare 1.20.0 is also run on each donor pair, and the card gives each
  class's share per pair with its median and spread (range, quartiles) over the pairs, plus how many pairs give each boundary
  the same class. Strength Change stays apart from the position classes (Shifted, Split, Merge, Complex). The pooled-condition
  run stays, as the named beside reading `condition_handling:pooled_condition`, and its limit is now a card line that says the
  donor pairing and the replicate spread are not used. A condition that is not paired has no per-pair rows and says why.
  A class check lists every fragment that pools replicates by condition. `insulation_differential` now points to this measure
  for the boundary change classes.
- `class_comparison` (class: a median ratio of a signal against its genome or reference median; general): on a signed scale the
  ratio is not a quantity, so `median_ratio` is empty and the class median minus the reference median is given in the track's own
  units (`median_difference_to_reference`, `estimate_kind`, `estimate_unit`). Signed is decided from the declared unit (a log or
  standardised score), from a measured value below zero, or from a reference median not above zero, never from the track name
  (shared helper `_class_comparison.signed_scale`). Q15's lamin log-ratio track (genome median -0.712) read 1.48 for a class the
  rank-sum put below the genome. `signal_by_compartment` inherits it (new columns, a summary row for the difference, a card line of
  its own, the old "a ratio of log-scale values is a ratio on that scale" sentence removed). Class lint
  `test_signed_median_ratio.py`: a measure that delivers `median_ratio` with `reference_median` must also deliver `estimate_unit` and
  the difference; no operator divides by a reference median outside class_comparison. Positive tracks are unchanged apart from the
  three new columns.
- `compartment_axis=e1_unless_off_axis` also replaces a dominated E1 (AXIS2; general, a library choice). Q01 R3: 9Y_1 chr10 kept E1
  at |rho| 0.1174 against E2 0.5389 (9Y_2 chr10 switched; 9Y_2 chrX kept E1 at 0.24 against 0.78): an off-axis PC1 that inflated
  chr10's switched genes about tenfold. New parameter `axis_dominance` (default 2, with its basis on `compartment_call`): another
  vector is taken when its |rho| is at least `axis_dominance` times E1's and beats it by `axis_margin`, beside the floor clause
  (unchanged); `axis_reason` e1_dominated_taken, `axis_note` names it. The Q01 EC-r2 rows that must stay on E1 have ratios of at most
  1.54 (1.32, 1.54, 1.19, 1.02, 1.37, 1.41, 1.59), the ones that must switch 3.3 and more, so 2 separates them. The axis line of the
  compartment cards names these regions too, and a second line says when replicates of one condition land on different axes for a
  chromosome ("Axis differs between replicates on chr10 (9Y: 9Y_1 E1, 9Y_2 E2)"; said, not a default change). `test_weak_choice_lint`
  verdict of `eigs_cis.choose_axis` names the clause. `gc` and `E1` unchanged. Changes the axis (so ids) only where a region has a
  dominated E1.
- New measure `insulation_differential` (J, general): where along the genome insulation changed between conditions with
  replicates. Every bin of the insulation tracks is tested per condition against the control on the replicates' own
  insulation depth (-log2 insulation score): a Welch t-test, or a paired t-test when the registry's paired control (or
  batch) pairs every sample, then Benjamini-Hochberg over all tested bins of the comparison (genome-wide). It reports the
  count of positions at q below `fdr` (default 0.05), their split into stronger and weaker, and how many are a control
  boundary; the position table has delta, t, df, p, q, n per side and the reason a bin was not tested. Fewer than two
  replicates (two pairs when paired) is a row with `n` / `min_n` / `not_evaluable`, not a crash. It runs beside the
  boundary family and gives no verdict; `boundary_per_boundary_change` is unchanged and joins by `control_boundary_id`.
  The source and its limits (no published method states this test for insulation scores; the plain per-feature test of
  limma without variance moderation) are in the measure. A class check lists every track type of the library with its
  per-position differential reading or the reason it has none.
- `decay_curve` (PS, general): the card's second-diagonal headline is the reliable local peak of P(s) itself (Gibcus et al. 2018),
  no longer the derivative peak. The derivative peak, its slope, prominence and maxima stay on the card as a `Remark`, a companion
  reading (`second_diagonal:derivative_remark`). P(s) is delivered on two counts, one row of each in `ps_curve`, `ps_peaks` and
  `ps_maxima` (new `counts` column): the balanced contacts over the valid pairs (the primary reading, cooltools' practice, still
  the default) and, beside it as `ps_counts:raw`, the raw mapped counts over the possible pairs in bins of ratio 1.12 (the P(s) the
  paper describes: the opportunity correction is the division by possible pairs, checked by hand on a masked small cooler). The
  card prints both peak positions per sample. A sample with no reliable local maximum says "no reliable P(s) peak at this depth"
  and the number of maxima found; it never falls back to an unreliable one. The parameter `ps_counts` is removed: both counts are
  always delivered, so there is nothing left for it to choose. A class check (`test_headline_reading_lint.py`) fails when a
  measure's headline row is a tagged companion, when a `Remark` row is not a companion, or when an untagged headline reads a table
  the measure delivers as secondary (five boundary-family instances are listed, not changed).

- New measure `subcompartment_profile` (SUBC, general): name the classes of a labelled partition from the data's own marks, not from
  their order or a paper's calls. Per class and registered mark: the class median over the genome-wide median, the rank-sum of the
  class against all other intervals, and for interval sets (NADs, LADs) the bases the class shares with the set over the same count
  when the class is moved at random along the genome (circular shift); a Benjamini-Hochberg q over every class x mark of a
  partition; the direction (up, down, none); and, on every row, the provenance of the mark against the cell of the classes
  (`same_cell`, `reference_line` when the mark declares another cell, `cell_not_declared`). A class is named A1, A2, B1, B2 or B3
  only where one stated rule from the paper's description of the classes matches (B1 H3K27me3 up and H3K36me3 down; B2 NAD up;
  B3 NAD down; A1 and A2 the two A-side classes told apart by H3K9me3 and S2 replication) and no other class matches the same
  name; otherwise `unassigned` with the reason (a mark the data lacks, a side the class does not have, a profile that does not
  separate two classes). A name that rests on another cell line's NAD or lamina says so (`evidence_provenance reference_line`).
  New operator `class_profile`, fragments `class-profile` and `class-profile-family`; it composes with `subcompartment_states`
  (classes and A/B sides). A class lint (`test_cluster_names_from_profile`) fails on a new operator that numbers its classes by rank
  with no profiling measure. A signed track (a declared log or standardised unit, a covered-base mean below zero, or a genome-wide
  median not above zero) gets the class median minus the genome-wide median in the track's own units, labelled a difference, and
  never a ratio (general; Q15's fibroblast lamin log-ratio track read 1.48 for a class the rank-sum put below the genome).
  `class_profile` delivers `estimate_unit`; the card keeps ratio and difference rows apart. No default moved.

### Compartments

- The compartment axis default no longer takes a noise axis (lane AXIS). `compartment_axis` is now `e1_unless_off_axis`: E1 is the
  first eigenvector in cooltools order (cooltools 0.7.0 `sort_metric=None`), unless its absolute Spearman ρ with the orientation
  track is below `axis_floor` (0.1, the library's PC1 floor) and another vector beats it by `axis_margin` (0.1); the switch is
  named ("axis E2 taken: E1 |rho| 0.021 < floor 0.1"). Before, `gc` took the largest absolute ρ among E1–E3 whatever its size, so a
  weak track (pig gene density, |ρ| 0.2–0.37) moved the axis off E1 on chromosomes where E1 was the compartment (Q01: fetal chr2, 7,
  9, 18; E70→6M switching 12.0 % → 15.2 %, 147 of 196 fetal A→B genes). `gc` and `E1` stay as named options. The orientation
  table reports the vectors by eigenvalue rank (`abs_rho_e1..3`), the rank taken (`chosen_index`), `strongest_index`, `axis_reason`
  and `axis_note`; `axis_index`, `r_e1_gc`, `r_e2_gc`, `r_e1_gene_density` and `r_e2_gene_density` are removed (they held the chosen
  axis and the other axis, not E1 and E2). A library lint (`test_weak_choice_lint.py`) reviews every pick of the largest of several
  scores in the operators.
- One E1 recipe for every input format (N4, NL-4 option ii). `compartment_method` and `reference_e1_method` are plain
  defaults, `cooltools`, instead of rules that followed the matrix format (`dataset.matrix_format_choice`, `reference_e1_method`):
  a `.hic` is converted to a cooler first, carrying the file's stored vector (lane G), and cooltools reads it as it reads a
  cooler. Before, a `.hic`-only selection ran CustardPy's PC1 (the first PC only) and a cooler the best of three eigenvectors
  by absolute Spearman correlation with the phasing track, so the same E1 question had two answers by file format (Q13's own
  reading: 0.77 on the `.hic` main branch against 3.40 on the equal-depth cooler draws). `custardpy_juicer` stays as a named
  choice with its own id (`e1_recipe=juicer_pc1`) and the measures' limits under it. The rule `reference_e1_method` and the
  engine input `reference_matrix_formats` that only it read are removed. A library lint
  (`test_one_recipe_per_format_lint.py`) fails when a recipe parameter takes its default from the matrix format.

### Pages

- A measure's describe page and the not-runnable page say how each file a caller gives is matched to the Hi-C maps
  (`inputs_matched`): by its declared condition (and assembly), by its declared sample, or applied to every sample, derived
  from the measure's compiled flow (`input_matching.py`: the step where the file meets the maps, its `match`, the operator's
  `match_condition`) and never written by hand. Pilot Q12: four of five answers dropped the expression part on the premise
  that only one culture was shared with the Hi-C cultures, though the gene tables are matched by condition.
- A measure YAML may carry `applies: {when, not_needed}`, shown on its describe page as given. A core test
  (`test_inputs_matched.py`) requires every measure that reads a caller's file or names a sample sheet column to have the
  derived lines or an `applies`, and every file parameter to derive to a known binding.
- The same `applies` may sit once on a vocabulary input (`vocabulary/inputs/<slot>.yaml`), for a class of file that every
  measure reading it handles alike (the subcompartment reference partition is read by position, not matched by sample).
  The measure page shows it for each measure that reads the input, the lint counts it, and a measure's own `applies`
  overrides it.

### Reproducibility

- Byte-identical products for every run that balances a cooler. `hic_to_cooler` now balances with an ordered parallel
  map (`balance_ordered.py`: `cooler.balance_cooler` with the command's defaults and `Pool.imap`), so the weights are the
  same bits on every run and at any number of cores; `cooler balance -p N` summed the chunk marginals in completion order
  and differed in the last bits (up to 1.6e-15 relative) from run to run. The operator version moves, so old reuse keys
  and object ids of converted coolers move once.
- The object id of a cooler or mcool output hashes a canonical digest of the file's content (every group, dataset and
  attribute) instead of its bytes, leaving out the `creation-date` attribute and the HDF5 object-header times the writers
  stamp. Other outputs still hash their bytes. Identity records keep the byte hash of each file and add a `content` field
  for a digested one; ids of existing cooler outputs differ from before.

### Operators

- `chromosome_pair_blocks` (new, a table step over the pairs table of `chromosome_pair_contacts`, no map reread): per sample, the
  block of chromosomes that contact each other more than the rest (Lieberman-Aiden 2009 Fig. 2B), found by average-linkage
  clustering of the pair O/E; its within / between O/E ratio, and two nulls (B = 1,000): `p_label`, random sets of the same size,
  and `p_selected`, the pair O/E shuffled and the pick repeated. `chromosome_pair_enrichment` delivers `blocks.tsv` and
  `block_members.tsv`; one map gives a block and no interval.
- `cis_trans_plateau` (new, follow-up to Q10 against Lieberman-Aiden 2009): per sample and chromosome, three readings of the
  `cis_trans_probability` curve, kept apart. `plateau.tsv`: where the cis curve **stops falling** (the paper: "decreases ...
  eventually reaching a plateau"): the first band from which the log-log slope, fitted over the bands within a factor 1.25, is
  never again below -0.25, up to the longest measurable band (the last with at least 100 contacts), over a span of at least 1.5x
  in distance (the four numbers are library choices in the operator, none tuned to a distance). A rise after it does not cancel it
  and is shown in `max_slope_after`; a curve still falling has no distance and the reason is in `not_evaluable`. `cis_vs_trans.tsv`:
  **cis reaches trans** (the first band at or below the pooled trans probability, no distance when cis stays above it; never
  called the plateau) and `last_cis_over_trans`, the ratio at the longest band with at least 100 contacts (the territory
  reading). `trans_baselines.tsv` gains `trans_max_partner` and `trans_min_partner`, named by the trans probability, not the O/E.
  The summary row `plateau_distance_bp` now reads the plateau above; `last_cis_over_trans` and `cis_reaches_trans_distance_bp`
  are beside it.
- subcompartment_mapping (new): one row per class of a subcompartment partition: its side, A or B, from the class's mean E1 and the Spearman
  correlation of E1 with its membership (blank when they disagree or there is no E1 track), and, only when a reference partition is registered for
  the assembly (an external set declared with the role `subcompartment_reference`), the name of the greatest Jaccard overlap of bases with the score
  and the runner-up. `class_segments` carries the mapped name; interval_class_enrichment reads it, so its classes are named where a reference is
  registered and are the same C labels otherwise. trans_gaussian_hmm: the fits table gets a `reported` column (the fit that stands for its k).
- The subcompartment model-selection sweep (AIC and BIC at k = 2 to 14, one restart each besides the requested k) is on by default: it adds about
  1.5 times the wall time of the five-state step on one genome-wide map. `subcompartment_model_sweep=[]` leaves it out. The five-state states do not change.
- Planner rule `external_sets.role:<role>`: the registered external sets declared with that role for the dataset's assembly.

- site_stripe_profile: the profiles table gets a reach per sample and direction, `reach_bp` (the first distance after the
  profile's peak where a centred running mean of O/E falls to a declared level) and `reach_flag` (`reached`,
  `censored` for a profile that never falls, with the last supported distance as a lower bound, `not_above_level`,
  `no_finite_profile`; the last two give no distance). The level (`site_reach_level`, default 1.0) and the window
  (`site_reach_window_bins`, default 5) are declared runtime parameters, named in the plan record and on the card. The
  operator version moves, so its reuse keys move once; the profile values and every other table are unchanged.
  site_stripe_difference leaves the two new columns out of its table.
- site_pair_contacts and adjacent_domain_contacts: a `pooling` axis in `readings:`. site_pair_contacts judges the equal-weight
  centre O/E (center_oe_over_shifted_control) beside the pooled coolpup.py enrichment, by the same replicate rule: one more
  pair table and one more `pair_contrast` verdict (`site_pair_contacts_equal_weight`); the pooled reading stays the
  default. adjacent_domain_contacts keeps its equal-block mean as the default and gets the pooled reading (every finite
  pixel of every block once) beside it, from the new operator `pooled_feature_mean` (the per-block values weighted by
  their valid pixels) and the verdict `adjacent_domain_contacts_pooled`. Only new steps and new rows: no old table, step
  or reuse key moves.

- boundary_insulation_change, held-out boundaries (S3-10): a new operator `held_out_boundary_depth` reads the insulation
  depth of every sample at boundaries called in another sample, so that no sample is measured where it took part in
  calling (a boundary is strongest in the map it was selected in). A reference sample's callers are the other samples of
  the reference condition and, with a registry `series:` fact, the samples of other series at the same time (their maps
  are read by their own insulation and call_boundaries steps, as measured nowhere); with neither, the boundaries stay
  self-called and the row carries `self_called_boundaries`. New readings axis `boundary_source` (kind sensitivity,
  `computed: beside`), concept `boundary_sources` (default `[self_called, held_out]`: the self-call primary and the held-out
  companion beside), plan rules `dataset.held_out_callers` and `dataset.held_out_samples`, and two delivered tables
  (`held_out_boundary_depth/summary.tsv`, `by_caller.tsv`). The existing tables are unchanged; the plan record names the
  calling samples.

- boundary_insulation_change, pileup and variance at a fixed boundary set (S3-11): the family also reads the on-diagonal
  Hi-C pileup of every sample at its fixed boundary set (site_pileup, +-500 kb, O/E over each sample's own expected) and
  gives, per sample and per condition, the insulation strength of the mean pileup and the variance across the boundaries
  of the per-site strength, with both against the reference condition (new operators `boundary_fixed_set`, the
  union of the evaluable calls of the calling samples, and `boundary_pileup_table`). One reading for each source named in
  `boundary_sources`: the pooled control map's boundaries (self-called; the control samples are flagged
  `self_called_boundaries`) and the held-out boundaries of S3-10. New switch `boundary_pileup` (default `[enabled]`),
  `boundary_pileup_flank` (default 500 kb, named a library choice with 250 kb and 1 Mb as alternatives) and
  `boundary_pileup_shift_controls` (default 0); delivered table `boundary_pileup_table/summary.tsv` (both sources, told apart by its `boundary_source`
  column). The existing tables are unchanged.

- fixed_loops, match_loops, loop_pair_retention, loop_list_check (all through interval_relations.loop_pairs): the pairing
  of loops is a windowed join on the first anchor start instead of a join on the chromosome pair followed by the
  distance filter, so memory follows the loops that are near, not the square of the loops on a chromosome pair. The
  pairs, their order and distances are unchanged (tested against the old join). With per-sample HiCCUPS lists of 16,000-37,000
  loops, fixed_loops went from 4-21 GB per job (7 jobs at once were killed by the memory watchdog) to 0.4 GB, and
  declares `peak_gb: 1.0`.

- Port 2 (release line t3/cleanup 7cdc9f106 and assets t3/cleanup-d3 bddcb19 carried into the dev line: 28 rows of
  `PORT.tsv`, assets merge A1 and the dev-line rules A2): a run states what a loop caller or an Arrowhead call could not do
  (Juicer pre heap sized from the input, every KR skip, HiCCUPS "data not available", Arrowhead with 0 domains) on the run
  page, in `detail(section='limits')` and in the card Trust list; the multifactor DE enrichment gives both nulls side by
  side with `p_floor`, `q_bh` and one random stream per (class, feature set, null); motif position sets are labelled by
  caller and size; the juicer_eigenvector cost rows (23 chromosomes measured) are in the lab costs.

- loop_domains: the summary table (`summary.tsv`) names the caller of the loops its corners were matched to (`caller`,
  from the loop set's `detector`, its derivation or its source; `unknown` when none says) and the loops given and the loop
  domains found (`n_calls`, `n_domains`), on every row. The operator version moves, so its reuse keys move once. Two
  loop-domain sets of one run from different callers (Q03: 722 domains matched to dots calls, 661 to HiCCUPS calls) are
  different sets of domains; the summary step's `cross_source` row (stage 3) names the two counts and their overlap.

- library_stats: one more row per sample in `library.tsv`, `bins_kept_fraction` (format `matrix`): the bins with a finite
  value in the matrix's balancing weight column over all its bins, at the resolution the step was given, with the kept
  and total bins as numerator and denominator and the column named in `source`. New parameter `weight` (default
  `weight`, the column cooler balance writes). It is a level: no pass mark is set on it. A matrix that cannot be opened
  or has no such column gets NaN with the reason in `source` and in the README. The operator version moves, so its reuse
  key moves once; the rows of the report metrics are unchanged.

### Measures

- decay_curve: the selected derivative peak goes through its reliability (Q05 c). `peaks.tsv` now reports the highest RELIABLE
  local maximum of the P(s) derivative (prominence at least 3 times the slope noise); when none is reliable it reports the
  highest one and writes `selected_reliability = not_reliable`, and the card line says so. Numbers move only for a sample whose
  highest maximum is not reliable while another one is (Q05: the 60-minute headline was a 0.45 Mb bump at ratio 0.2 while the
  reliable 6.28 Mb maximum was not selected). `peak_selection=highest` restores the earlier rule. `peaks.tsv` gains `prominence`,
  `noise`, `prominence_over_noise`, `reliable`, `selected_reliability`, `selected_by`. The same helper no longer writes an
  infinite `prominence_over_noise` for a curve with no scatter (NaN: an infinite value stopped the summary step that reads it).
- decay_curve: the second diagonal as a local peak of P(s) itself (the reading of Gibcus et al. 2018), delivered beside the
  derivative peak: `ps_curve.tsv` (P(s) in geometric bins of ratio 1.12), `ps_maxima.tsv` (every strict interior local maximum of
  log P(s) with its prominence over the local scatter) and `ps_peaks.tsv` (the most prominent reliable one, or the reason there is
  none). `ps_counts=raw` reads raw counts over possible pairs. New class check
  `test_selected_through_reliability.py`: a selected or headline value must go through the reliability computed beside it.

- decay_slope, decay_ratio, decay_range_share (and the lab decay_slope_recovery): the default resolution moves from
  the finest shared cooler layer to the shared cooler layer nearest 1 kb, the resolution of the cooltools
  contacts_vs_distance tutorial. Numbers move only on data with a cooler layer finer than 1 kb (GSE162617: 500 bp
  becomes 1 kb); pass `decay_bin_size` for the old value.

- Decay now defaults to the coarsest shared cooler layer with enough diagonal spacing for the lowest requested range (cooltools 0.7.0 logbin_expected). Results can move wherever this selects a different layer (GSE162617 moves from 1 kb to 20 kb). Pass the previous layer as `decay_bin_size` to reproduce it.

- reference_drf_transition_profiles and the other measures of the lab reference-DRF chain: both PC1 steps (the reference
  track and the sample tracks) now use `compartment_call` method `juicer_eigenvector` with VC_SQRT, the producer and
  normalization of the saved Fig. 7 vectors (Juicer `eigenvector -p VC_SQRT`, the manuscript's makeEigen.sh), instead of
  the default h1d with the SCALE/KR fallback. On the original 25 kb maps the new method equals the saved vectors byte
  for byte (10 of 10 completed vectors); h1d matched none. It reads a `.hic` only and is slow: about 34.5 core-hours per map at 25 kb (all 23
  chromosomes measured; chr2 alone 6.9 h and chr1 5.8 h with 6 chromosomes at once on guitar, and about 6.2 h per whole
  map in the Q04 runs on cornet with 12 per map and 16 maps; a wall time depends on its load), against about 30 core-minutes
  for the h1d recipe, and a `.hic` without VC_SQRT is refused at compile. General compartment calls keep their methods. The explicit fine-bin
  h1d cost line now names omitting `compartment_bin_size` as the way out.

## 0.1.0

The first release. Grouped by what a user of the engine or an author of assets notices.

### Asking and running

- The MCP server's tools are `ask`, `explain`, `run`, `detail`, `find`, `describe`, `catalog`, `compose`,
  `register_assets` and `register_operator`. The usual flow is ask → explain → `run(plan_id=...)` → detail: a plan is
  shown with every parameter's value and source before anything runs, and runs exactly once as explained. A plan whose
  inputs or library changed in between is refused as stale.
- `find` lists the dataset's facts and every question and measure, unranked; `describe` looks names up and `catalog`
  gives the full rows with filters.
- A tool refuses an argument it does not take, naming the closest ones, instead of ignoring it.
- The run reply states the absolute directory the delivered files are in, and the absolute path of the report for the
  user, however many files were delivered.

### Measures

- Every shipped measure declares its parameters: a level (`locked`, `profile_overridable`, `runtime_slot`), a default
  or a rule that derives it from the data, and a source (a paper or a tool version). The engine refuses a call or a
  template that sets a parameter above its level, with a page that says why and what to do instead.
- Each measure is checked against a golden reference: a direct run of the standard tool on fixed inputs.
- Results carry a canonical id: the measure, a variant if one changed the recipe, the swept values and which
  positions were used (for example registered or called boundaries). Results with different ids are not presented as
  comparable.
- Lab or pipeline conventions are variants (`variants/<name>.yaml`), selected with `preset=`; they cannot change a
  locked parameter. The CustardPy defaults ship as the variant `custardpy_defaults`.
- A length that must be whole bins (an insulation window, a pileup flank) is refused, never rounded, when it does not
  fit the bin size; the refusal gives the nearest valid values.
- A measure with an output that needs the control condition can run without the control; that output is left out and
  named.
- New measures in the core set include trans contacts and chromosome-pair enrichment, matrix correlation, insulation
  profiles and track correlation, contacts between interval classes, site-pair contacts between two site sets,
  rescaled domain pileups, the directionality index, domain retention by reciprocal overlap, Pearson correlation maps,
  E1 against 1D signal and expression by compartment.

### Input formats

- Juicer `.hic` is read natively where a standard tool exists: Juicer/CustardPy PC1 for compartments, CustardPy
  InsulationScore for insulation, HiCCUPS for loops, Arrowhead for domains, `juicer_tools dump` for contact maps.
- For other analyses a `.hic` sample is converted to a cooler once per bin size and balanced with ICE; the receipt
  lists each conversion. `conversion_store` shares finished conversions between workspaces.
- Which compartment recipe runs follows the samples' format; a selection mixing cooler-only and `.hic`-only samples is
  refused with the fix named.

### Operators

- An operator is a contract (its YAML), one registered image and an entry: a Python function or a script run directly
  in the operator's image with a `job.json` / `result.json` contract.
- An operator may register several `methods` (for example `insulation`: `cooltools` or `custardpy_image`), each with
  its own implementation, formats, outputs and reference; a measure locks the method it reads.
- `execution: {cores: N}` caps the cores per job of a serial operator, and the rest go to other ready steps.

### Running

- Python steps run in the registered worker image by default (`runner: image`); `runner: host` runs them in the
  current environment. Without the image, `explain` refuses and names the path.
- The workspace keeps its metadata in one SQLite database; one engine process owns a workspace at a time. A workspace
  the engine did not create is refused rather than upgraded.

### Setup and docs

- `environment.lock.txt` gives the exact tested package set; `data/registry/FIELDS.md` shows how to register a dataset,
  with a minimal example.
- New reference pages: MCP tools and the Python interface, measure parameters, Juicer `.hic` input.
