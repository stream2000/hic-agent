---
title: Structure change and recovery
status: current
source: "assets/queries/structure-change-recovery/query.yaml; assets/measures/{boundary_retention,boundary_insulation_change,boundary_count_change,reference_boundaries,boundary_peak_fraction,boundary_transition_relation,insulation_recovery,loop_strength,reference_loops,loop_recovery,compartment_switching,compartment_strength,reference_pc1,compartment_strength_recovery,decay_slope,decay_slope_recovery,sample_grouping,condition_separation,library_batches}.yaml; assets/operators/{pair_contrast,recovery_status,recovery_range,replicate_retention,position_sets}.{py,yaml}; src/hicagent/depth_rule.py; freeze/demo-final-20261117:docs/CHAINS.md (CTCF depletion chain)"
---

# Structure change and recovery

`structure-change-recovery` takes a control, a treated condition and a recovery condition (for example
depletion of a factor and its washout) and asks, in one run:

- what fraction of the control boundaries lose their insulation after treatment;
- of the boundaries that remain, how many carry no peak of the factor in the treated condition, and whether
  they sit at an A/B compartment transition;
- how much loop signal remains at the fixed loop positions;
- whether compartment position and strength change;
- whether the distance decay P(s) changes;
- after the recovery, how much of each change has come back.

Every change is read against the variation between the control replicates. The design is the one of the
published CTCF depletion and recovery study (Nora et al. 2017, *Cell*: auxin-induced degradation, residual
boundaries, preserved compartments, washout). Nothing about that study's result enters the computation; the
query works for any control / treated / recovery design and any factor.

For a series of time points without a recovery use [time course endpoints](time-course-endpoints.md). For
several treatments against one control use [treatment factor comparison](treatment-factor-comparison.md).

## Inputs and grouping

| Input | What it is |
| --- | --- |
| Hi-C maps | cooler/mcool matrices of the control, the treated and the recovery condition. Juicer `.hic` files are read only for `compartment_method: custardpy_juicer`. |
| Control | `reference_condition` with at least two samples: they are the ruler. |
| Design | `treated_condition` and `recovery_condition`, given by the caller and never guessed from names. The recovery steps need both. |
| Peaks (optional) | peak sets of the factor in each condition, registered as external annotations (`boundary_peak_sets`). They switch on the residual-boundary reading. |
| Loop positions (optional) | an external loop set (`anchor_sets`). |

A condition with a single sample is judged against the control pairs alone and is weak evidence. When no side
has two samples there is no threshold; the cross-sample number is then read against its chance level only.
`split_half_samples` (off by default) gives a single-sample condition a counting-noise ruler.

## Steps

1. **Boundaries** (`reference-boundary-calls`, `boundary-family`, once per window). The control boundaries are the
   evaluable boundaries each control replicate calls on its own insulation track (cooltools insulation, the
   `threshold` rule, filtered by `support_fraction` and a good centre bin). When every selected sample has
   registered boundary calls at this bin size and window and no same-depth branch runs, those are read instead
   (`registered_sample_boundaries`). The boundaries of the pooled control map are kept as the pooled-control-boundaries reading.
   - **Retention**: of the evaluable boundaries control replicate A calls, the fraction that a boundary called by
     sample B matches (B's start within `match_tolerance_bins` of A's, ends included). One number per control
     replicate → treated sample pair, beside the control-replicate pairs and a random baseline.
   - **Insulation change**: at the boundaries replicate A calls (A itself not measured), the treated sample's median
     insulation depth (−log2 insulation score) minus that of the other control replicates.
   - **Boundary number**: evaluable boundaries each sample calls.
2. **Residual boundaries** (when peaks are given): control boundaries are split into retained and lost by whether
   each treated replicate still calls them; the share overlapping a peak (extended by `boundary_peak_flank_bins`) is
   read for each group against random positions and against shuffled labels. For the peaks of every condition,
   the retained boundaries *without* a peak are counted (also as a share of the retained and of all initial
   boundaries). `position_sets` names sets of control boundaries by rule; the default
   `retained_no_peak = retained_any:@treated & !flag:@treated` is the control boundaries the treated condition keeps
   that carry no peak of the treated condition.
