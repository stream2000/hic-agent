---
title: Boundary multifactor enrichment
status: current
source: "assets/queries/boundary-multifactor-enrichment/query.yaml; assets/measures/custard_boundary_multifactor_classes.yaml; assets/measures/custard_boundary_class_annotation_enrichment.yaml; assets/sets/core/operators/overview.yaml and custard_insulation.py; tests/core/library/test_boundary_insulation.py; tests/core/library/test_boundary_multifactor.py; EXPERT-REVIEW-QUEUE (method questions)"
---

# CustardPy multifactor boundary classification and enrichment

The boundary-multifactor-enrichment query completes a caller-pooled reference → fixed boundaries → sample insulation → reference deltas → configurable class rules → peak/loop/gene/processed-DE annotation → random enrichment request. It names custard_boundary_multifactor_classes and custard_boundary_class_annotation_enrichment; the existing renderer generates its wiring through boundary-multifactor-family. Definitions, direction, support, reference, comparison and limitations live in those measure declarations.

## Source and version

The public CustardPy source is fixed at commit 32ec0351dcce0dd92c1c38da42970bea58958040: https://github.com/rnakato/CustardPy/tree/32ec0351dcce0dd92c1c38da42970bea58958040 . Published method: Nakato et al., Nature Communications 14, 5647 (2023), https://doi.org/10.1038/s41467-023-41316-4 . Only original source files and published material were used.


## Exact measurements and differences

- PyPI/custardpy/InsulationScore.py, calceach: for bin i and w=window/bin_size, the crossing rectangle is [i-w:i-1, i+1:i+w], not a cooltools diamond. The crossing-mean vector has zero edges; its chromosome-wide nanmean includes those zeros. The score is natural log1p(crossing mean / chromosome mean). Positive treatment-reference delta means weaker insulation. Uniform contact rescaling cancels. The `insulation` operator runs the CustardPy image program with `method: custardpy_image`. Window defaults to 500 kb from the published single-scale Methods; resolution is configurable.
- Original calceach converts unsupported/nonfinite outputs to zero. The engine retains this as source_value, but marks value unavailable (NaN plus reason) at edges, invalid support, filtered centers or a zero normalizer. All interval bins must be supported. Missing intervals retain a NaN row. This is a disclosed support adaptation.
- The authors' classify_boundaries.sh takes the first and last 25 kb bin of each reference Arrowhead TAD, deduplicates and merges bookended intervals. The tad_endpoints operator implements that geometry with configurable bin size, without skipping a first data row or guessing chromosome prefixes. TAD reference_members must match the caller-pooled reference: the template's reference input holds one map per condition (a registered merged map in place of the replicates it was merged from, the measure's `reference_maps: merged`, as the pool takes them), and a TAD set called on other maps than the plan reads is refused when the plan is made, naming both lists (`exclude_samples` or `reference_condition` choose the maps). Otherwise existing insulation and call_boundaries choose positions on the pooled reference. This fallback is a cooltools position caller; all classification readouts are CustardPy. It is not Arrowhead-equivalent.
- get_interTADboundary.py scans two-bin windows and prints those not wholly contained in any TAD. It is not the endpoint definition. That scan is not silently substituted here.
- The authors' classify_boundaries.py, get_averagedIS_for_boundaries: mean scores whose bin starts are in [start,end), then filter mean across samples >0.3. The chain exports filter results instead of discarding rows. Every biological sample has a long-table row; deltas subtract the equal-weight reference sample mean. The pool selects positions, never supplies an extra biological replicate.

## Configurable classification

factor_groups maps arbitrary factor names to condition lists. class_rules is an ordered list of {label, when}. The predicate tree supports all, any, not, and {factor, op: gt/ge/lt/le, quantity: delta/value, threshold, negative}. Predicates count sample votes or equally weighted condition-mean votes. The denominator is all declared votes; missing support does not shrink it. majority_proportion and majority_inclusive control the passing proportion. Evidence gives conditions, operation, threshold, total/valid/passing votes and fraction. The first matched rule assigns the caller's label. The class summary has one row per label in a fixed order, zero counts included: every rule label in rule order, then the reference-score, unmatched and filtered labels, with assigned_by (rule, reference_score, no_rule_matched, filter). The unmatched label (unmatched_label) means only that no rule matched at these thresholds and majority; it is not a test that those boundaries are independent of the factors.

Declared members/source_samples/pooled lineage is retained. A pooled or derived map cannot count as a biological measurement member alongside its constituents: the measurement rejects it with an exclude_samples instruction. Such maps remain valid for building reference positions. This prevents both reference-mean and majority-vote pseudoreplication; it does not infer biological independence when no lineage is declared.

Published Methods use 500 kb, T_ins=0.13 and six ordered categories. The authors' classify_boundaries.py adds a seventh conjunction. Either can be expressed with arbitrary factor and class names: joint loader/architectural loss; either loader/cohesin loss; architectural loss; architectural gain; either loader/cohesin gain; robust complement. The local seventh category adds architectural loss AND both loader/cohesin gains before architectural loss. No paper sample names or expected biological classes occur in computation.

Source inconsistencies are explicit:

- Published robust text repeats one factor and omits another. A configurable complete-factor complement avoids encoding that typo.
- In the authors' script the reference IS>=0.8 is checked after exhaustive finite delta categories, making Non-boundary effectively unreachable. Public custardpy_clustering_boundary checks it after Gain/Loss. nonboundary_priority=after_rules keeps rule-first semantics; before_rules makes an initial exclusion. Threshold 0.8 and its label are configurable.
- Public annotate_boundary uses int(n*0.5) passing votes: n=1 accepts zero votes; odd n admits less than half. This chain defaults to strictly more than 0.5, with inclusive equality configurable. The buggy rounding is not silently adopted as majority.
- Source getTADboundary compares nonnegative calceach scores to <=-0.1. It is not a usable caller for this scale and is not used.

## Paper mode and Juicer maps

classification_mode=paper (the default of this query) is the standard product of Nakato 2023 Fig. 5d / Methods: boundaries are the first and last bin of the Arrowhead TADs of the reference map (tad_sets, tad_endpoints), the score is the CustardPy log1p insulation score of 500 kb on each label's map (VC_SQRT, 25 kb), and each factor is **one comparison**: that factor's registered map (merged or single) against the reference, delta > delta_threshold (0.13). There is no vote over samples. factor_groups must be exactly loader, cohesin and architectural, each naming one condition; class_rules stays empty; the seven ordered classes are those of the authors' classify_boundaries.py annotate_boundary (All-dependent, Cohesin-dependent, Cohesinsep-CTCFlost, CTCF-dependent, CTCF-separated, Cohesin-separated, Robust; the script's last two branches, Non-boundary and unknown, are unreachable, since Robust is the complement). The filter of get_averagedIS_for_boundaries is mean_score_min: the boundary is kept when the mean score over all maps measured (every condition in `conditions` plus the reference, not only the three factors) is above it (default 0.3, a step of the script that the paper text does not mention; set 0 to keep all). Maps of the other conditions are scored and enter the mean and the delta columns; they do not enter the classes.

