---
title: Compartment-stratified domains
status: current
source: "assets/queries/compartment-stratified-domains/query.yaml; assets/queries/compartment-stratified-domains/README.md; assets/measures/{compartment_domain_reference,compartment_domain_contact_change,compartment_domain_signal_change,compartment_domain_pileup_change,compartment_domain_association}.yaml; assets/operators/compartment_domain_*.py; assets/operators/feature_association.py; tests/core/library/test_compartment_domains.py; tests/core/library/test_feature_association.py; tests/core/library/test_pileup.py; EXPERT-REVIEW-QUEUE (method questions)"
---

# Reference compartments and the same fixed domains

The complete query compartment-stratified-domains is generated from four measures (`compartment_domain_reference`, `compartment_domain_contact_change`, `compartment_domain_signal_change`, `compartment_domain_pileup_change`) plus `compartment_domain_association` (the generic feature-association fragment read on the per-domain changes; the core `feature_association` measure is the same computation on any two tables), through the `compartment-domain-family` fragment. It starts from a caller pooled reference matrix, or pools reference replicates with the existing pooled-reference fragment. Supply a registered pooled object through provide.reference_matrices to keep reference-map identity independent of measurement samples. A pooled map is for choosing classes and does not become an extra replicate. Caller fixed TAD intervals and processed continuous ChIP tracks are required; the signal branch runs by default.

## Source evidence

Public repository: https://github.com/rnakato/CustardPy . Inspected commit **32ec0351dcce0dd92c1c38da42970bea58958040**. The classifier's 2023 version is **e7744f107f0b65edeaede8d3716a9369aefdcd18**; the later classifier revision is **2d93bab90eb19c275148de3f1cdba33fe0b9d105**.

Paper: Nakato et al. (2023), Nature Communications, https://doi.org/10.1038/s41467-023-41316-4 . Fig6b defines four classes using the reference PC1 distribution; Fig6c labels average interactions as observed/expected. Methods, “Hi-C analysis,” specifies HiC1Dmetrics PC1, pooled control reference TAD/loop/compartment calls and per-chromosome mapped-read normalization of comparative matrices. This chain contains no published biological conclusions.

The authors' analysis scripts inspected:

| Source | Inspected method |
| --- | --- |
| Analysis/05_Eigen/annotateTAD.py | annotation loop, strict thre=0.7, ordered cumulative classes |
| Analysis/05_Eigen/classifyTAD.sh | func: bedtools coverage union proportion separately for each class |
| Analysis/05_Eigen/oldscripts/TADannotation.ipynb | code cell 2, same classification loop; cells 0–3 read, annotate, export |
| Analysis/06_TAD_annotation/compare_TAD_histone.sh | fixed reference TADs; processed p-value bedGraphs; bedtools map -c 4 -o mean |
| Analysis/02_TAD_Average_plot/coolpup.histone.sh | coolpup.py --rescale --local on histone-selected fixed reference TADs |
| Public Docker/scripts_juicer/classifyCompartment.py | add_compartment and per-chromosome main |

## Exact numerical choices

Default class_method=quartile calculates q25, q50 and q75 on **all finite regional PC1**, using pandas linear interpolation. It is not sign-separated. Strict E1>q75 gives StrongA, then E1>q50 WeakA, then E1>q25 WeakB; other finite bins are StrongB. Ties, including zero, enter the lower class according to these thresholds. Consequently historical A/B class names need not match PC1 sign for asymmetric distributions. A bin without a finite PC1 is StrongB by default (`missing_class=StrongB`), as the later `classifyCompartment.py` revision does (its unconditional `np.select` default). The 2023 version leaves such bins unclassified; `missing_class=unclassified` gives that variant. For the quartile method the operator calls the image's `classifyCompartment.py` on each region's PC1 and checks it against the in-process rule; the signed method is in-process only. Zero-PC1 and non-finite bins of the signed method stay unclassified.

