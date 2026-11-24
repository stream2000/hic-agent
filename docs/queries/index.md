---
title: Library catalogue
status: current
source: "assets/queries/*/query.yaml; assets/measures/*.yaml; assets/operators/*.yaml (matrix_formats); src/hicagent/compiler.py (matrix format check); freeze/demo-final-20261117:docs/QUERIES.md"
---

# Library catalogue

The library answers the scientific questions listed below. Each one is a *query* in `assets/queries/<name>/query.yaml`: it
names the question, the *measures* that answer it (`assets/measures/*.yaml`), and the shared step fragments that
compute them (`assets/sets/core/fragments/`). A measure fixes what a quantity is: its definition, unit, sign, the baseline
it is judged against and its limits. The engine expands a query into one explicit step graph; see the
[query format](../reference/query-format.md) and the [glossary](glossary.md) for the terms used on these pages.

<!-- generated:library-counts -->
Counted from the core and lab sets in `assets/sets/` by `scripts/docs/gen_docs.py`.

| Item | Count |
|---|---:|
| Queries (question templates) | 6 |
| Measures | 80 |
| Qualifiers | 1 |
| Verdict rules | 1 |
| Fragments | 108 |
| Operators | 130 |
| Operators with a recorded reference (`reference:`) | 130 |
| Operators that run a published tool in a container (`container:`) | 8 |
| Operators that run a script in their own image (`interpreter:`) | 6 |
| Library checks | 9 |
| Glossary terms | 106 |
<!-- /generated -->

Other questions are not in this release. The queries listed here are the whole library.

| Query | Question | Method page |
| --- | --- | --- |
| `time-course-endpoints` | Onset, fraction of the endpoint's effect, and saturation along an ordered series | [Time course endpoints](time-course-endpoints.md) |
| `structure-change-recovery` | Boundary loss, residual boundaries, loops, compartments, P(s), and how much comes back | [Structure change and recovery](structure-change-recovery.md) |
| `treatment-factor-comparison` | Which treatments act alike, how they rank, and one effect as a fraction of another | [Treatment factor comparison](treatment-factor-comparison.md) |
| `boundary-multifactor-enrichment` | Which fixed boundaries change under several factors, and what the classes overlap | [Boundary multifactor enrichment](custardpy-boundary-multifactor.md) |
| `compartment-stratified-domains` | Contact and ChIP signal changes in the same fixed TADs, by reference compartment class | [Compartment-stratified domains](custardpy-compartment-domains.md) |
| `reference-drf-segments` | Where directional contacts change relative to a reference map, and which samples look alike there | [Reference DRF segments](custardpy-reference-drf.md) |

## Input formats

Hi-C contact maps are registered per sample as a cooler (`.cool`/`.mcool`), as Juicer dense intra-chromosomal
matrices, or as a Juicer `.hic`. Each operator declares the formats it reads (`matrix_formats` in
`assets/operators/*.yaml`; the default is cooler only). At compile time the engine stops a plan that binds a map in
a format an operator does not read, names the samples and the operators that do read it, and computes
nothing. A call can leave out the measures that need such a step (`measures=[…]`) or register a cooler of those
samples.

| Query | Contact maps accepted |
| --- | --- |
| `time-course-endpoints` | cooler/mcool. A `.hic` is read only for per-sample compartment E1 with `compartment_method: custardpy_juicer`. |
| `structure-change-recovery` | as above |
| `treatment-factor-comparison` | as above |
| `boundary-multifactor-enrichment` | cooler/mcool, Juicer dense matrices and `.hic` for the insulation scores. Pooling several reference replicates, and calling reference boundaries on the pooled map, need coolers; with Juicer maps give the reference TADs (`tad_sets`). |
| `compartment-stratified-domains` | cooler/mcool. A `.hic` is accepted for the domain-rescaled pileup readout only (converted with `hictk`). |
| `reference-drf-segments` | cooler/mcool and Juicer dense matrices; `.hic` for the CustardPy script segments and the PC1. |

## Time course endpoints

**Question.** Along an ordered series of conditions against a control (time points of a degradation or
knockdown, or a dose series): when does each quantity start to move, what fraction of the final effect has each
time point reached, and is the last step still larger than the control replicate variation?

**Measures.** `loop_count_per_sample` (when per-sample loop calls are on), `loop_strength`, `compartment_strength`,
`boundary_count_change`, `decay_slope`; descriptive `reference_loops`, `reference_boundaries`, `reference_pc1`;
label and batch checks `sample_grouping`, `condition_separation`, `library_batches`.

**Needs.** A control with at least two samples and the ordered series (`condition_order`). **Not for** unordered
conditions, recovery after washout, or a single structure family.

