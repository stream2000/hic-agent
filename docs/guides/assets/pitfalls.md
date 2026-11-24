---
title: Pitfalls and what guards them
status: current
source: "development notes (not public), checked against assets/checks, assets/tools/render.py, src/hicagent/compiler.py and tests/core, bench/tests"
---

# Pitfalls and what guards them

Each row is a mistake that was made while writing or testing assets, one line on why it goes wrong, and what guards against it now. A guard is one of:

- a **library check** in `assets/sets/core/checks/` (named, and attached as described in [Checks](checks.md));
- a **compile-time check** in the engine, which refuses the call before anything runs;
- a **generated-text rule** or `render.py --check` rule;
- a **test** (a file under `tests/core/` unless stated; [Testing](../../TESTING.md));
- **review**, where the judgment needs a person; the [checklist](checklist.md) says what to look at;
- **no check yet**, where the pitfall could become a check and has not.

Pitfalls about the engine's interaction interface and about running the evaluation are not listed here.

When a workspace operator changes only in YAML, the new revision still needs its own module root.
A module reused by implementation bytes alone can read sibling data from the wrong bundle.
The test `test_registered_library_revisions_resolve_their_own_tool_data` in
`tests/core/engine/test_pipeline_contract.py` checks that each revision reads its own data.

## Before adding a pitfall

Ask first: can it become a check (a test, a compile-time or run-time check, or a release gate)?

- **Yes, and now:** make the check and add a row naming it. Do not add a line to the checklist.
- **Yes, but not now:** add a row marked "no check yet", and a line in the matching checklist so that a person does it until the check exists.
- **No, it needs judgment:** add a row marked "review" and a line in the checklist, and say why it cannot be a check.

When a check is made later, change the row to name it and remove the checklist line. A checklist has at most nine items; past that, merge items or turn one into a check. The long account of a pitfall does not go in this repository.

## Writing assets

| Pitfall | Guard |
| --- | --- |
| Sample names, condition names or assemblies are written into an operator, fragment, measure or delivery code, so it works for one dataset only | Compilation reports `literal_warnings` for string literals in script steps that equal a registered name (warning only; `src/hicagent/literal_hint.py`, `engine/test_saved_flows.py`); group names resolve through registered aliases (`engine/test_registry_data.py`). No check yet that `assets/` contains no registered names |
| A workspace measure keeps a defining run's input object and cannot take another selection | Its recipe stores measure bindings and typed caller slots. Reopening the workspace and recomputing from the recipe is exercised by `engine/test_candidate_replay.py` |
| Resolution, window, view or chromosomes are fixed, so the asset does not compile for another species or assembly | Assembly and arm tables are checked at compile time (`engine/test_input_checks.py`, `engine/test_assembly_probe.py`). No check yet that each template compiles against a second assembly |
| Evaluation conclusion identifiers, stage directories or delivery formats end up in assets | No check yet; review (checklist, writing assets item 1) |
| A default's basis names one question, run or dataset, so the default is one case's choice | No check yet; review of each parameter's `basis` |
| An asset exists only because one evaluation needed it | Review (checklist, writing assets item 9) |
| A variant block lists `measures:` without `group:`, or lists a measure outside its group, so its value silently goes nowhere | Refused at library load (`measure_schema.variant_problems`; `engine/test_measure_schema.py`) |
| Method or parameter text states a literal that the run did not use | The delivery's methods, parameters and step list are generated from the receipt (`src/hicagent/delivery_summary.py`; no test now) |
| Dataset registration holds a grouping or exclusion made for one question | No check yet; the registration holds experimental facts only and groupings are call parameters |
| A delivered table renames columns inside an operator, so another operator cannot join on them | No check yet; each `rename` or `columns=` in a delivery operator is explained in review |
| Promotion keeps one slice of a request, or stores a whole single-request workflow as one block | Promotion verifies that every coverage item names existing steps and outputs of the promoted query (`engine/test_promotion.py`); whether the coverage is complete is review ([Promotion](promotion.md)) |
| An object ID stored in a table is used by a later step as a join key, and no longer matches after reuse | No check yet; join on coordinates and sample facts ([authoring standard](authoring-standard.md)) |
| The parameter table shows the value passed in, not the value used | Operators report `effective_params` and `unused_params`; the executor puts both in the receipt. No check yet that every operator that substitutes a value reports it |
| A step expanded per item has another slot bound to the same input and sees only the current item | Compile-time error "slot gets only the current for_each item" (`src/hicagent/compiler.py`; no test now) |
| A table registered under `delivers:` is not produced, so the card and later steps quietly lack it | The delivery step checks each enabled `delivers:` entry and the receipt records `delivered_tables` as `missing` with the reason (`src/hicagent/delivers.py`, `engine/test_declared_deliveries.py`) |
| A template declares a parameter that no step reads, but the reply lists it as a used value | Static check over the library (`src/hicagent/param_use.py`, `engine/test_parameter_checks.py`); the receipt records `unused_params`; `render.py` drops such parameters from generated queries |
| Declared control pairs are silently dropped by the filter that selects the main control | `library/test_loop_tables.py` (declared pairs use other conditions and report missing mates) |
| An external normalization has no `ignore_diags`, so expected or E1 raises KeyError | The standard analysis mask is used and the card states its source (`library/test_library_composition.py`) |
| A role a published workflow assigns (which samples are the comparison side, the reference map, the interval units) is typed by hand at call time and not stored in the asset | The question stores `standard_roles` and the vocabulary stores `group_classes` (`engine/test_registry_sides.py`) |
| A standard role of a published workflow needs a fact the registration lacks (which perturbation a sample belongs to), and the code guesses it from sample names | The registered field `perturbation_target` with its evidence is the only source; the engine never reads names (`src/hicagent/targets.py`, a real-data test in the private integration repository) |