classification_mode=replicate_vote is the alternative mode: your class_rules, with a majority over the biological samples (or condition means) of each factor, and merged or pooled maps refused as measurement members.

A merged map the paper compares (Control, Rad21KD, ... from several replicates) is registered as one sample with map_kind: merged and merged_from (the replicates), without members/pooled: it is the unit measured, so the pseudoreplication refusal does not apply to it, and no uncertainty from replicates is reported (one map per factor).

The map can be a cooler, Juicer dense intra-chromosomal matrices (files.juicer_dense) or a .hic (files.hic). The score is always the CustardPy image's own InsulationScore.py on VC_SQRT matrices (`insulation` with `method: custardpy_image`, `normalization: VC_SQRT`, both locked by the measures, Nakato 2023 Methods): a dense matrix as registered; a .hic first dumped and made dense in the image with makeMatrix_intra.sh's two commands; a cooler as VC_SQRT computed from its raw counts with juicer_tools' formula (equal to the .hic's own VC_SQRT dump up to a scale the score does not see). InsulationScore.py takes windows of 100 kb to 1 Mb in steps of 100 kb. The reference boundaries called on the pooled control use the core cooltools insulation (`call_boundaries`).

Deliverables of this template for the classes: boundary_multifactor_classify/scores.tsv (per boundary × per map score, `<map>_delta`, mean_score, accepted, classification, window_bp, score_unit), positions.tsv (class per boundary), summary.tsv (counts per class, zero counts included), evidence.tsv (each predicate), and the parameters in the receipt and in each table's facts. Filtered boundaries stay in the tables with the filtered label; the authors' script drops them.

## Annotation and enrichment

Observed annotation, random background and comparison are separate operators sharing one interval-geometry implementation. A classification-threshold change reuses maps, tracks, interval means and deltas. Changing fold_epsilon reuses annotation and the null distribution.

