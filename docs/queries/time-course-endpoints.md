---
title: Time course endpoints
status: current
source: "assets/queries/time-course-endpoints/query.yaml; assets/measures/{loop_count_per_sample,loop_strength,compartment_strength,boundary_count_change,decay_slope,reference_loops,reference_boundaries,reference_pc1,sample_grouping,condition_separation,library_batches}.yaml; assets/operators/{trajectory_steps,pair_contrast}.{py,yaml}; assets/fragments/{loop-positions,loop-family,compartment-family,boundary-family,decay-family,same-depth,qc-family}; src/hicagent/depth_rule.py; freeze/demo-final-20261117:docs/CHAINS.md (time-point chain)"
---

# Time course endpoints

`time-course-endpoints` follows one treatment along an ordered series of conditions (time points of a
degradation or knockdown, or a dose series) and reads each structural quantity against a control. It
answers three questions per quantity:

1. **Onset.** Which is the first time point whose effect exceeds the variation between control replicates?
2. **Fraction of the endpoint.** What fraction of the final time point's effect has each earlier time point reached?
3. **Saturation.** Is the last step still larger than the control replicate variation, or has the effect levelled off?

The query reproduces the kind of analysis published for the NIPBL knockdown time course (Nakato et al. 2023,
*Nature Communications*): a control, several knockdown time points, and the question of how quickly loops,
compartments and distance decay change and when they stop changing. It carries no expected result: every
verdict comes from the data and the rules below.

Use it when the conditions are ordered. For conditions without an order (several treatments, each against
the control) use [treatment factor comparison](treatment-factor-comparison.md). For a washout and recovery use
[structure change and recovery](structure-change-recovery.md).

## Inputs and grouping

| Input | What it is |
| --- | --- |
| Hi-C maps | cooler/mcool matrices of the control and of every condition in the series. Juicer `.hic` files are not read as matrices by this query; they are used only when `compartment_method` is `custardpy_juicer` (below). |
| Control | `reference_condition`, with at least two samples. Their pairwise differences are the ruler every time point is read against. |
| Series | `condition_order`: the control first, then the time points in order. Given by the caller, never guessed from names. Only the conditions on it and the control are used. |
| Optional | an external loop set (`anchor_sets`) as the fixed positions; per-sample registered loop calls; paired control samples (`paired_controls`, `pair_by`). |

A time point may have one sample or several. A time point with a single sample is read as weak evidence:
its own replicate variation is not seen, and the tables say so in an `evidence` column. Without a control of
at least two samples there is no variation to read against, and onset and fractions are not judged
(`no_ruler`). Time points are not replicates of each other; nothing is pooled or excluded automatically.
Conditions come from the dataset registry or from the caller's `groups`; `exclude_samples` removes samples.

## Steps

The plan expands the shared fragments into one flat step list. In order:

1. **Fixed loop positions** (`loop-positions`). The loop set is the external set if one is given;
   otherwise the loops called on the pooled control map (`cooltools dots`), or, with `registered_positions`,
   the union of the control replicates' registered loop calls. Each loop appears once, intrachromosomal loops
   only, anchor midpoints within `min_distance` to `max_distance`. The union of the samples' own calls is
   delivered beside it.
2. **Loop family** (`loop-family`). At every fixed loop each sample takes its centre O/E (mean observed/expected of
   the central `center_window` × `center_window` pixels). Two readings over the loop's local background stand
   beside it: the loop over its HiCCUPS donut, and the Juicer APA peak-to-lower-left (P2LL). Control positions
   shifted at both ends (`shift_controls`) give a point-enrichment baseline. With `sample_loop_calls` each sample's
   own loops are counted too.
3. **Compartment family** (`reference-track`, `compartment-family`). The reference E1 is the GC-oriented E1 of the pooled
   control map. Every sample's cis saddle is grouped by that one track; strength is
   (AA + BB) / (AB + BA) from the `corner_bins` outermost of `saddle_groups` quantile groups. A second reading groups
   each sample by its own E1.
