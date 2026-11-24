---
title: How the asset library is built
status: current
source: "docs/reference/library-layout.md; docs/queries/index.md; assets/assetset.yaml; assets/tools/render.py; glossary/; vocabulary/"
---

# How the asset library is built

The asset library in `assets/` holds everything the engine knows about Hi-C analysis. This page names the parts and says how a change in one part reaches the others and, finally, a release. Each part has its own guide.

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

## The three layers

A request is answered by three kinds of asset, from the bottom up.

| Layer | Where | What it fixes | Guide |
| --- | --- | --- | --- |
| Operator | `assets/operators/<name>.yaml` and `.py` | One computation with typed inputs and outputs, parameters with a stated basis, built-in checks, and the reference workflow it follows | [Writing operators](operators.md) |
| Measure | `assets/measures/<name>.yaml` | How one quantity is read: the primary readout, the baseline, the sign, the fixed choices, what is left open, which tables it delivers, what it cannot say | [Measures and queries](measures-and-queries.md) |
| Query (question template) | `assets/queries/<name>/query.yaml` | A scientific question: which measures it asks for and what it says about when to use it | [Measures and queries](measures-and-queries.md) |

An operator knows nothing about the question. A measure knows which operators compute it and how to read the result. A query only chooses measures and fills open parameters; it holds no computation of its own. The reasoning behind this split is in [Datasets and queries](../../design/datasets-and-queries.md).

The shipped queries are listed in the [library catalogue](../../queries/index.md). Each one lists its `measures:` and the engine expands them into a flat list of explicit steps before a run ([Query format](../../reference/query-format.md)).

## Supporting parts

- **Fragments** (`assets/fragments/<name>/fragment.yaml`). A fragment is a reusable run of steps: for example pooling the control replicates, or drawing every sample to the same depth. A measure names the fragment that computes it. A fragment cannot run alone; it is only included. Write a sequence as a fragment when two measures use it or one uses it twice.
- **Vocabulary** (`vocabulary/`). Every parameter name used by a query or fragment is a vocabulary concept with a type, a meaning (`means`) and a default. The meaning becomes the start of the parameter's `basis` text wherever the parameter appears, so one parameter has one definition across the library. A new parameter name is first a new concept here.
- **Glossary** (`glossary/`). English names for the layers, kinds and terms that appear on cards and in these docs, and the words that should lead a request to them. Use these names in prose; see the [glossary](../../queries/glossary.md).
- **Types** (`types/`). The catalogue of object types an operator can read or write, with fixed columns and the checks that attach to a type ([Library layout](../../reference/library-layout.md)).
- **References** (`assets/sets/core/references/`). Registered assemblies, chromosome tables, papers, container images and liftover chains. Operators cite papers and images from here.
- **Asset set manifest** (`assets/sets/core/assetset.yaml`). The set's name, release version, environment file its build-time checker (`build:`, `tools/render.py`) and its composition file (`composition:`).

## The check layer

Checks are separate assets in `assets/checks/<name>/`. Each has a manifest (`check.yaml`), a judging function (`check.py`) and replay cases (`tests/cases.yaml`). They are not listed in a query. They are attached to the operators and types whose inputs they judge, and the compiler places them before or after the step. A check sees facts about its inputs, not the data files, and ends in pass, mismatch or unchecked. A mismatch stops the run with a hint the caller can act on. See [Checks](checks.md) for how to attach them and [Checks reference](../../reference/checks.md) for the manifest.

## Where a query gets its wiring

A query file has two halves. The hand-written head holds the question text, `measures:` list, parameter overrides and stated limits. Everything below the line

```text
# ---- generated below by tools/render.py from measures/ and vocabulary/; not written by hand ----
```

is written by `assets/sets/core/tools/render.py`: the parameters, inputs, steps, outputs, the `delivers:` list and the `limits:` list. Both are derived from the registered measures. Never edit the generated half; change the measure, fragment or vocabulary entry and render again.

`render.py` also rewrites the `basis` text of every vocabulary-listed parameter in the files that vocabulary names (`applies_to`).

## How a change reaches a release

1. **Edit the source part.** Change the operator, check, measure, fragment, vocabulary entry or the query head. Follow the [authoring standard](authoring-standard.md) and the [checklist](checklist.md).
2. **Render.** Run `python scripts/assets/render.py` to rewrite the generated parts (the parameter text, and the half below the marker of every `queries/*/query.yaml`: a measure's new `summary:` moves it), then `python scripts/assets/render.py --check`. The check exits non-zero when a generated part differs from what the sources produce, and also reports rule breaks: a parameter that is not a vocabulary concept, a measure named in a query but not registered or marked not implemented, a verdict step whose parameters disagree with the measure's verdict, a measure without a sign or unit that its card needs, a source that is not a key in `references/papers/`, and any field that is not English.
3. **Test.** Run `python scripts/assets/render.py --check` and `scripts/test/tier.sh core` ([Testing](../../TESTING.md)). Each check has trap, twin and hint-replay cases in its own `tests/cases.yaml`. See [Tests and environment](../../reference/tests-and-env.md).
4. **Review.** Versions are computed from content, so any change to a query, its operators, checks or scripts makes the query a *candidate* again. A reviewer reads the operator against its reference workflow, the measure against the literature, and the query against the question, then records the result in `review.yaml`. A query that has run successfully on a registered dataset is *ran*; one with a passing review record for its current version is *reviewed* ([Library layout](../../reference/library-layout.md), "Versions and review status").
5. **Promote, when the change starts from a run.** A workflow saved from a successful run enters the library through the promotion tool, which checks equivalence with the source run and validates on another dataset ([Promotion](promotion.md)).
6. **Release check.** `python scripts/release/check.py --rev HEAD` scans the tracked tree, and `python scripts/release/docs_lint.py` lints the documentation ([Contributing to the docs](../contributing-docs.md)).

Nothing in the library is versioned by hand. If a step's operator, parameters or inputs did not change, its saved result is reused; if they did, it is recomputed.