## Structure change and recovery

**Question.** After a treatment and its washout: what fraction of control boundaries is lost, how many residual
boundaries have no factor peak and what keeps them, how much of the loops, compartments and P(s) remain, and
how much of each comes back?

**Measures.** `boundary_retention`, `boundary_insulation_change`, `boundary_count_change`, `reference_boundaries`,
`boundary_peak_fraction` (with peaks), `boundary_transition_relation`, `insulation_recovery`, `loop_strength`,
`reference_loops`, `loop_recovery`, `compartment_switching`, `compartment_strength`, `reference_pc1`,
`compartment_strength_recovery`, `decay_slope`, `decay_slope_recovery`; the three label and batch checks.

**Needs.** A control with at least two samples, a treated condition and a recovery condition
(`treated_condition`, `recovery_condition`); optional peak sets of the factor. **Not for** one structure family
only, or a series without a recovery condition.

## Treatment factor comparison

**Question.** Several treatments against one control: which have alike effects over the quantities that have one
number per sample, how do they rank from strongest to weakest and which neighbours cannot be told apart, and how
large is one treatment's effect as a fraction of another's?

**Measures.** `loop_strength`, `compartment_strength`, `boundary_count_change`, `decay_slope`, `domain_strength`;
descriptive `reference_loops`, `reference_boundaries`, `reference_pc1`; the three label and batch checks. The
comparison across quantities is the `factor_comparison` operator.

**Needs.** A control with at least two samples and two or more treated conditions; `ratio_denominator` for ratios.
**Not for** an ordered series of one treatment.

## Boundary multifactor enrichment

**Question.** Which fixed boundaries change under several perturbations, and do the resulting classes overlap
peaks, loops and differentially expressed genes beyond random backgrounds?

**Measures.** `custard_boundary_multifactor_classes`, `custard_boundary_class_annotation_enrichment`.

**Needs.** A reference condition and factor groups (`factor_groups`); optionally reference TADs, peak and loop sets,
gene annotations and already-computed differential-expression tables. RNA alignment and DE fitting are outside
the query.

## Compartment-stratified domains

**Question.** How do contacts inside the same fixed TADs, and processed ChIP signal over them, change relative to
reference samples in strong and weak A and B compartment classes?

**Measures.** `compartment_domain_reference`, `compartment_domain_contact_change`,
`compartment_domain_signal_change`, `compartment_domain_pileup_change`, `compartment_domain_association`.

**Needs.** One fixed TAD set, processed continuous signal tracks with sample, condition, unit and normalization
declared, and a reference map or registered reference PC1 track. Raw ChIP processing and new TAD calling are
outside the query.

## Reference DRF segments

**Question.** Where do directional contacts change relative to a chosen reference map, how do those regions
relate to reference compartment transitions, and which samples show similar changes there?

**Measures.** `reference_relative_drf`, `reference_drf_script_segments`,
`reference_drf_transition_profiles`, `reference_drf_selected_cosine`.

**Needs.** One reference matrix and the groups that define the two sides (from the dataset's grouping or the
caller). The single-sample downstream/upstream ratio is a different measure and is not part of this release.

## How the queries share their rules

- **Replicate rule.** Where a change is judged, the verdict compares across-condition pairs of samples with
  replicate pairs of the control (and, in some measures, of the compared condition). It is *beyond* only when
  every across pair is farther apart than every replicate pair; seeds that disagree give *uncertain*.
- **Depth.** If an asked depth-sensitive measure compares samples with a measured depth ratio above 1 and
  has no replicate baseline for that comparison, the plan runs three draws (seeds 0, 1 and 2) and reads its main
  number at equal depth. By default each chromosome uses the shallowest selected sample's cis contact depth.
  With a replicate baseline, a depth gap beyond that baseline prompts a recommendation. Give
  `depth_seeds: []` or the family's seeds parameter as `[]` to keep the full-depth reading. Give
  `[0, 1, 2]` to request all available same-depth readings in the family. Automatic draws compute the
  same-depth readings that supply an asked measure's main number and their prerequisites. The plan and
  receipt list skipped same-depth readings and the switch to request them.
- **Reference sets.** Loop positions, boundaries and compartment tracks that serve as the reference are chosen
  once, from the control, so every sample is measured at the same positions; because the positions come from the control, they favour it by construction, and each method page lists this as a limit.
- **Inputs not in the dataset.** Peak, loop, TAD, gene and signal sets enter as declared external sets; the
  engine does not guess their assembly or sample identity.

Fixed scientific choices are written into the query and measure files with their basis; choices with several
defensible values are parameters with a default and a basis. See each method page for the parameters.