BED0 half-open overlaps count distinct peak intervals, loops with either anchor, and stable gene IDs across multiple loci. A loop counts once even if both anchors hit multiple boundaries. Per-feature tables give the nearest interval gap to each class; absent same-chromosome boundaries give unavailable distance. gene_flanks_bp supports distance sweeps and S5b-style proximity curves. Original permute_boundary_DEG.sh uses 50 kb; peak/loop scripts use direct overlap.

The peak/loop/gene background is an equal-size uniform subset without replacement of all accepted reference boundaries, or a declared boundary universe containing them. de_background_mode=gene_subset keeps the class boundaries fixed and draws equal-size subsets of the declared gene pool (`tested_gene_sets`), which is the sampling direction of the original permute_boundary_DEG.sh (`shuf -n<size of the DE set>` from `ALLDEGs.proteincoding.bed`, 1000 times, overlap within 50 kb of the boundaries); that script's pool is the union of the protein-coding DEGs of the compared conditions, so pass that union as the tested genes to reproduce its null (the pool is the caller's declaration, not the tested genes of one comparison by definition). boundary_subset keeps the DE genes fixed and draws equal-size subsets of the accepted reference boundaries: the S5b-style boundary-proximity background, a different null. The two answer different questions and rows from different modes are not one quantity: each enrichment row names its mode, pool kind and pool size (`universe`, `n_background_pool`), and the measure's card limit states which was used. DE rows always draw both nulls: the main columns report the chosen mode, and `fold_gene_subset`, `p_two_sided_gene_subset`, `fold_boundary_subset`, `p_two_sided_boundary_subset` (with `q_bh_*`) give both side by side (a null that was not drawn, gene_subset without tested genes, is empty). `p_floor` is the smallest two-sided p the draws can give (2 / (draws + 1)); `q_bh` is the Benjamini-Hochberg adjusted `p_two_sided` over each (classification, feature_kind) family. Each (class, feature set at one flank, null) has its own random stream (`default_rng([random_seed, class_index, feature_rank, draw_kind])`, the feature's rank in the sorted kind, set, condition, flank order, so the order the sets are listed in changes nothing), so changing `de_background_mode` leaves every peak, loop and gene row identical. Set sizes, universe and each draw's fraction are explicit. Compartments are never inferred from names; compartment-restricted universes can be provided.