4. **Boundary family** (`reference-boundary-calls`, `boundary-family`), once per window in `windows`. Each sample's
   evaluable boundaries are counted on its own insulation track.
5. **Distance decay** (`decay-family`). P(s) of each sample is fitted by least squares of log10 P against log10 s
   over the log bins of each range in `slope_ranges`.
6. **Same depth** (`same-depth`, per family, only when the depth rule asks for it). Samples are downsampled per
   chromosome in cis to the shallowest one, rebalanced, and the family is computed again, once per seed.
7. **Verdicts** (`pair_contrast`). For each quantity every pair of samples gets a distance
   (`|log2 ratio|` for counts and strengths, `|difference|` for the P(s) slope). The effect of a condition is
   judged against the control's own replicate pairs (the `ruler: control_replicates` setting, `within: reference`).
8. **Course** (`trajectory_steps`), for every quantity with one number per sample: steps between adjacent
   conditions and the endpoint tables (below). It runs only when `condition_order` is given.
9. **Checks of labels and batches** (`qc-family`): HiCRep SCC grouping and condition separation (`label_check`)
   and library composition groups (`batch_check`), both on by default.

## Quantities

| Quantity | Sample value | Distance of a pair | Measure |
| --- | --- | --- | --- |
| Loop count | loops the sample calls on its own, after deduplication (when `sample_loop_calls` is on) | `|log2(n_b / n_a)|` | `loop_count_per_sample` |
| Loop strength | mean centre O/E over the fixed loops valid in every sample | `|log2 ratio|` | `loop_strength` |
| Compartment strength | saddle strength on the pooled control E1 | `|log2 ratio|` | `compartment_strength` |
| Boundary number | evaluable boundaries called on the sample's own track | `|log2 ratio|` | `boundary_count_change` |
| P(s) slope | slope per distance range | `|slope difference|` | `decay_slope` |

Descriptive measures sit beside them and carry no verdict: the fixed loop set (`reference_loops`), the control
boundaries (`reference_boundaries`) and the reference E1 track (`reference_pc1`).

## Parameters

Defaults and their basis are in `assets/sets/lab/queries/time-course-endpoints/query.yaml`. The ones that decide the
result:

| Parameter | Default | Basis in the YAML |
| --- | --- | --- |
| `reference_condition`, `conditions`, `condition_order` | `conditions`: all other conditions; `condition_order`: empty (no course) | the series is given by the caller, not guessed from names |
| `loop_bin_size` | finest resolution shared by the selected data | the dataset's value is not read |
| `match_tolerance_bins` | 1 | two positions count as one when their starts are at most this many bins apart |
| `lambda_bin_fdr` | 0.1 | FDR threshold within each lambda bin when loops are called with cooltools dots |
| `flank`, `center_window` | 100 000 bp, 3 bins | half-window of the loop pileup; side of the centre readout |
| `min_distance`, `max_distance` | 100 000 bp, 2 000 000 bp | loops outside this anchor distance range are not measured |
| `shift_controls` | 10 | shifted control positions per loop; 0 turns them off |
| `compartment_bin_size` | dataset value, else the shared resolution closest to 100 kb | 100 kb is the example resolution of the cooltools tutorials, not a requirement |
| `view` | the assembly's preferred view | `arms` or `chrom` |
| `saddle_groups`, `corner_bins` | 50, 10 | no domain standard exists; strength changes with them, so compare only within one setting |
| `compartment_method` | `cooltools` | `custardpy_juicer` runs CustardPy's PC1 on each sample's `.hic` (whole chromosomes, so `view` must be `chrom`); samples without a `.hic`, equal-depth draws, halves and the pooled control are reported unavailable under it |
| `compartment_axis` | `E1` | `gc` takes the eigenvector most correlated with GC in each region |
| `boundary_bin_size` | dataset value, else the shared resolution closest to 25 kb | |
| `windows` | 200 kb and 500 kb | one analysis per window |
| `threshold` | `Li` | rule for calling boundaries (Li, Otsu or a number) |
| `support_fraction` | 0.66 | smallest share of valid pixels for an evaluable bin |
| `decay_bin_size` | dataset value, else the shared cooler resolution nearest 1 kb (cooltools P(s) tutorial) | |
| `slope_ranges` | 100 kb–1 Mb and 1–10 Mb | one verdict per range; no common default exists in the field |
| `split_half_samples` | none | off in this query; give samples to split to get a noise ruler for a single-sample condition (weak evidence: half depth, counting noise only) |
| `label_check`, `batch_check` | on | the engine turns them off with fewer than two conditions or fewer than three samples |
| `chroms` | the assembly's autosomes | results speak only for the chromosomes analysed |
| `measures` | all | name measures to compute only those and what they need |
| `registered_sample_loops` | on when every selected sample has registered loop calls | `[]` calls loops on every sample with cooltools dots instead |

