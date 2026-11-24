---
title: Tests and environment
status: current
source: "tests/core/; tests/e2e/; scripts/test/tier.sh; src/hicagent/library/load.py (query_status); environment.yml; environment.lock.txt; CONFIG.md"
---

# Tests, template status, and environment

Read this when running tests, looking for the test of a behaviour, reading a template's status, or setting up the
environment. How to run the tiers is in [TESTING.md](../TESTING.md).

## Tests

Two tiers, by directory:

- **core** (`tests/core/`): behaviour tests on synthetic data. It blocks every commit.
- **e2e** (`tests/e2e/`): one shipped question end to end through the MCP server with the default image runner, on
  demand.

Run them with `scripts/test/tier.sh core` and `scripts/test/tier.sh e2e`. Tests that need real data are not in this
repository.

Where to look for a behaviour (all under `tests/core/engine/` unless noted):

| Behaviour | Tests |
| --- | --- |
| Checks: traps, twins, following hints, unchecked results when facts are missing | `test_check_framework.py`, with cases in each check's own `tests/cases.yaml` |
| Compilation: expansion, types and counts, parameter defaults, includes and fragments, all problems at once | `test_compile_rules.py`, `test_parameter_checks.py`, `test_includes_and_fragments.py`, `test_plan_stops.py`, `test_plan_time_failures.py` |
| Measure parameters: levels, variants, id parts, whole bins | `test_measure_schema.py`, `test_optional_control.py` |
| Execution, reuse, `for_each`, failures, declared cores | `test_reuse.py`, `test_for_each.py`, `test_failures.py`, `test_materialization.py`, `test_declared_cores.py` |
| Operators: methods, script entries, containers, the pipeline contract | `test_operator_methods.py`, `test_script_entries.py`, `test_container_steps.py`, `test_pipeline_contract.py` |
| `.hic` input: format choice, conversion, sample facts, one compartment recipe for both formats | `test_matrix_format_choice.py`, `test_compartment_one_recipe.py`, `test_one_recipe_per_format_lint.py`, `test_hic_default.py`, `test_hic_conversion.py`, `test_hic_library_facts.py` |
| Discovery, delivery, saving, reply paths, the MCP surface | `test_discovery_flow.py`, `test_find_page.py`, `test_find_questions.py`, `test_find_names.py`, `test_delivery.py`, `test_declared_deliveries.py`, `test_saved_flows.py`, `test_reply_paths.py`, `test_mcp_subprocess.py` |
| External sets and input checks | `test_external_sets.py`, `test_input_checks.py` |
| The shipped library (one file per analysis family) | `tests/core/library/` |

## Template status

Every reply names the template's status (`query.status`). It is computed, never written by hand
(`Library.query_status`):

| Status | When |
| --- | --- |
| `reviewed` | The template's `review.yaml` records a passing review of exactly this version. No shipped template carries one yet. |
| `shipped` | The template comes with an enabled asset set. |
| `ran` | A workspace's own template (a saved flow or one added by hand) whose current version has completed a run. |
| `candidate` | A workspace's own template that has not run at this version. |

Changing a template, an operator or a script it uses changes its version, so an earlier review or run no longer
applies to it.

What "checked" means for the shipped library: each measure that declares its parameters carries at least one golden
reference, a direct run of the standard tool whose outputs the measure must reproduce ([measure
parameters](measure-parameters.md#golden-references)). The golden tests need the reference inputs, so a public
install skips them.

## Environment

- Python 3.12. `environment.yml` gives the packages (the latest solve); `environment.lock.txt` gives the exact tested
  set (`conda create -n hicagent --file environment.lock.txt`). Key pins: cooler 0.9.3, cooltools 0.7.0,
  `numpy<2.1`. Every receipt records the hash of `environment.lock.txt`.
- An asset set's own `environment.yml` lists what its operators need; the loader does not install it.
- By default every Python step runs in the registered worker image, not in this environment (`runner: image`; see
  `CONFIG.md` in the repository root).
- The engine reads `HICAGENT_WORKSPACES` and `HICAGENT_SCRATCH`. `HICAGENT_MAX_PROCS` sets the core budget,
  which defaults to the CPU count minus four, with a minimum of one. `HICAGENT_MAX_JOBS` sets the maximum number
  of concurrent jobs per run and defaults to half the core budget, rounded down, with a minimum of one.
  Set `HICAGENT_MEMORY_ADMISSION=1` to use memory estimates for admission and refuse declared peaks above the
  memory limit. By default the scheduler admits jobs by their available cores and job slots. See also `CONFIG.md`.
