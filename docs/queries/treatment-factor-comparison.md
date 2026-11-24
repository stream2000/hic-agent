---
title: Treatment factor comparison
status: current
source: "assets/queries/treatment-factor-comparison/query.yaml; assets/measures/{loop_strength,compartment_strength,boundary_count_change,decay_slope,domain_strength,reference_loops,reference_boundaries,reference_pc1,sample_grouping,condition_separation,library_batches}.yaml; assets/operators/{factor_comparison,trajectory_steps,pair_contrast}.{py,yaml}; src/hicagent/depth_rule.py; freeze/demo-final-20261117:docs/CHAINS.md (multi-factor overview chain)"
---

# Treatment factor comparison

`treatment-factor-comparison` takes several treatments (knockdowns or depletions of different factors, or drugs),
each compared with one control, and asks:

1. **Which treatments have alike effects?** Effects are compared over all quantities that have one number per
   sample.
2. **How do they rank?** From the strongest effect to the weakest, with the neighbours that cannot be told
   apart marked.
3. **How large is one treatment's effect as a fraction of another's?** Per quantity, on the linear and the
   log2 scale.

Everything is judged against the variation between the control replicates, so quantities with different units
(a count of boundaries, a ratio of contacts, a slope) share one footing.

The design is that of the multi-factor overview in the published study of cohesin-related factors (Nakato et
al. 2023, *Nature Communications*): a batch of knockdowns against shared controls and the question of which
factors change the 3D structure alike. The query carries no expected grouping; the clustering, the ranking
and the ratios come from the data.

For one treatment over ordered time points use [time course endpoints](time-course-endpoints.md); for a
washout use [structure change and recovery](structure-change-recovery.md).

## Inputs and grouping

| Input | What it is |
| --- | --- |
| Hi-C maps | cooler/mcool matrices of the control and of two or more treated conditions. Juicer `.hic` files are read only for `compartment_method: custardpy_juicer`. |
| Control | `reference_condition`. Its replicates give the ruler (three are best; two is the minimum). |
| Treatments | `conditions`: the dataset's other conditions by default. `condition_order` defaults to the control followed by the compared conditions (`dataset.factor_order`); here it is not an order of time, only the list of treatments each read against the control. |
| Ratio denominator | `ratio_denominator`: the condition whose effect the ratios are relative to. Named by the caller, never guessed. Without it there are no ratios. |

**Sample judged inadequate** (for example an incomplete knockdown): leave it out with `exclude_samples` or keep it
as a condition of its own through `groups`. It is never merged into a factor's mean. **A condition with a single
sample** is weak evidence, and its effect is read against the control replicates alone, not its own. Without a
control of at least two samples there is no ruler: effects are given, ratios and ties are not judged. One treated
condition alone has nothing to compare with; use [structure change and recovery](structure-change-recovery.md)
or a single-family query.

## Steps

1. **Fixed positions and quantities**, as in [time course endpoints](time-course-endpoints.md#steps):
   - loop strength at fixed loop positions (centre O/E; donut and P2LL beside it);
   - compartment strength (saddle strength grouped by the pooled control E1);
   - boundary number (evaluable boundaries each sample calls on its own track, per window);
   - P(s) slope per distance range;
   - **intra-domain contact** (`domain-family`): control boundaries are called on the pooled control map; within each
     view region the intervals between adjacent control boundaries are the fixed domains (the two ends excluded);
     each sample takes the mean finite O/E of the upper-triangle pixels inside each domain, and the domains are
     averaged with equal weight.
2. **Same depth** per family when the depth rule asks for it (below).
3. **Verdict per quantity** (`pair_contrast`): each treatment against the control, ruler = control replicate pairs.
4. **Endpoints per quantity** (`trajectory_steps` over the control followed by the treatments): the effect of every
   condition against the control mean on two scales, with the control's replicate pairs as ruler.
5. **Comparison across quantities** (`factor_comparison`), reading the endpoint tables of the five quantities.
6. **Label and batch checks** (`qc-family`).

The comparison step runs when `condition_order` is non-empty (the default is non-empty here).

## How the comparison is made (`factor_comparison`)

- **Effect in rulers.** For each quantity and condition: `effect_over_ruler` = the mean pair distance between the
  control and the condition ÷ the largest distance between two control replicates, signed by the effect. The scale
  is log2 where the quantity is positive in every sample, else linear (`scale: auto`). A value above 1 in
  magnitude is beyond the control's own fluctuation.
- **Similarity.** For every two conditions, the cosine and the Pearson r of their `effect_over_ruler` vectors
  over the quantities every condition has (the others are named in `left_out`), and the height at which the two
  first join in an average-linkage dendrogram on 1 − cosine. A cosine of such vectors is dominated by the
  quantities with the largest effects, so it is never given alone: each pair also counts the quantities where
  the two change in the same direction, in opposite directions, only one of them changes, or neither (a direction
  is read only for an effect beyond the control ruler), names them, and gives the cosine of the *change
  pattern* (each quantity counts once: +1 or −1 beyond the ruler, 0 within it) with its own clustering. A condition
  with no effect beyond the ruler has no pattern; in that clustering its pairs are as far apart as they can be.
  `similarity_by_quantity.tsv` lists every pair quantity by quantity with each quantity's share of the dot product.
- **Ranking.** Conditions from the largest effect down, per quantity (size = |effect_over_ruler|) and for the
  composite (the mean of |effect_over_ruler| over the quantities all conditions have). `gap_to_next` is in rulers;
  `tied_with_next` is true when the gap is under one ruler: the two neighbours cannot be told apart.
- **Ratios** (with `ratio_denominator`). Each condition's effect ÷ the denominator condition's effect, per quantity on
  the linear and on the log2 scale (a ratio of effects, never of raw values) and for the composite. `status` is
  `unreliable` when the denominator's own effect is within the control ruler (the number is given and is not to
  be read), and `weak` for a single-sample side.