The same-depth seeds are not a parameter of the call. The plan sets them by the depth rule (below); a call may
only give `[]` to leave same depth out.

## Outputs and verdict rules

### Verdict against the control

`pair_contrast` decides, per condition: **beyond replicate variation** when every across-condition pair
(control sample against condition sample) is farther apart than every pair of control replicates;
**within replicate variation** otherwise; **not evaluable** when pairs are missing; **uncertain** when seeds disagree.
The row carries the margin (closest across pair minus the largest control pair) and a strength:
`clear`, `marginal` (the margin is smaller than the noise a further replicate pair of an already-seen size could
add) or `not_clear`. A condition with one sample is judged against the control pairs alone and its strength is
at most `weak`. With only two control replicates the verdict is a description, not a test.

### Steps and shape (`trajectory_steps/steps.tsv`, `summary.tsv`)

Each step between adjacent conditions is decided by the same rule with the earlier condition as baseline: beyond
variation is *up* or *down* by the sign of the change in replicate means; within variation is *flat*. The
control's replicate-pair differences are listed beside every step (`ruler_min`, `ruler_max`), so a step
between two single-sample time points is still read against the control. The course is `increasing` or
`decreasing` (all non-flat steps share a sign), `flat`, `not_monotonic`, or `not_evaluable`; the shape adds
`monotonic`, `plateau`, `non_monotonic`, `no_change`.

### Endpoints (`trajectory_steps/endpoints.tsv`, `endpoint_summary.tsv`)

For each time point after the control, on two scales (linear, in the quantity's own unit; log2, only when every
mean is positive):

- **effect** = time point mean − control mean (log2: log2 of the ratio of means).
- **effect_vs_ruler** = `beyond_ruler_pairs` when the mean pair distance between the control and the time point
  is larger than every control replicate pair, else `within_ruler_pairs`.
- **onset** = the first time point, in order, that is beyond the ruler (`onset_threshold` is the largest control
  pair); `none` when no time point is; `no_ruler` without a control replicate pair.
- **fraction of the endpoint** = effect of the time point ÷ effect of the last time point (linear: (t − control) /
  (endpoint − control); log2: the quotient of the log2 ratios), with its minimum and maximum over every
  combination of one control sample, one sample of the time point and one of the endpoint.
  `fraction_status` is `unreliable` when the endpoint's own effect is within the control ruler: the number is
  given and is not to be read. It is `no_ruler` without a control replicate pair.
- **last step** = the difference between the last two time points against the largest control pair.
  `beyond_ruler_pairs` means the quantity is still moving; `within_ruler_pairs` means it has levelled off as
  far as the control replicates can tell.
