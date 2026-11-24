---
title: Library layout
status: current
source: "docs/engine/assets.md:1-112"
---

# Asset library: directories, versions, reference resources, and type catalogue

Read this when writing assets (templates, operators, checks, and types) or changing the loader. Asset set manifests and selection for a session are described in "Asset sets and the session writable layer." [`ENGINE.md`](../method/engine-overview.md) Documentation names are relative to `docs/`, for example [`engine/operators.md`](operators.md). Code and asset paths are relative to the repository root. See the reference index for when to read this page. [`ENGINE.md`](index.md)

## Terminology

- "Template" in prose means query in code and files (`kind: query`, `assets/sets/lab/queries/`, `find(query=...)`).
- "Operator" in prose means operator in code and files (`assets/operators/*.yaml` and the `operator:` step key).
- Code identifiers and filenames retain their names.

## Directories

The asset repository holds one directory per set (`assets/sets/core/`, `assets/sets/lab/`); each has the layout below,
and a set other than `core` carries only what it adds (its `assetset.yaml` names the sets it `requires`). Paths below
are relative to a set directory; the library the engine loads is the merged view of the enabled sets
([method/engine-overview.md](../method/engine-overview.md), "Asset sets and the writable layer").

```text
sets/<set>/
  assetset.yaml                  Set name, release version, format, requires and overrides; the set declaring the tool roles names the environment file and tools
  environment.yml                Dependencies used by asset code
  types/<type>.yaml              Type catalogue, one file per type (see "Type catalogue")
  vocabulary/<section>/<name>.yaml  Parameter vocabulary, one file per entry (concepts, scales, inputs, labels, group_classes, applies_to)
  variants/<name>.yaml           Registered variants (kind: variant): named values for the measures or fragment groups they extend, chosen with preset=
  glossary/<key>.yaml            Glossary, one file per term
  references/<kind>/<name>.yaml  Registered assemblies, assembly checks, images and papers, one file each (paths in them are relative to references/)
  queries/<query name>/
    query.yaml                   Manifest (`engine/query-format.md`)
    scripts/                     Scripts used by script steps
    examples/                    Query files referenced in manifest examples (optional)
    compiled.yaml                Expanded flat steps (written when the engine saves a query file)
    tests/cases.yaml             Regression record (written at query save, `engine/delivery-and-save.md`, "Regression records")
    ran.yaml                     Successful-run record, appending version hash, run ID, and time at each successful delivery
    review.yaml                  Review record
  operators/<operator name>.py   Operator implementation (`engine/operators.md`), with underscore-prefixed shared modules such as `_common.py`
  operators/*.yaml               Operator registrations: input and output types, parameters, built-in checks, Provenance, split into files by package
  checks/<check name>/
    check.yaml                   Check manifest (`engine/checks.md`)
    check.py                     Judging function
    tests/cases.yaml             Trap, twin, and hint replay cases (`engine/tests-and-env.md`, "Tests and review")
  domains.py                     Functions computing allowed parameter values from Dataset and assembly (e.g. available compartment views) for compilation defaults
  references/assemblies/     Reference resource registry (see "Reference resources")
  references/<assembly>/         Small registered files (chromosome lengths and arm tables)
```

## Versions and review status

- **Content determines versions.** An operator version hashes the registered entry without parameter `tunable` metadata and the code closure of the implementation (`src/hicagent/library/closure.py`: the definitions it reaches in the files it imports, at the level of functions and constants, and in the engine code its worker runs), and other files in `sources`. A check version hashes its manifest and judging function file. A template version hashes its manifest, operator versions for each step, all check versions in the library, script hashes, and included template versions. Versions for computation are never entered manually.
- **Asset set identity** comes from manifest `name`, declared release `version`, and content hash. The loader exposes `Library.name`, `Library.release`, and `Library.version` respectively. The latter hashes paths and bytes of all files in the set apart from `__pycache__` and deferred directories, including the manifest and environment file. Receipt `asset_set` records `name`, `release`, and `environment`. History `history.jsonl` records name and release as `asset_set` and `asset_release` and retains the library path and content hash.
- **Workspace operator revisions.** `local/operators/<name>.json` points to the active revision under
  `local/operator-revisions/<digest>/`. Each revision keeps its descriptor and declared sources together.
  Replacing the operator updates the pointer. An already loaded library keeps its bundle paths, and Python
  loading uses the revision's own root for relative imports and sibling files. Active local revisions
  contribute to `Library.version`. See `src/hicagent/library/registration.py` and `src/hicagent/library/load.py`.
- **Review status** has three values from the current template version and two records.
  - Reviewed (`reviewed`). The latest `review.yaml` entry passes and its content hash matches the current version.
  - Ran (`ran`). An entry matching the current hash exists in the asset set's `ran.yaml` or the workspace writable layer's `ran/<query name>/ran.yaml`. Writable-layer templates use `ran.yaml` in their own directory.
  - Candidate (`candidate`). Neither condition holds.

  Changes to the manifest or its operators or scripts change the version and automatically return status to candidate. Find can list and use templates with any of the three statuses.

