---
title: Checks
status: current
source: "docs/engine/checks.md:1-80 (freeze); shipped-check table and example re-derived from assets/checks and assets/operators"
---

# Checks

Read this when writing or changing checks, their placement, or their outcomes. Code and asset paths are relative to the repository root. Why checks behave this way is in [design/checks.md](../design/checks.md); how to write one is in [guides/assets/checks.md](../guides/assets/checks.md); the [reference index](index.md) says when to read which page.

## Check manifest

```yaml
# assets/checks/expected_matches/check.yaml
format: 1
kind: check
name: expected_matches
title: 'Expected table matches the consuming matrix'
requires: 'Expected table matches the consuming matrix'
reads:                         # Facts to read. Missing facts mean unchecked.
- {fact: source_matrix, of: expected}
- {fact: weight_column, of: expected}
- {fact: view, of: expected}
- {fact: ignore_diags, of: expected}
- {fact: weights, of: matrix}
- {param: weight}
- {param: view}
unit: expected × field         # Unit of judgment
hint: 'Remove {expected} and rerun'
tests: {trap: tests/cases.yaml, twins: [tests/cases.yaml], hint_replay: tests/cases.yaml}
```

The judging function returns results per unit.

```python
@dataclass
class Verdict:
    unit: str                  # For example "treat_rep2 × chr4", or an object ID
    result: str                # "pass", "mismatch", or "unchecked"
    measured: Any = None       # What was measured
    required: str = ""         # Requirement in one sentence
    reason: str = ""           # Reason it was unchecked

def judge(facts: FactView, params: Mapping[str, Any]) -> list[Verdict]: ...
```

- Checks read facts from identity records without reading data files. `FactView` provides all facts for each input object in `on` with provenance. `params` combines this run's template parameters and the step parameters.
- Optional `if_accepted` gives a single sentence on implications for conclusions when `accept` allows the check. It appears at the top of the response (see "Run outcomes"). It is excluded from the check version.
- `hint` is a one-sentence template that tells callers how to change the call and rerun. Operator parameter and input names in braces (`{expected}` above) are replaced at compilation by template names based on the step's `params` and `in`. If the check is attached at multiple places with different bindings, for example `after: true` on outputs, write template parameter names directly without braces (`pc1_orientation`).

## Result of one check

The engine summarizes per-unit results into a single check result.

| Situation | Result |
| --- | --- |
| Any unit has a measured mismatch | Mismatch |
| No mismatch and at least one unit passes | Pass. Note unchecked units on the same line and record `some_unchecked` on the outputs |
| All units unchecked, empty list returned, or judging function raises | Unchecked with reason (exception summary only) |

The return gives one line per check with counts of passing, mismatched, and unchecked units. For mismatches it includes the measured value and requirement for the first mismatching unit.

Run outcomes follow.

- A mismatch outside `accept` prevents startup with status `needs_input` when found in compilation. During computation it stops at the check with status `stopped`, skips later steps, and retains already registered outputs. Both return the measurement, requirement, and hint.
- A mismatching check in `accept` continues normally. The receipt marks the check `accepted`, and outputs record `some_accepted`. The top of the answer has `Read this first`, before the index at the same level as the doubtful-label line on cards, or directly after the status in replies without cards. For each check, state what was accepted, affected units, measurements, and implications for the conclusion. Take implications from the check manifest's `if_accepted` or say "these units do not meet its requirements" when absent. The executor records units and values in the receipt row's `accepted_detail` (`hicagent.checks.accepted_detail`). The answer gives one line per check (`accepted_lines` combines units across placements and jobs). This applies to every check.
- Dataset registration `defaults.accept: [check name]` forms a Union with caller `accept`. Only Dataset registration has default acceptance, with no library-wide defaults. Unknown names still raise `unknown check`. Accepted checks still run. Mismatches do not stop and are marked `accepted` as above. The receipt's `default_accept` gives `{check name: source}` excluding checks explicitly accepted by the caller. `accepted_detail` includes `default_from`. The top `Read this first` line says "accepted by default, by the dataset registry (defaults.accept), not by this call." The plan says "Checks accepted by default." `call.accept` in the receipt still records only caller-supplied checks.
- An unchecked result continues normally, with the reason in the receipt and `some_unchecked` on outputs.

**Checks require a basis for thresholds.** If a judgment would depend on a threshold with no basis, have the operator return the measurement as a statistic and include it in Run via the operator registration's `report`.

**Hints must be actionable.** Check `tests/cases.yaml` includes trap inputs, twin inputs, and inputs modified per the hint. The trap must mismatch and give the registered hint. The twins and modified inputs must pass. Missing all facts must give unchecked (`tests/core/engine/test_check_framework.py`).

## Checks in the asset library

The shipped library has these checks (`assets/sets/core/checks/`). Placement names the operators that declare them (`assets/operators/*.yaml`, `checks:`) or the type catalogue (`types/`, `combine_checks:`).

| Check | What it judges | Unit | Hint on mismatch | Placement |
| --- | --- | --- | --- | --- |
| `reference_consistent` | Shared chromosome lengths agree across all inputs | Input × chromosome | Use inputs from the same assembly | Type catalogue |
| `bins_consistent` | Inputs share the same resolution | Input | Set `bin_size` to a shared resolution. For steps deliberately combining resolutions, disable with `combine_checks: []` | Type catalogue |
| `pc1_orientation` | Reports Spearman ρ with GC or gene density, the chosen axis, and the region with weakest absolute ρ. For computed tracks the check keeps all available regions, including when another eigenvector correlates more strongly. Supplied PC1 tracks use the sign rule. | Track × region | For a supplied track, use PC1 positively oriented to GC or remove it to compute the axis from the map | `compartment_call` and `compartment_external_track` (`after: true` checks each track after production), `reference_drf_profiles` |
| `expected_matches` | Expected table comes from the matrix used and has matching weights, view, and `ignore_diags` | Expected table × field | Remove the supplied Expected table and let the template compute it | `saddle` |
| `loop_expected_matches` | Expected table used for Loop calling matches matrix | Expected table × field | Same as above | `call_loops` |
| `depth_draw_thinned` | Across all jobs of a downsampling step, at least one sample and region has an effective target depth lower than its source | All jobs in one downsampling step | Bind all selected samples as the reference using another input with the same selection, or supply a shallower target | `downsample_matrix` (`after: step`) |
| `depth_draw_common_target` | Jobs use the same set of reference matrices. When references are the samples being thinned, each region's effective target matches the shallowest source depth | Job, job × region | Bind the whole reference set to each job without per-sample binding | `downsample_matrix` (`after: step`) |
| `shared_cutoff_used` | With a shared cutoff, boundary calls use that threshold | Sample's boundary set | The call is wired correctly. Report the implementation issue to the asset maintainer | `call_boundaries` (`after: true`, only if `cutoff` is wired) |
| `rebalance_like` | Rebalancing mad_max, ignore_diags, min_nnz, min_count, and tol equal the like matrix's registered values | Matrix × parameter | The call has like wired. Report the implementation issue to the asset maintainer | `rebalance_matrix` (`after: true`, only if `like` is wired) |

A check module may also export `summary(verdicts)` and return a short string.
The receipt appends it to the check line. The run README includes passing checks
that provide a summary.