BoundaryPeakPermute.ipynb cells 3, 7, 13 and 23 use log2(observed/random_mean + 0.0001) and (1+min(#random>=observed,#random<=observed))/1000. These are separately retained as source_log2_fold and source_min_tail_p. Corrected tails (1+count)/(1+n_draws), and their capped doubled minimum, are also reported. The source minimum tail is not called a conventional two-sided p-value. Empty feature sets and undefined means remain unavailable.

Fig5e and S7a show DE, loop and peak enrichment; S5b shows proximity curves and random ribbons. S7a's broad-mark covered-base fraction differs from this chain's distinct peak-feature fraction and is not relabeled as identical. Continuous-signal and covered-base capabilities belong to the parent signal package. S7b A/B transition attribution is also distinct and is not inferred here.

## Processed DE inputs

boundary_annotation_adapter joins already-computed gene IDs, effects and adjusted p-values to declared gene coordinates. Column mapping, namespace, version stripping, direction and filtering are explicit. Multiple annotation loci are allowed; duplicate processed DE rows for one normalized ID are errors. Unmatched IDs error or are explicitly recorded/dropped by choice. The adapter keeps the annotation intervals; geometry is set once, in the annotation and background steps (below). RNA alignment and DE fitting are out of scope.

When gene_sets lists multiple annotation sets, its first set supplies the stable-ID DE coordinates. Every set still enters its separate annotation/enrichment branch. The adapter records the selected coordinate annotation and other annotation inputs; it does not combine incompatible coordinate catalogs into the DE join.

Existing gene imports put gene-ID/strand columns in annotations.parquet; the owned adapter reads them beside coordinate rows. A coordinate-free DE table enters as a `metric_table` (the `processed_table` import), without invented coordinates. Gene inputs declare BED0 (or 0-based half-open), namespace and assembly. de_gene_geometry is one switch for DE genes and the tested-gene universe they are drawn against: interval uses the annotation coordinates; tss converts every DE set (registered or adapted) and the tested universe by the same strand-aware one-base BED0 TSS rule (+: start, −: end−1; a one-base TSS maps to itself), so the gene-subset null is drawn on the same geometry as the DE set. Full gene annotation sets (gene_sets) stay intervals. The gene-subset null requires every DE gene ID and locus to occur in the tested universe; a mismatch errors with the DE set, the count and examples, and the two fixes (DE and tested genes from the same annotation; or de_background_mode=boundary_subset) rather than comparing TSS overlap to a gene-body null.

## Chromosomes

`chroms` defaults to the autosomes the registered matrices cover (`standard_defaults.chroms` in the query):
the published classification skips chrX, chrY and chrM (CustardPy `classify_boundaries.py:153`; `get_interTADboundary.py:24`).
"All but" defaults take the assembly's primary chromosomes, so unplaced and alternative contigs are never in them. A call or the
dataset's `defaults.chroms` widens it, and the results then speak for those chromosomes.

## Verification

The method is checked by core tests (`tests/core/library/test_boundary_insulation.py`,
`tests/core/library/test_boundary_multifactor.py`) on small constructed matrices, each against an independent
computation:

- the insulation score is the crossing-rectangle mean over the chromosome mean, and missing bins stay missing;
  several windows in one pass equal each window's own run; a Juicer dense map scored in the image equals the library
  score, with the edges marked;
- registered boundary calls are evaluable exactly where calls made here are, and the control level of crossed
  insulation is never a sample measured at its own calls;
- boundary matching keeps every pair, counts a distinct denominator and never joins across arms;
- deltas keep missing values missing, majorities are strict, and every rule label is counted; the class sign is
  weakened for a higher score, and an unevaluable position leaves every pair;
- paper mode gives the authors' class of every boundary and refuses what is not one map per factor;
- enrichment p values come from the random draws, and empty sets give none; annotation counts equal hand counts,
  independent of the random settings;
- gene loci are read as transcription start sites by strand, with the fixes named; a processed DE table joins genes
  by versioned ID and strand; peak sets that declare no sample condition are annotations, not missing controls.

The tests make no claim about agreement with a particular published result or about speed. They check the definitions this page states.

## Method choices under review

These choices follow the published method or the tool's own code. They have no independent expert confirmation yet.

- **Fixed threshold or replicate-derived cutoff.** The classification uses the threshold published for the method on the natural-log1p scale (`delta_threshold` 0.13) and the mean-score filter (`mean_score_min` 0.3). Neither is tied to the variation between control replicates, and neither value has a literature source beyond the tool's own code. Elsewhere in the library a per-position change is classified against a cutoff derived from the control replicate pairs (`noise_quantile`). It is open whether a fixed threshold is acceptable when a single control map leaves no replicate variation to measure, and whether this query should also offer a replicate-derived cutoff.
- **Resolution and window.** 25 kb bins and one 500 kb window follow the published single-scale Methods and the tool's defaults. Whether 10 kb or 25 kb bins, and which window, suit an insulation-based boundary classification is open; `bin_size` and `window` are parameters for that reason.
- **Uniform random background.** The enrichment backgrounds draw equal-size subsets uniformly from the accepted boundaries or from the tested genes. Genes and boundaries cluster along chromosomes, so a uniform background tends to overstate enrichment for features that cluster, and the comparison is conditional on the declared universe. Whether a background that preserves local density (for example a shuffle in large blocks) should replace or complement it is open.

## Boundary threshold method notes

`insulation` uses cooltools to compute the log2 insulation score and Boundary strength. The standard usage leaves the threshold unset. The numeric threshold `t` in `call_boundaries` applies to `boundary_strength_<window>` and calls boundaries with `strength >= t`, retaining values equal to the threshold. The threshold does not truncate the log2 insulation score or measure noise in ΔIS or insulation loss.

Both operators default to a 500 kb window. `call_boundaries` defaults to the Li threshold. `insulation` uses `ignore_diags=2` and retains missing values. Li uses the `skimage.threshold_li` minimum cross-entropy method to determine the threshold from the Boundary strength distribution for the current window, then applies `>=`. Otsu applies `threshold_otsu` to finite strengths and then applies `>=`. If there are no finite values, all calls are false.

`call_boundaries` calls boundaries again from the upstream track's strength column, outputs chrom, start, end, strength, and evaluable, and records the `called_on` sample identity. When `support_fraction` is set, it marks positions evaluable by the common evaluability rule. Otherwise all positions are True. Changing threshold reruns only boundary calling and reuses insulation results. `insulation` retains an optional threshold for compatibility with old calls and emits `is_boundary_<window>` only when the threshold is set. Standard templates do not use this compatibility entry point.
