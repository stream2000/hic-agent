---
title: Juicer .hic input
status: current
source: "src/hicagent/dataset.py (MATRIX_FORMATS, juicer matrix objects); src/hicagent/conversion.py; src/hicagent/compiler.py (matrix_format_choice); assets/sets/core/measures/compartment_strength.yaml; operators insulation, call_loops_hiccups, arrowhead_domains, hic_to_cooler"
---

# Juicer `.hic` input

A sample's contact map can be registered as a cooler/mcool, as a Juicer `.hic`, or as Juicer dense text matrices
([registering a dataset](data-and-workspace.md#datasets)). This page says how a `.hic` map is read: by a tool that
reads `.hic` itself where the field has one, and through a conversion to cooler otherwise.

## Two routes

**Native recipes.** Where a standard Juicer or CustardPy tool computes the analysis, that tool's computation is its
own recipe: a measure, or a locked operator method, beside the cooltools one, run on the `.hic` in the tool's
image with no conversion. Each has its own golden reference. Recipes that give different numbers have different
canonical ids, so their results are never presented as comparable. Native recipes in this release:

| Analysis | Native `.hic` recipe | Beside it |
| --- | --- | --- |
| A/B compartments (E1/PC1) | CustardPy Juicer PC1 (`compartment_method: custardpy_juicer`, id part `e1_recipe=juicer_pc1`), only where the call names it | cooltools `eigs_cis` (`cooltools_e1`), the default, on the cooler a `.hic` is converted to |
| Insulation | CustardPy `InsulationScore.py` (`insulation` method `custardpy_image`) | cooltools insulation (method `cooltools`) |
| Loop calls | Juicer HiCCUPS | cooltools dots |
| Domain calls | Juicer Arrowhead | — |
| Contact and Pearson maps | `juicer_tools dump` / `pearsons` | cooler region matrix |

The operators that read each matrix format, generated from the library (HiCCUPS, Arrowhead and the `.hic` region
matrix read the `.hic` file itself, input type `hic_file`, and are not counted here):

<!-- generated:format-support -->
Counted from the `matrix_formats` of the core and lab operators (and of their methods) by `scripts/docs/gen_docs.py`; an operator that declares none reads cooler/mcool only.

| Item | Count |
|---|---:|
| Operators that read Hi-C matrices | 37 |
| of which read cooler/mcool | 36 |
| of which read Juicer `.hic` | 4 |
| of which read Juicer dense text matrices | 5 |

Operators that read `.hic`: `compartment_call`, `hic_to_cooler`, `insulation`, `reference_drf_custardpy`.
<!-- /generated -->

**Conversion.** For an operator that reads only cooler (P(s), saddles, pileups and most cooltools statistics), the
compiler inserts one `hic_to_cooler` step per sample and bin size before the step that needs it:

- `hictk convert` writes the cooler; `cooler balance` with its defaults (genome-wide, `mad_max` 5, `min_nnz` 10,
  `ignore_diags` 2) writes the `weight` column. This is ICE, the normalization a cooler from mcool already carries,
  so a comparison that mixes `.hic`- and mcool-sourced samples stays on one normalization.
- The `.hic` file's own KR vector is kept as `juicer_kr_mult` (1/KR, multiplicative), and its genome-wide KR as
  `juicer_gw_kr_mult` (1/GW_KR), each only when the `.hic` lists that vector at the bin size; a step reads one by
  naming it as its weight (an inter-chromosomal analysis on Juicer's genome-wide KR, as Rao 2014 did). They are listed
  in the map's `carried_weights` fact and the receipt's conversion line. The normalization
  is a `profile_overridable` parameter: default ICE, KR a registered alternative that no variant sets yet.
- A weight column named KR, VC, VC_SQRT or SCALE, or one marked as divisive, is never handed to a step that multiplies
  counts by it.
- Only the query's direct matrix inputs are converted, not a `.hic` made by an earlier step.
- The conversion is an ordinary step with its own reuse key (converter version, `.hic` content hash, bin size,
  normalization). With `conversion_store` set (`HICAGENT_CONVERSION_STORE`), finished conversions are also kept by
  content in that directory, so a second workspace copies one instead of balancing again. Converting and balancing
  one sample at one resolution took 2 to 16 minutes on the maps it was measured on.
- The receipt lists each conversion under `conversions` (sample, bin size, source object and hash, tool, image,
  normalization), and the methods text has one line per conversion ("converted from .hic with …").

## Which recipe a request gets

A recipe never depends on the input format. For compartments, `compartment_method` is a plain default, `cooltools`, for
every format: a `.hic`-only sample is converted to a cooler first (`hic_to_cooler`, DESIGN 10.2 route 2), carrying the
file's own stored vector (SCALE, then KR) when it holds one, so the same E1 recipe (the best of three eigenvectors by
absolute Spearman correlation with the phasing track) runs on a cooler sample and on a `.hic` sample, and a selection that
mixes the two is read by one recipe. The pooled control's `reference_e1_method` is `cooltools` in the same way. A call may
give `compartment_method: custardpy_juicer` to run CustardPy's Juicer PC1 (h1d, PC1 only, whole chromosomes) on the `.hic`
itself; that recipe has its own id (`e1_recipe=juicer_pc1`), and its equal-depth draws, split halves and merged control are
coolers, which the measures state as a limit under that value. A dense Juicer matrix cannot be converted, so the default
refuses it, naming `custardpy_juicer` as the recipe that reads it. A library lint
(`tests/core/library/test_one_recipe_per_format_lint.py`) fails when a recipe parameter takes its default from the matrix
format.

Other analyses with a native recipe choose it by method or by measure name; the measure's `describe` page says which
format each recipe reads.
