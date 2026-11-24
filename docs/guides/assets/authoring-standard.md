---
title: Authoring standard for assets and engine changes
status: current
source: "docs/ENGINE.md:82-103 (freeze); vocabulary/; types/; assets/operators/_common.py; assets/tools/render.py"
---

# Authoring standard for assets and engine changes

This page is the standard way to write an asset and the rules to keep when changing the engine. It states the rule and the reason; the field-level detail is in the [reference pages](../../reference/index.md), and the [checklist](checklist.md) condenses it for a review.

The aim is that one request is matched once, needs only parameter changes, and runs. That fails when an asset is a one-off block: fixed role slots, a fixed number of replicates, fixed windows and a delivery script written for one question. Such a block cannot be matched by another phrasing, recomputes a lot when one parameter changes, and produces tables that cannot be compared with another run. The library therefore has two layers of reusable assets: small standard operators and thin question templates built from them. How the layers fit is on the [overview page](index.md).

## Rules for every asset

- **No user data in the library.** Sample names, condition names, assembly names, resolutions, and the numbering of an evaluation's conclusions are not written into operators, fragments, measures, queries or delivery code. Replacing every group name with a made-up one must leave the results identical. The compiler reports `literal_warnings` for sample or condition names that appear as string literals in a script step; treat each as a bug.
- **Every default has a basis.** A parameter default is a library default, a literature or tool convention, or "taken from the dataset registration". Say which, in `basis`. If no basis can be stated, give no default and let the caller supply the value. A default must not name one question, one run or one dataset.
- **Numerical choices are parameters.** Resolution, window, threshold, view and chromosomes are typed parameters whose defaults come from the dataset and the assembly. A template must compile against a second assembly without edits. Choices that change the method (threshold rule, window, resolution) are marked `tunable: true`.
- **Only registered types.** Inputs and outputs of operators and script steps use names from `types/`. A table type has fixed columns; the same type has the same columns whichever operator produced it, and column names never contain a sample or condition name (samples and conditions are rows).
- **One name per concept.** The same concept has the same parameter name and meaning across the library (`window`, `threshold`, `support_fraction`, `noise_quantile`, `match_tolerance_bins`, `reference_condition`, `bin_size`, `chroms`). Look in `vocabulary/` before naming a parameter; a new name is a new vocabulary concept first.
- **Tables are joined by coordinates and sample facts.** Object IDs stored in a table are provenance only and are never join keys.
- **Report what was used.** If an operator replaces a value you gave, or ignores a parameter in some mode, it returns `effective_params` or `unused_params` in its stats so that the delivered parameter table shows the real values.

## Operators

1. **One operator makes one decision.** Split an analysis into computing a quantity and judging it. An operator that computes a quantity takes no judgment parameter; an operator that judges does not recompute. Everything that depends on a threshold, tolerance or quantile belongs to the judging step. Then changing a threshold reuses every computed quantity. For example, the insulation operator takes no threshold; only the boundary-calling step does, so changing the threshold reruns calling and nothing upstream.
2. **Group by facts, not by position.** Read which condition and replicate a sample belongs to from its `sample`, `condition` and `replicate` facts (declared in `reads_facts`). Do not add role slots such as "reference samples" and "treated samples" to an operator, and do not assume exactly two replicates or three conditions. If a method needs a minimum (a noise ruler needs two control replicates), the operator reports what is missing.
3. **Shared rules live in one function.** If two operators must agree on a definition (which insulation bins count as evaluable), put it in `_common.py` or another shared module and call it from both. An operator's version covers the part of a shared module that its implementation reaches (the functions and constants it uses, followed through their own imports), not the whole file; a shared function nobody of an operator's code calls does not move that operator's version.
4. **The operator does not know the question.** No conclusion identifiers, delivery formats, role names or condition names from one paper.
5. **Answer tables go under `result/<operator>/…`.** Intermediate objects (matrices, tracks, position sets) do not.
6. **Reuse before writing.** Call a library or an existing operator's function where you can, and register `reference:` with what is the same and what differs. Details, including the rule for Juicer `.hic` maps and calling published scripts in a container, are in [Writing operators](operators.md).
7. **The interface is narrow.** An operator reads its inputs, writes only into `ctx.staging`, and reports statistics. It does not read or write identity records and does not know the workspace exists ([Operators reference](../../reference/operators.md)).

## Measures and questions