## Parameters

Defaults and basis are in `assets/sets/lab/queries/treatment-factor-comparison/query.yaml`; the quantity parameters
(`loop_bin_size`, `compartment_bin_size`, `saddle_groups`, `corner_bins`, `windows`, `threshold`, `support_fraction`,
`slope_ranges`, `chroms`, …) are those of [time course endpoints](time-course-endpoints.md#parameters). The ones
specific to this query:

| Parameter | Default | Basis in the YAML |
| --- | --- | --- |
| `conditions` | all conditions except the control | the treatments compared |
| `condition_order` | control, then the compared conditions | `dataset.factor_order`; not a time order |
| `ratio_denominator` | none | named by the caller; empty = no ratios |
| `domain_bin_size` | dataset value, else the shared resolution closest to 25 kb | domains are set by boundaries, as in the boundary family |
| `windows` | 200 kb and 500 kb | boundary insulation windows; the domain family reads them too |
| `split_half_samples` | none | off here: every condition is read against the control's replicate pairs |
| `between_conditions` | none | name two treatments to judge them against each other by the same rule (`pair_contrast/between.tsv`) |
| `paired_controls`, `pair_by` | registry's paired control, else the shared batch | a condition whose every sample has a paired control is also judged on those pairs; the all-pairs verdict is kept beside it |
| `measures` | all | name measures to compute only those |

Set `depth_seeds` or a family's seeds parameter to `[]` to keep full depth, or `[0, 1, 2]`
to request the draws.

## Outputs and verdict rules

**Per quantity**: `pair_contrast/contrast.tsv` (beyond or within replicate variation against the control,
with margin and strength, as in [time course endpoints](time-course-endpoints.md#verdict-against-the-control)) and
`trajectory_steps/endpoints.tsv`, `endpoint_summary.tsv` (effect and effect against the ruler on both scales).

**Across quantities** (`factor_comparison/`):

| Table | Content |
| --- | --- |
| `effects.tsv` | one row per quantity and condition: effect in the quantity's unit, `ruler_max`, `effect_over_ruler`, the scale used |
| `similarity.tsv` | cosine, Pearson r, join height, `n_same`, `n_opposite`, `n_one_moves`, `n_neither`, the quantities of each |
| `similarity_by_quantity.tsv` | per pair and quantity: both effects in rulers, agreement, product, share of the cosine |
| `dendrogram.tsv` | merges of the clustering, weighting `ruler` or `pattern`, one set per depth branch |
| `ranking.tsv` | per quantity and composite: order, `gap_to_next`, `tied_with_next` |
| `ratios.tsv` | with a denominator: ratio per quantity, scale and composite, with `status` |

**Depth.** Boundary number and compartment strength follow the [shared depth rule](index.md#how-the-queries-share-their-rules).
Unequal depths with no replicate baseline for the comparison trigger equal-depth draws by default. When the
draws run, the dendrogram has a `main` set (every quantity) and a `depth` set (the depth-sensitive
quantities read at equal depth). The groupings can differ. Seeds that disagree make a verdict `uncertain`.

## Checks that guard it

- `depth_draw_thinned`, `depth_draw_common_target`: the equal-depth branch downsamples and uses one target depth.
- `rebalance_like`: rebalancing follows the parameters recorded on the original weight column.
- `pc1_orientation` reports Spearman ρ with the orientation track, the chosen axis and the weakest region.
  The computed regions remain available.
- `expected_matches`, `loop_expected_matches`: expected tables match the matrix in use.
- `bins_consistent`, `reference_consistent`: shared resolution and assembly.
- `label_check` (`sample_grouping`, `condition_separation`) and `batch_check` (`library_batches`): does each sample
  group with its own condition's replicates, do the conditions separate on the maps, and do library compositions
  cut across conditions. They report; nothing is excluded or pooled. This matters here, because an incomplete
  knockdown or a mislabelled sample moves a whole factor in the similarity and the ranking.

## Limits

- The effects are read over the quantities all conditions have; a quantity missing for a condition is left out
  of its vector, and the pair says so.
- The cosine and the ranking describe the data at hand. With the handful of treatments of one request the rank of
  near-equal effects is arbitrary, which is why neighbours under one ruler are marked as ties.
- The fixed domains are set on the pooled control map, so the control benefits from the choice of positions and
  cross-condition differences of intra-domain contact are inflated; the same holds for fixed loop positions
  called on the control.
- The ruler is the largest distance between two control replicates. With two control replicates it is a single
  pair, and effects in rulers are descriptions, not tests.
- A single-sample treatment is weak evidence; an effect within the ruler gives an unreliable ratio.
- Treatments are not replicates of each other; the label check does not prove replicate independence.
- Only cis contacts are used. The boundary threshold is set on each sample's own track, so a global weakening
  lowers the threshold and the change in boundary number is underestimated.
- Saddle strength and slope ranges depend on `saddle_groups`, `corner_bins` and `slope_ranges`; compare only within
  one setting.
