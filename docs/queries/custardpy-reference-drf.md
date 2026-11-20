---
title: Reference DRF segments
status: current
source: "assets/queries/reference-drf-segments/query.yaml; assets/measures/reference_*drf*.yaml; assets/operators/reference_drf*.yaml; vocabulary/ (group_classes); src/hicagent/compiler.py (registered_sides); src/hicagent/sides.py; tests/core/library/test_reference_drf.py; tests/core/engine/test_registry_sides.py"
---

# CustardPy reference-relative DRF

`reference-drf-segments` is the scientific query. It names five measures: `reference_relative_drf`,
`reference_drf_selection`, `reference_drf_script_segments`, `reference_drf_transition_profiles` and
`reference_drf_selected_cosine`. `reference-drf-family` and `reference-drf-chain` supply the generated engine wiring. The query computes DRF for
every caller-selected sample, independent-unit group intervals, effect-selected bins and touching segments,
reference PC1 transition relationships, aligned two-sided PC1/DRF profiles, and the descriptive cosine of local
relative-contact matrices.

This measurement is separate from `directional_frequency`, which computes a single-sample log2 ratio of
downstream/upstream means and is not part of this release. The measure registry owns each quantity's scale, sign,
support, reference, comparison and limitations. No expected paper result or dataset label enters the computations.

## Method source