With `reference_pc1_sets` (registered `signal_track` sets, e.g. the Juicer/HiC1Dmetrics PC1 bedGraph of a merged control) the reference PC1 is the supplied track instead of a computed E1: operator `compartment_external_track` keeps its values and sign, records r(PC1, GC) per chromosome, and the `pc1_orientation` check still applies (sign only; E2 is unknown).

Optional class_method=signed computes positive-PC1 quantile q and negative-PC1 quantile 1−q (sign_quantile=0.5 by default). Positive values strictly above their cutoff are StrongA, other positives WeakA; negatives strictly below their cutoff are StrongB, other negatives WeakB. Zero is unclassified. This is a registered alternative, not asserted as the paper method. Changing view from chrom to arms changes quantile scope to each arm and is another adaptation.

Reference PC1 reuses compartment_call/eigs_cis, positively phased against the registered GC track in every region. Unsupported orientation stops classification. The compartment axis is E1 by default; where E2 correlates more strongly with GC than E1 the pc1_orientation check (placed after compartment_call) stops the run before any class is made, and the hint gives three ways on: compartment_axis="gc" (each region takes the eigenvector most correlated with GC, recorded as axis_index), view="arms" with an arm table, or keeping E1 with accept=["pc1_orientation"], which puts the accepted regions and their correlations on top of the answer. The reference orientation table (compartment_orientation/orientation.tsv) is delivered with the reference classes. On a pooled map E1 can be uncorrelated with GC while E2 is strongly correlated; E1 is then not the A/B axis. The library's E1 does not reproduce HiC1Dmetrics vectors numerically. One shared matrix resolution is selected nearest 100 kb by default; callers can select finer matrices. ChIP intervals need not have the matrix bin size.

For each fixed TAD, clip reference bin overlaps to its half-open coordinates, union within each class, and divide by **the entire TAD length**. Exact duplicates contribute once; conflicting cross-class overlaps fail. With domain_coverage_fraction=0.7, use the original ordered strict rules: StrongA > threshold; else total A > threshold gives WeakA; else StrongB > threshold; else total B > threshold gives WeakB; else weak A+B > threshold gives Perturbated; otherwise ambiguous. Exactly 70% does not qualify: the rule is decided in integer bases (covered bp × denominator > numerator × domain bp, threshold read as the decimal written), because the float fractions of annotateTAD.py call 5/60 + 37/60 (= 70%) above 0.7. This is the paper's strict inequality, not a different rule. It differs from the original floats only at exact equality: a domain whose WeakB and StrongB shares are 5/60 and 37/60 together make exactly 70%, which the original float arithmetic classifies as WeakB and this rule leaves to the next rule (Perturbated). Missing-PC1, all unclassified (including finite zero in signed mode) and outside-reference bases are separate columns. Partial terminal bins use their real ends. Contact domains contained in exactly one view region are measured; outside/crossing domains remain in output with status and missing contact, while their signal can still be measured.