## Reference resources

`references.yaml` registers species, coordinate convention (zero-based, half-open), FASTA and `.fai` paths and sha256, chromosome lengths, arm tables, and GC tracks for each resolution by assembly. hg38, hg19, mm9, and a synthetic test assembly are registered. Mouse chromosomes are telocentric, so mm9 has no arm table and defaults to whole chromosomes. hg19 chromosome names have no `chr` prefix.

- Compute GC tracks ahead of time from registered FASTA and Bins and register paths and hashes. Compilation checks dependencies in operator `references` and states assembly and resolution if GC is missing. Templates declaring component degradation disable the affected component, return the missing item, and continue with others. [`engine/operators.md`](operators.md), "Operator registration"
- An assembly's reference resource digest enters the reuse key for steps using it. The digest uses loaded records with absolute paths, so moving the asset library changes those steps' reuse keys (`archive/pitfalls/runs.md` 5.3).

## Type catalogue

`types/` registers names, meanings, storage formats, object ID prefixes, type-specific identity fields, fixed columns (`columns`), coordinate columns (`coordinate_columns`), and attached checks (`combine_checks`). Operators and script steps can declare only registered input and output types. For actual operator files and table columns, inspect the operator's registration and description with `find(query=operator_name)`. [`engine/operators.md`](operators.md), "Operator registration"

Fixed columns reproduce `columns` in `types/` verbatim. "Undeclared" indicates no registered fixed columns. See the operator declaration for actual file structure.