- **onset_agreement, fraction_agreement, last_step_agreement**: `same` when the two scales conclude alike,
  `depends_on_scale` when they do not (both rows are given and the answer is not chosen for the reader),
  `one_scale_only` when log2 does not exist.

`sample_values.tsv` lists every sample's own value with the definition of the quantity and its unit.

### Depth

Counts of loops and boundaries and the saddle strength follow sequencing depth; the P(s) slope of the balanced
curve and the strength of fixed loops mostly do not (`depth_rule` in the query). The plan computes a family at
equal depth, with seeds 0, 1 and 2, only when a measure declared depth-sensitive compares samples whose depth
ratio is larger than the depth ratio between the control's own replicates; otherwise differences in depth are
already inside the ruler and the main number reads full depth (`src/hicagent/depth_rule.py`). Each delivered
number says which branch it reads. When seeds disagree the verdict is `uncertain`. Seeds are not biological
replicates.

### Delivered tables

Per quantity: the per-sample values, `sample_pair_difference/pairs.tsv`, `pair_contrast/contrast.tsv`,
and the `trajectory_steps/` tables above (selected by the quantity's `result_key`). Beside them: the fixed loop
positions, the boundaries called in each sample, the reference E1, the SCC grouping evidence, the condition
separation table and the library batch tables. Optional switches add `between.tsv` (two non-control conditions
compared with each other by the same rule, `between_conditions`), the loop-level effect similarity
(`effect_similarity`: for every two conditions, the Pearson and Spearman correlation of their per-loop effect
vectors against the control, and the ratio of their effect sizes) and plots (`plots`).

## Checks that guard it

Checks run before results are used (assets in `assets/sets/core/checks`):

- `depth_draw_thinned`: at least one sample of the equal-depth branch is actually downsampled; otherwise the
  equal-depth result equals the original map and cannot serve as a check.
- `depth_draw_common_target`: every sample of the branch is drawn to the same target depth, the shallowest of
  the group.
- `rebalance_like`: pooled and downsampled maps are rebalanced with the parameters recorded on the original
  weight column.
- `pc1_orientation`: E1 correlates positively with GC in every region and not less strongly than E2. If E2
  is the GC axis, the run stops after the compartment call; give `compartment_axis: gc` to use the best-correlated
  eigenvector per region, or accept the check and the regions are named at the top of the answer.
- `expected_matches` and `loop_expected_matches`: the expected table used by the saddle and by loop calling
  was computed from the matrix, weight column, view and diagonal mask in use.
- `bins_consistent`, `reference_consistent`: inputs share a resolution and an assembly.

The label check (does each sample group with its own condition) and the batch check (do library compositions
cut across conditions) are measures of their own, `sample_grouping`, `condition_separation` and
`library_batches`; they report and propose, and exclude or pool nothing.

## Limits

- Only cis contacts are used; conclusions speak for cis. Trans compartment strength is a separate measure
  and is not part of this query. Equal-depth results drop trans.
- With two control replicates a verdict is a description. A `beyond` whose margin is smaller than the range of
  the control pairs is marginal.
- Single-sample time points are weak evidence; split halves give a counting-noise ruler only.
- The course is decided step by step between adjacent conditions, not as a trend test over the whole axis.
  Per-position measures (retention, gained boundaries, compartment switching) have no single number per
  sample and get no trend.
- Fixed loop positions called on the control are stronger in the control by construction, which inflates the
  drop of each time point and the denominator of its fraction. The union of the samples' calls is read beside
  them; when the two disagree the result is reported as depending on the source of positions.
- The pooled control map is not a biological replicate.
- Boundary thresholds are set on each sample's own track; when boundaries weaken globally the threshold drops
  with them and the change in boundary number is underestimated.
- Saddle strength and slope ranges depend on `saddle_groups`, `corner_bins` and `slope_ranges`.
- A condition that does not separate from another on the maps is either alike or mislabelled; SCC cannot tell
  which. A different library composition between conditions can be the treatment as well as a batch.