- **A measure carries what makes it the same quantity.** If the quantity stops being the same thing without a condition (equal depth, which regions are dropped, the normalization, the resolution), write that condition in the measure with its source, not only in one template's step list. A template refactor then cannot lose it. Method choices that you tune within one method (windows, thresholds) stay parameters; derive a new measure only when changing a parameter makes the result incomparable with the old one, and say why.
- **The default way of an existing measure is the floor.** When redefining a measure, first reproduce what the existing default computes: the quantity, the reference, the default parameters. Without literature or measured evidence against it, keep it as the primary readout and add new readouts beside it, not in place of it.
- **Cite the method, not a script.** The source of a measure is a paper or a tool (cooltools, HiCRep, Juicer, CustardPy), never a script an agent wrote during a run. The test is whether a domain expert who has not seen the development data would design the measure the same way.
- **List what users ask.** For each kind of request the data can answer ("at which distances did contacts change", "did the slope steepen"), one measure answers it directly. Register co-existing accepted readouts as separate measures, each judged by the same replicate-against-replicate rule, and say which one is primary.
- **No published conclusions in assets.** Do not register what a paper found for a dataset or treatment, and do not use it as a positive control. Checks use only information inside the data: replicates, split halves, per-chromosome agreement, registered treatment facts.
- **A template is thin.** It names measures, sets the question text and limits, and overrides a few parameter defaults with a stated basis. Optional work (several windows, several tolerances, depth sensitivity, extra peak definitions) is a switch, off or at the most common value by default. "Compare with last time" is the engine's comparison of two runs, not part of a template.
- **Switches are list parameters.** An empty list turns a block off; `for_values` over a list repeats a block per value. Write the default and how to enable it at the start of the parameter's basis.
- **Write the matching text in the user's words.** `question`, `questions`, `use_when` and `avoid_when` are what a request is matched against. Use how a user would phrase the need (what remains, what was lost, whether it changed), not method names, and do not copy the words of an evaluation question.
- **Fragments hold shared steps.** Extract a fragment when two measures use the sequence or one uses it twice. Fragments take all inputs by `bind`; they have no `select`.

Details of the files are in [Measures and queries](measures-and-queries.md).

## Versions and reuse

Versions are computed from content. An operator's version hashes the part of its registered entry that changes what it computes (inputs, outputs, parameters and their defaults, checks, the container command), the code its implementation reaches (the definitions it uses in the files it imports, `_common.py` among them, and the engine code its worker runs) and every file in `sources`. Name a file in `sources` only when the code reaches it in a way an import does not show (an R script, a jar, a data file, a Python file run as a subprocess). Text that only describes the operator is left out: `does`, `reference`, `implementation`, `named_in_text`, `plan_estimate`, `preconditions`, a parameter's `basis`, `tunable` and `unit`, an output's `headline` and `tables`, and a container's `memory` (`operator_behaviour` in `src/hicagent/library/load.py`); a check's version likewise leaves out its `title`, `requires`, `hint`, `unit` and `if_accepted`. Editing anything that is hashed changes the version, invalidates reuse of every step that uses the operator, and returns the queries that use it to the candidate state. Keep that in mind before changing a widely shared function such as one of `_common.py`: the change is correct but every saved result of an operator that uses it recomputes.

## Checks

Checks are attached to operators and types, never listed in a template. A threshold with no stated basis is not a check: the operator returns the number as a statistic instead. A hint must be something the caller can do with this template's parameters; each check ships a trap case, twin cases and a hint-replay case. See [Checks](checks.md).

## Changing the engine

- **State every compile-time constraint at compile time.** Constraints that can be verified before running are listed together, down to the step and field, and the compiler never starts an operator.
- **A reuse key covers only what the step uses:** the operator and its version, the content hashes of the inputs and the declared facts it reads, the actual parameters, and the digest of the reference resources it uses. Reference resources enter the digest by the sha256 and size of each registered file, so moving the library or the code does not change reuse.
- **Identity records are immutable.** A registered object is never modified; a "change" is a new object. One process writes a workspace at a time, without locks. JSON is written under a temporary name and renamed.
- **Input data is read-only.** Test with synthetic fixtures and temporary workspaces.
- **Update the doc with the behavior.** Update the page that describes the changed behavior. Designs that are not implemented and not planned for now do not stay in the contract pages; move them to the [roadmap](../../design/roadmap.md).
- **Say what changed in a delivered definition.** If the definition behind a delivered table changes, state the new definition in the report and the asset documentation, and confirm that old and new numbers use the same definition before showing them together.
- **Measure speed fairly.** Quote speeds measured on local disk and name the disk type; wall time on network storage varies too much. Time container steps at the real concurrency with that many copies running together and record the memory state in `container.memory.basis`.
- **Run the tests.** Every behavior change needs a test in the core tier ([Testing](../../TESTING.md)).