Public source: the CustardPy repository (<https://github.com/rnakato/CustardPy>) at commit
`32ec0351dcce0dd92c1c38da42970bea58958040`. Paper: Nakato et al., Nature Communications 2023,
<https://doi.org/10.1038/s41467-023-41316-4>, "Directional relative frequency" Methods and Fig. 7b–e. Source hashes
are recorded in the operators and measures.

`PyPI/custardpy/HiCmodule.py:37–38,64–67` scales the symmetric chromosome matrix by
`10000000 / nansum(matrix)` and takes natural `log1p`. Despite its RPM name, the target is ten million.
`DirectionalRelativeFreq.py:11–24` median-filters the reference log matrix, subtracts that from each
sample log matrix, and median-filters the difference, with an odd square filter of width 3 by default.
The asymmetric filtering means reference versus itself need not be identically zero.

`getDirectionalRelativeFreq:26–43` averages offsets `floor(lower/bin)+1` through `floor(upper/bin)`
inclusive. `getarraydiff` subtracts upstream from downstream means. Only bins with the complete upper
distance window inside the chromosome are computed; source endpoints are zero. This chain preserves
those zeros by default but marks them unevaluable for interval estimation; `endpoint_policy: nan`
changes their displayed value. The paper displays sums and plain log; executable-source means and
`log1p` are the implemented scale. Multiplying by the number of offsets would change the threshold scale.

The class defaults to 0–2 Mb. The differential CLI's `--distance_min/--distance_max` and the
paper Methods use 0.5–2 Mb. The query defaults to the latter, with `reference_drf_range` explicit.
`loadData.py:_load_from_cool` loads raw counts when `norm_matrix` is absent. Consequently
`weight: false` is the default here. A named cooler weight is a configurable adaptation; NaN pixels
are zero-filled before filtering and invalid weighted central bins are unestimable. Weighted local
cosine masks invalid bins, and condition means require common finite support.

`custardpy_differential_DRF:getCI/getDifferentialDRFregions` compares strictly disjoint 99% t confidence
intervals and requires `abs(treated group mean DRF) > 0.7`. The threshold is on the mean, not the
treatment-minus-baseline difference. The comparison target is the caller's `reference_condition`,
distinct from the single reference matrix selected by `reference_samples`.

`getBedfromList` merges directly adjacent selected bins regardless of sign. `merge_direction: any`
preserves this; `same` additionally requires equal sign. Nonselected bins, genomic gaps and chromosome
boundaries are never bridged. The segment peak is the selected-bin mean with largest absolute value,
excluding the half-open segment end; the source `addmaxval` instead includes that end in its label slice.

The original CustardPy notebooks illustrate RPM relative matrices, DRF and PC1 in the same local regions. They use
older `DirectionalFreqRatio`/`make3dmatrixRatio` imports. Their illustrated regions and sample names are not
defaults or expected results in this package.

## Standard roles

The query carries the standard way of choosing the roles this question needs: which samples are the treated
side, which the comparison side, which count as interval units, which map is the DRF reference, how segments are
called and which samples enter the similarity (`standard_roles` in
`assets/sets/lab/queries/reference-drf-segments/query.yaml`; the class names are `group_classes` in `vocabulary/`).
The operators keep every choice (`reference_drf_custardpy` still takes any two sides, the native chain any
units); the standard fills a role only when the call names none of them. It is written into the query, not a
measure, because it is about how this kind of question picks its parameters, not about what a quantity is; it
changes no computation, only which values arrive.

The standard follows the published analysis (Nakato et al. 2023, Methods "Directional relative frequency") and the
authors' saved differential-region lists. In the Methods the samples are classified as "cohesin and loaders",
"cohesin unloaders" and "others (including control)"; a region is differential where the 99% intervals of
"cohesin and loaders" and "others" do not overlap and the mean DRF of "cohesin and loaders" exceeds 0.7 in
magnitude. In the saved lists the cohesin-and-loaders group holds the merged maps beside the single libraries, the
others group is every other sample (controls included), the unloaders are in neither, and the first map is the
merged control.

| Role | Rule (no sample names) | Source |
|---|---|---|
| treated side | the registered group of class "cohesin and loaders" | Methods |
| comparison side | the registered group(s) of class "others (including control)", not only the control replicates | Methods |
| neither side | the class "cohesin unloaders"; every other registered group | Methods |
| interval units | every registered sample on a side, a merged map listed as its own sample included | authors' saved lists (the paper does not say) |
| DRF reference map | the one merged map of the registry's reference condition; none or several: the call names it | authors' saved lists (first map) |
| segment calling | `custardpy_script`; the native chain stays beside it as the cross-check | Methods, CustardPy |
| similarity samples | one representative map per perturbation target among the perturbed samples (a control or vehicle is not a perturbation; a double knockdown is a target of its own), the merged map when one exists, labelled by target (`samples.<name>.perturbation_target`); withheld, and said, when a target has several maps and no single merged map or the registry records no target | authors' Fig. 7e sample list (`similarity_reference`) |

**Perturbation targets and the vocabulary.** The registry records what each sample's perturbation acts on
(`samples.<name>.perturbation_target`, `data/registry/FIELDS.md`). `vocabulary/` `group_classes` gives each
class its `targets` with the source of each: cohesin and loaders hold RAD21, the other ring subunits, NIPBL and
MAU2; unloaders hold WAPL, PDS5A and PDS5B; others hold CTCF, ESCO1, BET (JQ1) and `none` (controls). Precedence: a
grouping the dataset itself declares (a sample table column) wins; the vocabulary only fills in when the registry
declares none. A sample's class is the class all its targets belong to; a target the vocabulary does not know, or
targets in two classes, leave the sample without a class and the call is asked for the sides (`needs`: the samples and
why). Where the declared group and the vocabulary disagree the sample stays where the registry puts it, and the plan
page, the run reply and the cards list it. On the published data this concerns a NIPBL knockdown the registry places
under `others` and a MAU2 knockdown it leaves unclassified; neither is on the treated side. The registered reference
map is a role, not a class: it is on neither side when the sides are derived and is not counted as a disagreement.

**Default similarity set against the authors' Fig. 7e set.** The rule above and the authors' set (`similarity_reference`
in the query) differ in exactly one place on the published registry: the rule also takes the NIPBL+RAD21 double
knockdown, which the authors' set does not hold although it holds the other double knockdown (PDS5A+PDS5B). No generic
rule explains that, so it is not hard-coded away: the default keeps it, the plan page, the run reply and the cards say
so, and narrowing is the call's (`similarity_samples`, `similarity_labels`).

**Which maps get a compartment PC1 (`pc1_samples`).** The reference map's PC1 is always computed (it gives the
transitions). The per-sample PC1 of the profile table is computed, by default, for one representative treated-side map
per perturbation target (the merged map where one exists; a target with several maps and no single merged map keeps all
of them), not for every compared sample: the authors' Fig. 7c/7d read the reference map and one treated map. The plan
page, the run reply and the cards say which maps and why; `pc1_samples` widens or changes it, and a call that does is
listed with the standard it replaced. A registry that records no perturbation target gets PC1 for every sample of the
compared conditions, and the page says so.

**Chromosomes.** The default is the autosomes the registered matrices cover (`standard_defaults.chroms`): the authors'
differential-DRF analysis covers chr1–chr22, so chrX, chrY and chrM are not in the differential regions. `chroms` widens
it. With `chroms` taking only some chromosomes, the results speak only for those chromosomes.