## Operators and computation

| Pitfall | Guard |
| --- | --- |
| pandas 3 is incompatible with cooltools 0.7.0 | `environment.yml` pins pandas 2.3.3, with the reason in the comment |
| A default chosen by the data picks other positions (registered boundary calls when every sample has them, calls made here otherwise, calls made here whenever same depth runs), and two results with the same id are not one recipe | The measure names the choice under `id_parts:`; the engine resolves it after the depth plan and writes the kind into the canonical id and the receipt row; the load refuses a case list that leaves a value without a kind or names a parameter nothing reads (`engine/test_measure_schema.py`). A new data-dependent source needs the declaration |
| A swept parameter that the run's source makes irrelevant (the window with an external domain set) fans out anyway: the same computation twice, and a result that names a parameter that did not shape it | The parameter entry says `applies_with: {<id part>: [<kinds>]}`; the compiler runs the sweep once and the id and `how.params` drop it; the load refuses an undeclared id part or an unreachable kind (`engine/test_measure_schema.py`). With another measure still sweeping it, the measure's own switch is off in the later copies and its steps run once (`test_in_a_mixed_call_the_external_pileup_runs_once_while_the_window_measure_still_sweeps`) |
| A measure carries a qualifier that does not shape its number (a window on a count of the dataset's annotation files, or on Arrowhead calls), so the run gives one id per value over one and the same number | Review (checklist, writing assets item 2): read the operator code for each qualifier. No static check: a qualifier can shape the number through the group fragment's upstream steps (boundary_count_change reads the window through boundary-family's calls), so "no fragment of the measure reads it" is no proof |
| A group fragment includes a fragment that reads a switch but does not declare it, so the template's value never reaches the step: the step always takes its own default, and an id part keyed on the switch names a kind that cannot occur (the domain family never read the registered domain ends) | Refused at library load (`measure_schema._group_not_passing`; `engine/test_measure_schema.py::test_an_id_part_switch_the_group_fragment_does_not_pass_down_does_not_load`). Only for switches an id part names; a parameter no id part names is not checked |
| A length in base pairs (an insulation window, a pileup flank) is not a whole number of bins at the chosen resolution, and the tool raises inside the operator at run time | The measure's parameter entry says `multiple_of: bin_size`; the compiler refuses a resolved value that is not a positive whole number of bins at `params.<name>`, with the two nearest valid values, and never rounds (`engine/test_measure_schema.py`). A new length parameter needs the declaration: decide it from the tool's raising line |
| Balancing weights are missing, do not converge, or their settings are unclear | `max_iters` has a stated default and basis; balancing settings and convergence are recorded on the object; `rebalance_like` checks that a rebalanced column follows the original's recorded parameters; a whole-genome balance stored as NaN (cooler `store_nan`: converged false, finite attributes, no finite weight) is refused at compile with the usable bin sizes (`dataset.nan_weight_layers`, `engine/test_registry_data.py`) unless the call names the sample in `rebalance_samples`, which rebalances it in the run and says so (`engine/test_hic_conversion.py`), and `eigs_cis` / `call_boundaries` refuse a map or track with nothing finite, by name, instead of failing inside cooltools or writing a NaN cutoff (`library/test_compartment.py`, `library/test_boundary_insulation.py`) |
| A Juicer normalization vector (KR, VC, VC_SQRT, SCALE) copied into a cooler is read the wrong way round: cooler marks the first three divisive and cooltools refuses them, SCALE is flagged by nothing and is taken as multiplicative | Compile-time refusal of a `weight` parameter that names one of them or whose column carries `divisive_weights` (`src/hicagent/conversion.py`, `engine/test_hic_conversion.py`); `hic_to_cooler` drops every Juicer column and fails when the .hic lists KR and `juicer_kr_mult` (its reciprocal) was not written |
| An all-missing column or an empty set is handled silently wrong | An empty chromosome list means "all" everywhere; empty inputs return empty tables with headers; a missing value is never printed as 0 (`engine/test_empty_and_missing_data.py`) |
| Inputs at different resolutions are combined | `bins_consistent`, attached through the types' `combine_checks` |
| The assembly is not checked until run time, and the run fails late or goes wrong | Chromosomes and arm tables are checked at compile time; `region` and `locus` parameters are resolved at compile time with the same checks as `chroms`; ends past a chromosome end stop at compile time (`engine/test_parameter_checks.py`, `engine/test_input_checks.py`) |
| The last digits of an eigenvector change between runs, so downstream reuse keys change | `eigs_cis` seeds the generator with its `seed` parameter |
| A declared dependency is missing in the run environment | `scripts/test/tier.sh` checks the environment before running |
| Rebalancing on a chromosome subset and using the file's genome-wide weights are different methods and get mixed | Review (checklist, engine item 4) |
| A delivered table's definition changes and old numbers are shown beside new ones | Review (checklist, engine item 3) |
| A program in the image exits 0 without writing its result, or its Java heap runs out and it writes part of it | A container step declares measured memory (`container.memory`), the engine enforces the memory budget when `HICAGENT_MEMORY_ADMISSION=1`, and a log containing `OutOfMemoryError` fails the step (`test_container_steps.py`, `assets/sets/core/operators/_juicer.py`) |
| Equal-depth matrices fail to balance and the whole run fails | `rebalance_matrix` balances cis-drawn matrices per chromosome; a map that cannot be balanced raises `DataUnavailable` and stops only the branch that depends on it (`library/test_matrix_draws.py`) |
| Chromosome names are spelled differently on two sides (`chr9` and `9`) and lookups quietly find nothing | Every lookup by chromosome name raises, naming both spellings, when the two sides share no name or the name exists only in another spelling (`reference_spelling`, `require_shared_chroms` in `assets/sets/core/operators/_common.py`; `engine/test_chromosome_spelling.py`) |
| Loops called anew on shallow data at a fine resolution give a handful per sample, so every loop quantity is not evaluable | Not guarded in this release: no plan-time estimate of the yield exists (`call_loops`, `assets/sets/core/operators/call_loops.py`); a loop measure on too few loops reports it as not evaluable |
| A pooled or derived map takes part in a vote or reference mean together with the samples that make it up | Pointers keep `members`, `source_samples` and `pooled`; operators refuse an aggregate as a biological member and name `exclude_samples` (`assets/sets/lab/operators/_sample_lineage.py`; `library/test_boundary_multifactor.py`, `library/test_compartment_domains.py`, `library/test_reference_drf.py`) |
| Missing weight rows over implicitly zero pixels change the normalizing mean of an insulation score | Missing weights are propagated over the exact crossing rectangle before the chromosome mean (`library/test_boundary_multifactor.py`) |
| An operator reads a map through a slot whose `reads_facts` lacks a fact its callee reads, and fails deep into the run | `library/test_loop_measured.py` states that declaration for the loop background operators. No general check yet |
| An anchor-peak split puts every loop in "no peak", because a registered peak set declared as an external annotation has no condition and the filter keeps nothing | An unconditioned peak set is read as an annotation for every condition; the first screen reports peak counts and warns on an empty or full group (`assets/sets/core/operators/right_choice.py`, `assets/sets/core/tools/peak_support.py`, `library/test_loop_tables.py`, `library/test_boundary_multifactor.py`) |
| A registered loop list mixes resolutions in different proportions per sample, and the proportion difference reads as a change in loops | `loop_pair_retention` delivers a per-sample per-resolution table; the first screen compares the proportions with the replicate difference (`assets/sets/core/tools/resolution_mix.py`, `library/test_loop_tables.py`) |
| `chroms` is narrower than the registered inputs and nothing says so, so features on the left-out chromosomes come out ambiguous | At compile time each `chroms` parameter is compared with the chromosomes of the registered input sets and the difference is listed (`src/hicagent/chrom_scope.py`, `engine/test_input_checks.py`) |
| coolpup pileups with a seed are not reproducible when run on two or more processes | Pileup runs are made reproducible for any process count (`library/test_pileup.py`) |
| One chromosome default does not suit every published product (one includes chrX, another leaves it out) | Each question sets its own default with the source stated (`engine/test_composing.py`) |
| An operator reads only cooler but the registered map is a Juicer dense matrix or `.hic`, so the run fails after earlier steps finish | Compile-time check against the operator's `matrix_formats`: "matrix format the operator does not read" (no test now) |
| An operator gains a second implementation (`methods:`) and every reuse key of the implementation it already had moves, so finished results are recomputed | The default method hashes exactly the fields an operator without methods hashes, and `method` at its default is out of the key (`engine/test_operator_methods.py`; the guard in `impl/graduation/cleanup/guard/` shows the shipped keys unchanged) |
| An operator hands `ctx.nproc` to every call of a library inside a loop, and the library builds a new process pool per call (cooltools 0.7.0 `pileup`: one `multiprocess.Pool` per call, spawn children that import the library again), so the step takes 10× longer on more cores | The declared count: a serial operator declares `execution: {cores: 1}`, the scheduler gives each of its jobs at most that many and the rest goes to other steps, and the load refuses a value that is not `all` or a positive integer (`engine/test_declared_cores.py`, `engine/test_pipeline_contract.py`). A load check cannot see per-call pools in the code, so the declaration is the check; see [Operators](operators.md), "Cores" |
| Scratch on tmpfs (cornet's labrun workdir under `/run/user`) is charged to the run's memory cgroup, so an operator that stages large intermediates up front, or finished jobs' scratch kept for the whole run, pushes one job over the MemoryMax (Q04 r1 OOM at 128 GiB: an 83 GiB DRF job plus 51–78 GiB of dense files) | Operators stage one chromosome at a time and drop it (`reference_drf_custardpy`, `custard_insulation`); the executor removes a completed job's scratch once its outputs are stored and the run's scratch at its end (`engine/test_failures.py`, `library/test_reference_drf.py`). No check yet for other operators: the memory.stat `shmem` share next to memory.peak in the run's peak record is the check once recorded (survey of operators: `replicate_genomedisco`, lab `compartment_domain_pileup`) |
| A run is killed well below its MemoryMax: labrun gives each unit `ManagedOOMMemoryPressureLimit=40%`, and as a slowly growing working set nears the cap, reclaim stalls push memory pressure past 40 % first (Q02 r2 on guitar: oomd kill at 71 GiB of 128 GiB, about 55 %) | No check: a recorded fact (HOSTS pitfall 12). Size a step's peak against about half the run's MemoryMax, and fix steps whose memory grows with their input (streaming accumulation) rather than raising the cap |

## Checks, cards and verdicts

| Pitfall | Guard |
| --- | --- |
| A check is attached to a path the main run never takes | Review (checklist, writing assets item 7); [Checks](checks.md) |
| A check that errors is treated as a failed check | An exception or an empty result is "unchecked" and never stops a run (`engine/test_check_framework.py`) |
| A card states a number without saying how clear it is; a margin of 0.00015 over the noise is reported as "stronger" | One rule grades every replicate-variation verdict as clear, marginal or not clear against the range of within-condition replicate pairs (`assets/sets/core/measures/replicate_rule.yaml`; no test now) |
| A check that passes for every input is read as evidence: a merge check says "can merge" when all samples share one condition label | With one condition or no labels the result is not evaluable (`replicate_merge_check`; no test now). When writing a check, ask whether it can fail on wrong input |
| Every check passes although the input is wrong: labels swapped between replicates, peaks from another assembly | The merge check tries two-sample swaps and three-sample rotations and says "possible label swap" when one separates the conditions; a reading that should be enriched (CTCF peaks at boundaries) that shows nothing says "against expectation, check coordinates and assembly" (`assets/sets/core/measures/boundary_peak_fraction.yaml`, `engine/test_input_checks.py`) |
| The same data reads differently with different call parameters: one depth draw says "clear", three say "seeds disagree" | With one same-depth seed the card says "on one depth draw"; a label swap is only proposed when the gap exceeds the spread of replicate pairs (`assets/sets/core/tools/cards.py`; no test now) |
| A first eigenvector follows an arm difference while another candidate follows the orientation track more closely | The default compartment call selects the largest absolute Spearman correlation and the orientation table reports the original rank. The compartment behavior test exercises a synthetic arm difference. |
| The two depth branches give opposite verdicts and the card still says "clear" | Opposite verdicts make the item "unavailable" on the card (no test now) |

## Judging

| Pitfall | Guard |
| --- | --- |
| The measurement the judge makes is itself broken | Judge self-tests with tolerances, refusals, variation and a true reference (`bench/tests/test_judge_pc1.py`, `test_judge_boundary.py`, `test_judge_chain.py`) |
| A correct result with different parameter choices is marked wrong | Review: the allowed metrics for each conclusion are registered before reading any result, and a different parameter choice is a separate column |
| The reference answer and the operator share one assumption | Review (checklist, writing assets item 6): compare with the original script and with the reference |
| A check translates the call's parameters for the agent | Review: the parameters of an ideal-path check are copied from the request |
| An ideal-path check is applied to a flow whose parameter names are specific | Review: use it only for stored flows with generic parameter names (`bench/harness/ideal_path.py`) |