Contact is existing measure_domains **mean finite upper-triangle pixel O/E inside each fixed domain**, using each sample's cis expected balanced.avg and weight column. ignore_diags=0 preserves domain-strength defaults for expected estimation. Existing expected additionally masks balanced.avg using the balancing column’s recorded ignored diagonals; measure_domains follows that returned denominator and recorded weight mask. Effective finite-pixel exclusion is therefore the larger of the requested expected-estimation mask and the source weight mask, which the parameter table gives as the expected step's ignore_diags (with the mask's source). This choice is inherited from the current operators and is not silently replaced. This differs from per-chromosome RPM and rescaled local coolpup enrichment. This is the contact O/E adaptation. The Fig. 6c readout itself, the domain-rescaled local pileup (`compartment_domain_pileup`: `coolpup.py --local --rescale` of the image, per sample and class, from a cooler or, through `hictk convert`, a Juicer `.hic`), is measure `compartment_domain_pileup_change`; its `domain_oe`/`center_oe` and the long-format matrices are delivered, near-diagonal masked pixels as NaN. The shifted-control expected is random (`pileup_seed` fixes it); the authors' pileups were unseeded, coolpuppy 0.9.x. Fig. 6b: with `signal_baseline` empty the ChIP −log10 p tracks are read as they are (no control track) and `compartment_domain_readouts` delivers per-sample per-class distributions and Mann-Whitney U tests between adjacent classes.

Continuous signal is sum(value × overlap_bp)/finite_support_bp. Zero is measured signal; NaN and absent intervals are excluded with separate counts. Report covered, finite, missing and uncovered bases and support fraction. Exact duplicate intervals collapse; nonidentical overlaps fail. This differs from original unweighted bedtools map -o mean for unequal or clipped intervals; it agrees for equal-width fully contained finite intervals. Processed signal can be normalized enrichment, –log10(p), or another continuous measurement; one comparison must share signal_name and signal_unit. Raw ChIP alignment, normalization and statistical testing are outside this chain.

Per-domain changes use the reference-member arithmetic mean at **that same domain**; missing reference support remains missing. Each domain also carries its continuous reference E1 (reference_e1_mean: finite reference E1 of the overlapping bins weighted by the bases each bin has inside the domain, so a partly covered bin counts by its overlap; reference_e1_bp: those bases), beside the class annotation. compartment_domain_changes also delivers per_condition.tsv: one row per domain and condition, the condition's member mean against the reference-member mean and min/max at that domain (compare_to_reference's member-range rule applied to one domain at a time: difference, positive-value log2 ratio, member min/max, range position below/within/above, reason when not read); a member missing at a domain leaves that domain's condition values missing. Associations across domains come from the library's generic feature_association operator (core), included twice by the family: each domain's reference E1 against its contact change (reference_e1_vs_contact_change), and its processed-signal change against its contact change on the same domain and condition (signal_change_vs_contact_change). Both read per_condition.tsv; a change is log2_ratio by default (association_change: difference also works), the reference condition is left out. Each pair gets Spearman rho (main) and Pearson r, n, two-sided p and an object bootstrap percentile interval (bootstrap_reps 1000, bootstrap_seed 714): over all domains, within reference_e1_mean > 0 and < 0 (the A and B sides), and after removing the mean of each annotation class from both quantities (pooled within-class correlation, p with n - 2 - (classes - 1) degrees of freedom). Domains are not independent, so p is descriptive and the interval too narrow when neighbours are correlated; a correlation is not causation. The strata are the sign of the base-weighted reference E1, not the class annotation (a domain of a mixed annotation still falls on one side). Class summaries use equal-weight domains finite in **every selected sample in that branch**, reporting n_features, n_eligible, n_common and stable common feature IDs. Contacts and signal keep independent sample identities. Existing compare_to_reference gives class means, signed differences, positive-value ratios, reference-member min/max and descriptive range position. This is not a significance test; a missing class yields NaN and a reason.

Declared pooled/derived maps can generate reference PC1 but cannot be biological comparison members. Their members/source_samples/pooled facts are retained and comparison refuses them with an exclude_samples instruction. The driver verifies that exclusion restores atomic measurements and reference means. Undeclared biological relationships cannot be inferred from sample names. Common finite-domain support does not guarantee identical covered signal bases: differing missing/absent support can change a domain mean, so inspect the delivered coverage and missing-base counts.

## Chromosomes

The engine-wide default of `chroms` is the assembly's autosomes. This query's default is wider
(`standard_defaults.chroms` and `parameter_overrides.chroms` in its query): **every chromosome the registered matrices cover
except chrY and chrM** (`dataset.matrix_chroms_except`), because the published Fig. 6 products include chrX: the fixed-domain
class tables and class beds cover it, and the pileups (`coolpup.sh`, no chromosome restriction; coolpup excludes chrY and chrM by default)
include it. The plan states the rule and its source when the default was used. A dataset's own `defaults.chroms` or the call's
`chroms` replaces it, and registered domains or PC1 bins on a chromosome outside `chroms` are marked `excluded_by_chroms`.
The other two published chains ([boundary multifactor](custardpy-boundary-multifactor.md) and
[reference DRF](custardpy-reference-drf.md)) leave chrX out, so the three queries differ in default chromosome scope.