A group value is recognised after lower-casing and dropping punctuation and "and" (`cohesin_and_loaders`,
`Cohesin-and-Loaders` and "cohesin and loaders" are one class). When the registry declares a grouping whose values are
not both a treated and a comparison class, nothing is assumed: the call is asked for both sides (`needs`, with a note
that the values are not the standard's classes). A registry that declares no grouping but records perturbation targets
gets the sides from the vocabulary; one that records neither is asked. The plan page, the run reply and the first screen
of the cards state the roles ("Standard roles ... treated side = ...; comparison side = ...; on neither side: ...") and
answer the worry that a merged map and its libraries count twice: what the authors did, the group sizes with and without
the merged maps, and the t multiplier of the 99% interval at each. A call that sets a role itself (own `groups`, other
`treated_groups`, `interval_samples`, `reference_samples`, `segment_calling`) replaces that role, and the same places list
what it replaced and what the standard would have been (`how.sides.standard.changes`, `hicagent.sides.sides_lines`).

## Scientific and execution contract

Intervals use finite evaluable readings from declared independent units only. Declare `interval_samples`
or `independent_units`; verified registry independence can also provide eligibility; when the two sides come
from the registry's grouping (`treated_groups`, `comparison_groups`, below) every registered sample on a side is
one unit. A merged map the registry lists as its own sample (`map_kind: merged`) is that sample and counts as
registered; pooled/derived maps (the engine's own pools, facts `pooled`, `members`, `source_samples`) never enter
n, even if explicitly selected.

**Sides from the registry's grouping** (`compiler.registered_sides`, `Dataset.grouping`): a column of the registry's
sample table (`samples.<name>.table.<column>`, `data/registry/FIELDS.md`) that splits the samples into groups is the
grouping; `group_column` names it (default: the only such column), `treated_groups` and `comparison_groups` name
its values for the two sides (several comparison values pool into one group, `a+b`). They fill `groups`,
`reference_condition` (the comparison side) and `interval_samples` as the call's values (source `derived from the
dataset`), and `how.sides` records which samples are on which side; the plan page and the first screen of the cards
state it (`hicagent.sides.sides_lines`). A call that gives neither side, nor groups or conditions, while the registry
has a grouping is asked for both sides (`needs`). A call that gives its own `groups` or `interval_samples` replaces
the registered grouping or units, and the delivery says where they differ: samples of a registered group the call
leaves out, units it does not count. The registry cannot say which value is the treated side; that comes from the
standard roles when its values are the standard's classes, otherwise from the call. The shared registry patch
preserves declared pool lineage. Duplicate sample identities or independent units are rejected. Singleton and
empty-support intervals have unavailable bounds; a zero-variance group with n>=2 has a point interval (an intentional
repair of scipy's zero-scale t-interval NaN). These are descriptive per-bin screens, without genome-wide
multiple-testing correction. A common reference also induces dependence among DRFs.

Each registered operation does one computation or decision:

1. `reference_drf`: normalized, filtered reference-relative per-bin measurement, using sparse matrices
   and bounded dense tiles with enough halo for both median filters.
2. `reference_drf_intervals`: groupwise independent-unit intervals and membership.
3. `reference_drf_screen`: effect/interval selection from computed intervals.
4. `reference_drf_segments`: touching selected-bin segments.
5. Existing `compartment_call` and `compartment_transitions`: GC-oriented PC1 and finite touching
   sign transitions, zero assigned A, transition position at the right bin's start. The compartment axis is E1 by
   default; where E2 correlates more strongly with GC than E1 the pc1_orientation check stops the
   run after compartment_call, and compartment_axis="gc" takes the eigenvector most correlated with GC per region
   (accept=["pc1_orientation"] keeps E1 and names the regions on top of the answer).
6. `reference_drf_relations`: overlap and nearest relationships using existing `interval_relations`. The transition
   interval is the right bin, so a segment ending exactly at a transition has no overlap row at
   transition_flank_bp 0 but a nearest distance of 0; the card lists each segment's nearest distance beside the
   overlap counts.
7. `reference_drf_profiles`: segment-midpoint aligned two-sided PC1/DRF long tables.
8. `reference_drf_cosine`: local relative-contact sample/condition pair similarities and distributions.
9. `reference_drf_grouping`: optional descriptive clustering from cosine pairs.

Effect thresholds do not affect DRF, intervals or PC1 reuse keys. Grouping counts do not affect cosine.
The typed `drf_reference_track` and `drf_tracks` inputs can replace PC1 computation with existing
processed engine objects. Supply the reference object only in drf_reference_track; omit it from drf_tracks to avoid binding an object twice. Default computation is GC-oriented; supplied tracks retain their checks and
source facts. Asking only selected measures prunes unrelated downstream computations.

Cosine follows Fig. 7e's **relative interaction frequency**, rather than SCC or a cosine of the DRF
scalar track. Each selected segment defines a midpoint; its local square extends
`cosine_flank_bp` (default 2 Mb) on each side and is clipped to chromosome endpoints. Both triangles
and diagonal are flattened. Zero norms and missing support are unavailable, with counts and reasons.
This source-style default is `cosine_geometry: center_window`; it may include pixels outside the
selected segment. Set `cosine_geometry: segment` to restrict the square to the actual selected
bin-aligned segment bounds. Flank is then unused and recorded as such. Median filtering still reads
its required halo, but only the chosen square contributes to cosine. Both modes export actual bounds
and use the same measurement scale; the strict mode is a declared support adaptation.
Condition vectors are means of independent interval-included members before cosine. Median and IQR
summarize the segment distribution. `drf_cluster_counts: []` disables clustering; requested cuts use
average linkage on `1 - median segment cosine`. These aggregation choices are explicit adaptations;
the original notebooks do not implement the entire condition-mean cosine operation.

Profile anchors are segment midpoints snapped down to the declared bin grid, in genomic orientation.
Both sides have the same offset grid. Missing or out-of-chromosome offsets remain rows with NaN and
unevaluable status. These requested-offset rows do not assert valid genomic intervals outside the
chromosome. Profiles require matching input bin grids; explicit rebinning is required for a different
PC1 resolution. Reference sign-transition intervals and their positive/negative labels are retained.

All result tables use coordinates, sample and condition semantics; object hashes stay in metadata
provenance. Cosine and profiles declare whether the compared samples also selected the regions.
Similarity describes the selected set; it does not independently validate the selection.

## Verification

The method is checked against the original formulas by core tests, each with its tolerance:

- `tests/core/library/test_reference_drf.py`: the tiled DRF equals the dense formula, and cis normalization leaves
  invalid bins out; the DRF read from Juicer dense matrices equals the DRF read from a cooler of the same contacts;
  the Fig. 7e similarity is the correlation of the cosine matrix and keeps the plain cosine; a group is selected by its
  effect, and a pool or duplicate cannot inflate n; profiles align on both sides with half-open transitions, and the
  cosine is defined by pattern; the selected-segment cosine excludes the flanking pixels.
- `tests/core/engine/test_registry_sides.py` covers the standard roles: a call with no role gets the lab standard and
  a call that sets a role replaces it, with the record saying what the standard was; the call's own sides replace the
  registry's; the lab classes are recognised in any spelling; a registry without a grouping is classed by its
  targets; the default similarity set and the default PC1 maps.

## Method choices under review

These choices have several defensible values; each is stated with its current value so a reader can judge it.

- **Where the DRF reading comes from.** The query cites the CustardPy publication and its output. Who first defined the
  directional relative frequency, and how it relates to the directionality index of Dixon et al. 2012, is not
  established here.
- **Threshold on the group mean.** A bin is selected when the treated group's mean DRF exceeds 0.7 in magnitude and the
  99% intervals of the two sides are disjoint (`effect_threshold`, `confidence`). The 0.7 is the published choice; the
  threshold is on the mean of one side, not on the difference between the sides.
- **No multiple-testing correction.** The 99% t intervals are per-bin descriptive screens. Their number follows the
  number of bins and chromosomes, and no genome-wide correction is applied.
- **Reference and independent units.** One reference map carries every DRF, so the DRFs of different samples depend on
  it. A merged map and the libraries it pools both count as units on a side, as in the authors' lists; the cards give the
  group sizes with and without merged maps.
- **Aggregation for the similarity.** Condition vectors are means over interval-included members, and the default
  square extends 2 Mb around each segment midpoint, so it can include pixels outside the segment. These are adaptations
  of the original notebooks, which do not compute a condition-mean cosine; `cosine_geometry: segment` restricts the
  square to the segment.
