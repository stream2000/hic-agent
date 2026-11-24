---
title: Asset layers
status: current
source: "assets/{operators,fragments,measures,queries}/; assets/tools/render.py; assets/vocabulary.yaml; lab asset layering design and goals (staged)"
---

# Asset layers

The library separates three things that a single analysis script mixes together: **how to compute** a number, **what makes a number an answer** to a question about Hi-C structure, and **what a given kind of question asks for**. Each lives in its own layer, and each is written once.

| Layer | Files | Answers | Example |
| --- | --- | --- | --- |
| Operators (analysis steps) | `assets/operators/*.yaml` + their scripts | How is this quantity computed? | `insulation` computes an insulation track with cooltools; `replicate_retention` matches boundary calls between two samples |
| Measures (measure definitions) | `assets/measures/*.yaml` | What has to hold for a number to count as this quantity, and how is it judged? | `boundary_retention`: which boundaries are the denominator, on which sample they are called and on which they are measured, against which baselines, which reading is primary, which verdict rule applies |
| Questions (question templates, `queries`) | `assets/queries/<name>/query.yaml` | Which quantities does this kind of question need, with which parameters, and how is the answer read? | `structure-change-recovery`: boundaries, loops, compartments and distance decay against the control replicates, plus how far each recovered |

Between the operator layer and the measure layer sit **fragments** (`assets/fragments/<name>/fragment.yaml`): short, reviewed sequences of operator steps that compute one measure or one shared intermediate (a reference boundary set, an equal-depth draw). A measure names the fragment that wires it.

The library's size at this release:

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

## Why three layers

When the three are fused, as they are in a script or in a monolithic workflow, the same quantity ends up computed differently in different places, what makes an answer acceptable (the primary reading, the bias to avoid, the baseline, the verdict rule) is scattered across parameters and limitation notes, and descriptions drift away from the wiring they describe. Each of these produces answers that look right and are not: a run claims an equal-depth comparison that did not happen, or reads a change against a ruler that contains the sample itself.

Splitting the layers gives each decision one home:

- **An operator is reused across measures.** Insulation is computed by one operator whatever question needs it. A computation has one implementation, with a recorded reference to the published tool or script it follows ([guides/assets/operators.md](../guides/assets/operators.md)).
- **A measure is defined once and shared by every question.** Its definition is the analogue of a metric in a database semantic layer, with statistical validity added: a measure says not only how to compute a quantity but which comparison makes it meaningful (see [contribution.md](contribution.md) and [related-tools.md](related-tools.md)). Every question that reads boundary retention reads the same boundary retention.
- **A question is thin.** It lists the measures it needs, which are primary, which turn on only when some input is given (`when: peak_sets`), the parameters it fixes or overrides with a basis, and its own limits. It contains no computation of its own.

## What a measure records

A measure file is the single place where a quantity is defined. Its fields, read by the engine and shown to the agent:

- `says`, `unit`, `sign`: the definition in one sentence, its unit and what direction means;
- `source`: the papers that define it and the tool that computes it;
- `fragment` and `depends`: where it is wired, and the operators it uses;
- `bias`: what would make it misleading and how the wiring avoids it (for boundary retention: positions are chosen on one replicate and measured on another);
- `baselines`: what it is compared against (pairs of control replicates, random positions);
- `primary`, `secondary`, `not_primary`: the reading that answers the question, the readings shown beside it, and readings that are deliberately not used as the answer, with the reason;
- `verdict`: the rule that turns the numbers into a verdict (for example a replicate-based contrast: is the difference across conditions larger than the variation between replicates);
- `qualifiers`: conditions such as equal sequencing depth or the insulation window. A qualifier does not create a new quantity; it is recorded in the identity columns of the delivered tables.

Qualifiers and verdict rules are themselves files in `assets/sets/core/measures/` (`kind: qualifier`, `kind: verdict_rule`), so "equal depth" or the replicate rule is also defined in one place.

## One graph of typed objects

A query compiles to a directed acyclic graph. Operators and script steps consume typed objects from
the dataset or other steps and produce typed objects backed by files. Measure composition supplies
wiring for that same graph. A direct flow can supply the wiring explicitly, including as a Python query
dictionary. See `src/hicagent/compiler.py` and `src/hicagent/api.py`.

## Generated wiring

A question template is written by hand only down to its `measures:` list and its head keys. Everything after the marker line (the template's parameters, inputs, steps, outputs, what it delivers and its limits) is generated by `assets/sets/core/tools/render.py` from the measure registry and the parameter vocabulary (`assets/sets/core/vocabulary/`). `render.py --check` fails when a generated part is out of date, when a parameter is not a vocabulary concept, when a verdict step disagrees with its measure's verdict, or when a template names a measure marked as not implemented. Descriptions and wiring therefore cannot drift apart without the check failing.

The vocabulary also gives each parameter concept one name and one basis text, so the same window or tolerance is called the same thing in every template.

## How the agent uses the layers

The agent sees the layers in the order it needs them ([method/engine-overview.md](../method/engine-overview.md)):

1. **Questions first.** "Find" matches the user's request against the questions' own wording (`question`, `questions`, `use_when`, `avoid_when`) and says whether the dataset can run each. A matching question is run as it is, with only its declared parameters filled.
2. **Measures when no question fits.** An asset set that composes by measure names (`assetset.yaml`, `composition:`) offers the measure vocabulary; the agent names the measures it needs and the engine writes a flow of measure includes, adding the reference objects each family needs. Coverage is checked by measure name, so a gap is named precisely: which measures the request needs that the library lacks.
3. **Operators last.** For what no measure covers, the agent writes a query file that uses operators directly and adds script steps with declared input and output types ([guides/assets/measures-and-queries.md](../guides/assets/measures-and-queries.md)). Once it runs, the engine saves it as a candidate for promotion ([guides/assets/promotion.md](../guides/assets/promotion.md)).

Each step down the ladder trades reviewed decisions for flexibility, and the product labels record whether a result came from a reviewed question or from a candidate ([checks.md](checks.md)).