| Type name | Meaning | Fixed columns (`columns`) |
| --- | --- | --- |
| `matrix` | Contact matrix at one resolution. External cool or a layer of mcool stores only a pointer | Undeclared |
| `qc_report` | Quality report across matrix resolutions, including whether weights are present and fraction of valid Bins | Undeclared |
| `pc1_track` | Eigenvector track for one sample | Undeclared |
| `compartment_delta` | Comparison of A/B compartments between two conditions, with per-Bin PC1 Change and merged change segments | Undeclared |
| `insulation_track` | One sample's Insulation score track, without calling boundaries | `chrom`, `start`, `end`, `is_bad_bin`, `log2_insulation_score_<window>`, `n_valid_pixels_<window>`, `boundary_strength_<window>` |
| `boundary_set` | Set of boundary positions, either calls or imported intervals | `chrom`, `start`, `end`, `strength`, `evaluable` |
| `boundary_delta` | Per-boundary comparison between two conditions and proportions by class | `chrom`, `start`, `end`, `is_<sample>`, `mean_<condition>`, `delta`, `class` |
| `boundary_change` | Mean log2 insulation Change, Replicate noise classification, and retention in Replicate calls by fixed reference boundary and condition | `chrom`, `start`, `end`, `window`, `condition`, `n_replicates`, `evaluable`, `reference_mean_log2IS`, `mean_log2IS`, `delta_log2IS`, `noise_cutoff`, `class`, `n_replicates_called`, `retained_all`, `retained_any` |
| `overlap_table` | Grouped counts after overlapping two interval sets | Undeclared |
| `expected_table` | Cis Expected contacts versus distance for one sample matrix | Undeclared |
| `grouping_record` | Verified mapping of conditions to Replicate samples and members of pooled matrices | Undeclared |
| `scc_matrix` | Pairwise stratum-adjusted correlation coefficient (SCC) for samples | `sample_a`, `sample_b`, `chrom`, `scc`, `chrom_length` |
| `strength_table` | Per-sample Compartment strength from saddle and comparison across conditions | Undeclared |
| `loop_set` | Loop anchor pairs, from calls or imported tables | Undeclared |
| `apa_table` | Aggregate strength on a Fixed loop set per sample and comparison across conditions | Undeclared |
| `peak_set` | ChIP-seq Peak intervals with condition, Replicate, assembly, and Provenance declarations | Undeclared |
| `metric_table` | Long-form metrics table by sample or condition | Undeclared |
| `overview_table` | Wide overview by condition, joined from metric tables sharing the same grouping | Undeclared |
| `tad_set` | Imported original TAD intervals, as whole intervals | Undeclared |
| `delivery_bundle` | Immutable file generated by the engine for a delivery, linking source template outputs and the current receipt. [`delivery-and-save.md`](delivery-and-save.md), "Delivery" | Undeclared |
| `matrix_qc_metrics` | Finite weight coverage and cooler metadata by sample, resolution, Region, and metric | `sample`, `condition`, `bin_size`, `weight`, `chrom`, `metric`, `value`, `numerator`, `denominator` |
| `qc_clusters` | Descriptive 1-SCC clustering when k is explicit | `sample`, `k`, `cluster`, `linkage_method`, `status` |
| `qc_groups` | Proposed member grouping and registered experimental conditions, without confirmation | `sample`, `registered_condition`, `replicate`, `proposed_condition`, `included`, `reason`, `status` |
| `qc_similarity_evidence` | Mean similarity to samples within and outside the same condition, with no exclusion or pooling thresholds | `sample`, `condition`, `within_score`, `between_score`, `n_within`, `n_between` |
| `matrix_balance_status` | Genome-wide or chromosome-level cooler balancing convergence and variance, with null when iteration count is unavailable | `sample`, `condition`, `weight`, `chrom`, `converged`, `variance`, `n_iterations` |
| `decay_curve` | Contact decay curve by sample, Region, and distance | `sample`, `condition`, `region`, `distance_bp`, `n_total`, `n_valid`, `raw_sum`, `balanced_sum`, `raw_mean`, `balanced_mean`, `cis_total`, `probability` |
| `saddle_cells` | Per-sample saddle Bin group cells with totals, counts, and means | `sample`, `condition`, `group_i`, `group_j`, `sum`, `count`, `mean` |
| `compartment_metrics` | Long-form A/B compartments metrics by sample and condition | `sample`, `condition`, `metric`, `value` |
| `compartment_pairs` | Pairwise compartment correlation, label difference, and valid Bin count | `sample_a`, `condition_a`, `sample_b`, `condition_b`, `r`, `label_difference`, `n_valid` |
| `compartment_bins` | Control condition and comparison PC1 and difference per Bin | `chrom`, `start`, `end`, `reference_condition`, `condition`, `reference_pc1`, `pc1`, `delta` |
| `compartment_segments` | Compartment switching segments, direction, and Bin counts | `chrom`, `start`, `end`, `reference_condition`, `condition`, `direction`, `n_bins` |
| `feature_values` | Metrics and valid support counts by feature and sample, used by Recovery and Loop operators | `set_id`, `feature_id`, `sample`, `condition`, `replicate`, `region_id`, `common_support_id`, `metric`, `value`, `n_valid`, `n_total` |
| `feature_support` | Eligibility, valid support count, and edge truncation by feature and sample | `set_id`, `feature_id`, `sample`, `condition`, `replicate`, `region_id`, `common_support_id`, `eligible`, `n_valid`, `n_total`, `edge_truncated` |
| `pileup_cells` | Pileup totals, valid counts, and means by sample and offset | `set_id`, `sample`, `offset_x`, `offset_y`, `value_sum`, `n_valid`, `value_mean` |
| `interval_relation_table` | All interval pairs and unmatched left-side features, with IDs corresponding to input row positions | `left_set_id`, `left_id`, `right_set_id`, `right_id`, `relation`, `overlap_bp`, `distance_bp`, `support_count`, `annotation_value` |
| `feature_summary_table` | Long-form feature Number, Length, coverage, and relationship proportions | `set_id`, `sample_id`, `group_id`, `region_id`, `metric`, `value`, `numerator`, `denominator`, `n_features` |
| `feature_histogram` | Feature histogram with explicit logarithmic length Bins | `set_id`, `group_id`, `metric`, `lower`, `upper`, `count`, `density` |
| `depth_draw_table` | Raw contact draw counts, with random seeds distinct from biological Replicates | `source_matrix_id`, `output_matrix_id`, `sample_id`, `region_id`, `source_contacts`, `requested_contacts`, `realized_contacts`, `sampling_scope`, `seed`, `exact` |
| `domain_set` | Insulation domains called explicitly between adjacent boundaries, with method and hierarchy fields, distinct from imported original TAD intervals | `set_id`, `feature_id`, `chrom`, `start`, `end`, `score`, `parent_id`, `level`, `method_id`, `region` |
| `sample_metric_table` | Per-sample metrics with differences, relative Changes, and log2 ratios versus paired controls | `sample`, `condition`, `metric`, `value`, `paired_control`, `paired_value`, `difference_vs_paired`, `relative_change_vs_paired`, `log2_ratio_vs_paired` |
| `condition_contrast` | Per-condition metrics contrasted with the Control condition, including position relative to the reference range | `condition`, `metric`, `value`, `n`, `comparison`, `reference_value`, `difference`, `relative_change`, `log2_ratio`, `reference_min`, `reference_max`, `reference_range_basis`, `reference_range_position`, `reference_range_reason` |
| `ordered_metrics` | Metric values by condition position and changes between adjacent positions | `metric`, `condition`, `position`, `value`, `change_from_previous` |
| `metric_directions` | Directions of Change and number of positions for metrics across ordered conditions | `metric`, `direction`, `n_positions` |
| `decay_sample_bins` | Contact probability by sample and log-distance Bin | `sample`, `logbin`, `low_bp`, `high_bp`, `probability` |
| `decay_condition_bins` | Contact probability by condition and log-distance Bin, with reference comparison | `condition`, `logbin`, `low_bp`, `high_bp`, `probability`, `reference_value`, `reference_min`, `reference_max`, `relative_change`, `log2_ratio` |

TAD endpoints are `boundary_set` and original TAD intervals are `tad_set`. They are distinct types. Nonempty `coordinate_columns` declares coordinate columns, which the engine reads to check output registration. [`engine/data-and-workspace.md`](data-and-workspace.md), "An identity record"