## Inputs and delivered evidence

Import fixed TADs through existing boundary_table / tad_set. Import headerless bedGraph or headered TSV through signal_bedgraph / signal_track. Required signal declaration facts include sample, condition, signal_unit, signal_normalization and coordinate_system: 0-based-half-open, plus normal external-set cell/source/role and optional known assembly. TSV can map columns through options.columns, including value; bedGraph defaults to its fourth column. Sample identity is per object and never guessed from filenames or matched to Hi-C IDs. ChIP condition declarations must use requested group labels when callers rename groups.

Terminal tables contain reference bins/cutoffs; full TAD annotations and coverage (with reference_e1_mean); domain contact/signal values with same-domain changes, per sample and per condition; feature_association/associations.tsv (the two associations above); common-support class summaries; and separate reference comparisons.

## Verification

Core tests (`tests/core/library/test_compartment_domains.py`, `test_feature_association.py`, `test_pileup.py`)
check the method on small constructed inputs:

- reference classes are quartiles of all finite E1, and bins without E1 are strong B;
- a domain is strong or weak only above 70% in integer bases;
- the domain signal and the reference E1 are weighted by overlapped bases;
- a change is read against the reference members of that domain only;
- the domain distribution and adjacent-class tests equal `scipy.stats` on each sample's finite domains;
- the fixed-domain O/E is the mean of pixel over diagonal expected;
- the association: correlations and p values equal `scipy.stats` across joins and strata, the residual correlations
  are those of hand-computed residuals with partial degrees of freedom, and the bootstrap interval is reproducible by
  seed (a degenerate input says why);
- the same inputs and seed give the same pileups at any number of cores.

The tests do not compare against the published figures; they check the definitions this page states. The shifted-control expected of the pileup is random; `pileup_seed` fixes it, so two runs with the same seed agree.

## Method choices under review

These choices follow the published workflow or the tool's own code. They have no independent expert confirmation yet.

- **Domain contact definition.** Contact is the mean O/E of the finite upper-triangle pixels inside each fixed domain, with equal weight per domain. The literature uses several definitions of domain strength (inside against outside, mean O/E inside, and others), and the two cited definitions of domains and insulation boundaries (Dixon et al. 2012; Crane et al. 2015) do not define this quantity. Which definition is standard for a domain-level contact change is open. The domain-rescaled pileup readout (`compartment_domain_pileup_change`) is delivered beside it for that reason.
- **Whose E1 groups the bins.** The reference classes come from the reference map's GC-oriented E1 and fix the same domains across samples, so a change is a change at fixed A and B domains. The alternative, grouping each sample by its own E1, answers a different question (whether the A/B assignment itself moves with the treatment). Which reading should be the default for a question about compartment change is open.
- **Eigenvector axis and view.** E1 is the compartment axis by default, and the run stops when E2 correlates more strongly with GC than E1. Computing the compartment per chromosome arm instead of per whole chromosome, or taking the GC-correlated eigenvector per region (`compartment_axis: gc`), changes the class assignment. Which is preferable is open, and the arm-based variant has been explored only.
- **Missing PC1 bins.** A bin without a finite PC1 is StrongB by default (the later classifier revision) and unclassified in the 2023 version; domains with many such bins can change class between the two.
- **Default chromosome scope** differs between this query and the other two chains (above).
- **Objects as independent draws.** The association p values and the bootstrap interval treat neighbouring domains as independent although they share their surroundings, so the p values are optimistic and the interval too narrow when neighbours are correlated. Whether a block bootstrap or a spatially aware test should replace them is open.