3. **A/B transitions** (`boundary-transition-relation`): each sample's boundaries are matched to the control
   boundaries as retained, lost or gained, and the share of retained and gained boundaries at an A/B
   transition of the same sample's PC1 (within `transition_tolerance_bp`) is given against a random
   baseline. The share of the named subset (`subset_name`) at transitions is read against the other control
   boundaries and against all.
4. **Loops** (`loop-positions`, `loop-family`): strength at fixed loop positions, with the HiCCUPS-donut and
   APA-P2LL readings beside it, as in [time course endpoints](time-course-endpoints.md#steps).
5. **Compartments** (`reference-track`, `compartment-family`): the A/B switching fraction between every two samples
   (bins with a finite non-zero E1 on both sides whose labels differ), and the saddle strength grouped by the
   pooled control E1 (the Schwarzer 2017 own-E1 grouping reading).
6. **Distance decay** (`decay-family`): P(s) slope per distance range.
7. **Same depth** per family when the depth rule asks for it (below).
8. **Verdicts and recovery** (`pair_contrast`, `recovery_status`, `recovery_range`). Each quantity is judged against
   the control; with `recovery` on (the default here) the recovery condition is judged again with the treated
   condition as baseline and the two verdicts are combined.
9. **Label and batch checks** (`qc-family`), as in the other two queries.

## Parameters

Defaults and their basis are in `assets/sets/lab/queries/structure-change-recovery/query.yaml`.

| Parameter | Default | Basis in the YAML |
| --- | --- | --- |
| `reference_condition`, `treated_condition`, `recovery_condition` | none (given) | not guessed from names |
| `recovery` | on | switch; `[]` leaves the recovery reading out |
| `windows` | 200 kb | ten bins at 20 kb, the window the standard insulation-score boundary calls use for a small map; give more for window sensitivity |
| `boundary_bin_size` | dataset value, else the shared resolution closest to 25 kb | |
| `match_tolerance_bins` | 1 | the main reading; chance retention rises with tolerance, so each is read against its own baseline |
| `tolerance_sweep_bins` | none | give `[2, 5]` for the sweep: boundary sets are compared at 0–5 bins in the literature, and 5 bins separates "shifted" from "changed" |
| `threshold`, `support_fraction` | `Li`, 0.66 | boundary calling rule; smallest share of valid pixels |
| `noise_quantile` | 0.95 | quantile of the control replicate differences used as the noise cutoff when a single position is classified |
| `boundary_peak_replicates` | `reproducible` | how a condition's peak replicates combine (`reproducible`, `union`, `each`); reproducible = overlap by half the length of either |
| `boundary_peak_flank_bins` | 1 | bins added to each side of a boundary before looking for a peak |
| `position_sets`, `subset_name` | `retained_no_peak`, `retained_no_peak` | `[]` leaves the set out |
| `transition_tolerance_bp` | 100000 | a boundary whose start is within this many bp of a transition is at it: a distance in bp, not in compartment bins, so it does not follow `compartment_bin_size` (the source pads each compartment edge by 100 kb on 25 kb compartments) |
| `compartment_bin_size` | dataset value, else the shared resolution closest to 100 kb | |
| `saddle_groups`, `corner_bins` | 50, 10 | no domain standard; compare only within one setting |
| `compartment_method`, `compartment_axis`, `view` | `cooltools`, `e1_unless_off_axis`, assembly view | see [time course endpoints](time-course-endpoints.md#parameters) |
| `loop_bin_size`, `min_distance`, `max_distance`, `center_window`, `flank`, `shift_controls` | as in the time course query | |
| `slope_ranges` | 100 kb–1 Mb and 1–10 Mb | one verdict per range |
| `split_half_samples` | none | |
| `chroms` | the assembly's autosomes | |
| `measures` | all | `boundary_peak_fraction` is computed only with peaks |

Set `depth_seeds` or a family's seeds parameter to `[]` to keep full depth, or `[0, 1, 2]`
to request the draws.

## Outputs and verdict rules

**Verdict against the control.** `pair_contrast` with the control's replicate pairs as the only ruler
(`ruler: control_replicates`): *beyond replicate variation* when every across pair is farther apart than every
control pair, otherwise *within*; *not evaluable* or *uncertain* (seeds disagree) otherwise. The strength is `clear`,
`marginal` or `not_clear`, and at most `weak` for a single-sample side. For boundary retention the distance is
directional (fraction of the control replicate's boundaries retained in the other sample, higher = more alike).
With two control replicates there is one control pair and the verdict is descriptive.

**Recovery class** (`recovery_status`), for the recovery condition, per quantity (and per distance range for the
P(s) slope):

| Against the control | Against the treated condition | Class |
| --- | --- | --- |
| within variation | beyond | `back_to_reference` (back to control level) |
| beyond | beyond | `partial` |
| beyond | within variation | `none` |
| within variation | within variation | `not_separable` (the quantity cannot tell control from treated) |

A not-evaluable or uncertain verdict on either side gives `not_evaluable` or `uncertain`. Insulation
recovery, loop recovery, compartment strength recovery and P(s) slope recovery use this rule.

**Recovered fraction** (`recovery_range`): (recovery − treated) / (control − treated), not clipped, from the
condition means and as a range over replicate combinations. `fraction_status` is `unreliable` when the loss
(control − treated) is no larger than the difference between two control replicates: the number is given and is
not to be read; read the class. `no_ruler` means no control replicate pair.

**Residual-boundary and transition tables** are descriptive: they are compared with random positions and
shuffled labels, not with replicate variation, and are computed at full depth only. The shares are conditional
(share of the retained boundaries at a transition, not share of the boundaries at a transition that are
retained); the tables give both directions.

**Delivered tables** include `replicate_retention/pairs.tsv`, `chance_baseline/boundary_retention.tsv`,
`crossed_insulation_pairs/pairs.tsv`, `group_rates/rates.tsv` and `retained_vs_lost.tsv`,
`match_boundaries/{matches,summary,near,subset_near}.tsv`, `compartment_compare/pairs.tsv`,
`recovery_status/status.tsv`, `recovery_range/summary.tsv`, `pair_contrast/contrast.tsv` (one row per
condition and analysis), and the saddle, loop and P(s) tables of the other two queries.

**Depth.** Boundary retention, boundary number, compartment strength and compartment switching are
declared depth-sensitive. The [shared depth rule](index.md#how-the-queries-share-their-rules) uses the control's
replicate pairs for comparisons with the control, and the treated condition's replicate pairs for comparisons
with recovery. A measured depth gap with no replicate baseline for the comparison starts the same-depth draws.

## Checks that guard it

- `depth_draw_thinned`, `depth_draw_common_target`: the equal-depth branch really downsamples, and every sample
  is drawn to the same target.
- `rebalance_like`: pooled and downsampled maps are rebalanced with the parameters recorded on the original weight column.
- `pc1_orientation` reports Spearman ρ with the orientation track, the chosen axis and the weakest region.
  The computed regions remain available.
- `expected_matches`, `loop_expected_matches`: the expected tables match the matrix, weights, view and diagonal mask.
- `reference_consistent`, `bins_consistent`: inputs share an assembly and a resolution. A peak file gives
  only lower bounds of chromosome lengths, so this check cannot tell two builds that differ by about 1% in
  length; peak coordinates on another build are caught by the assembly probe (`assembly_probe`), which names the
  likely build and lifts the file with a registered chain.
- Label and batch measures (`sample_grouping`, `condition_separation`, `library_batches`) report and propose;
  nothing is excluded or pooled.

## Limits

- Retention depends on the match tolerance and the window; the main reading is 1 bin and one window.
- With a single control replicate the control level is that replicate on its own calls, which favours the control
  and overstates a loss of insulation.
- The control boundaries of the residual-boundary reading are those of the pooled control map; they are
  stronger in the control by construction.
- A peak overlap says nothing about peak strength; no peak is not no binding, and overlap is not cause.
- The pooled control map is not a biological replicate.
- Boundary thresholds are set on each sample's own track; a global weakening lowers the threshold.
- A recovered fraction comes from replicate combinations, not from a test.
- Only cis contacts are used. With two replicates per condition a single downsampling can flip a verdict that
  sits at the edge of replicate variation; seeds that disagree are reported as uncertain.
- The pairwise label difference of compartment switching is not stratified by |E1|; bins with |E1| near zero
  flip with sampling.
- When `chroms` names only some chromosomes the results speak only for them.
