---
title: Relation to existing practice
status: current
source: "docs/DESIGN.md:109-182"
---

# Relation to existing practice

| Approach | Where expert judgment lives | What carries over to a second similar analysis |
| --- | --- | --- |
| Plain coding agent | Model memory | Nothing |
| Coding agent with the previous script | Scripts and notes | Runnable code without the prior input identities, prerequisites, check results, or computed intermediates |
| Skill documents such as ChromSkills | Prose for the model, with single-step tools | The same text, with the model chaining steps each time |
| Single-step tools, the mainstream MCP approach, such as hic-mcp | Parameter types and single-object checks in each tool | The same tools, with the model chaining them each time |
| Reviewed workflow assets (nf-core, Galaxy) | Reviewed pipelines and tool definitions | The same pipeline from raw data to standard outputs |
| Database data agents (Snowflake Cortex Analyst, Databricks Genie, BigQuery's data agent) | A preregistered semantic layer (table and column meanings, metric definitions) and reviewed verified queries | The same semantic layer and queries |
| Paper-to-tool agents (Paper2Agent) | Tools converted from paper code and verified against the paper tutorial's outputs | The same tools, with the model chaining them each time. Analysis beyond the tools is redone |
| General biomedical agents (Biomni) | Tools, databases, and environments collected from many papers, plus community-written instructions | The same environment and instructions, with the model planning and coding anew |

HiCAgent is closest to reviewed workflow assets and database data agents and directly borrows from them.

- **Prepare in advance and execute directly on request, from database data agents.** Their sequence of one sentence, match, and execute relies on two things prepared ahead. The **semantic layer** is a human registration of available tables, column meanings, business terms and their matching columns, and default definitions. A **verified query** pairs original question wording with reviewed fixed logic. BigQuery and Databricks Genie execute the fixed logic when a match is found, identify the query in the response, and ask follow-up questions only if the request is ambiguous. Snowflake uses it as a generation example. Clients need no separate explanation before execution. Parsing, checks, and planning are part of execution, and `EXPLAIN` is optional when the plan is wanted. Dataset registration corresponds to table and column meanings. Measure definitions correspond to the semantic layer's core metric definitions (end of this section). Reviewed queries correspond to verified queries (verified query and semantic layer sections in `20261111_db-engine-mechanisms-for-hicagent`, and the natural-language-to-plan survey `20261111_nl-to-plan-agent-practices`).
- **Catalogue and commit, from databases.** Each piece of data has a registered type name. Like a system catalogue, the engine resolves names so callers need not copy paths. Outputs are written before registration, and count when the registration record appears, as with Delta and Iceberg commits.
- **Steps and reuse, from workflow tools.** A query is a flat ordered sequence like Snakemake and Nextflow workflows. Skip a step if its outputs have already been computed, like Snakemake skipping existing output. Including part of another workflow expands it before the run, as with static subworkflow inclusion in nf-core.

There are four differences.

1. **The unit is one downstream analysis Question on matrices**, as opposed to a processing pipeline from raw data to standard outputs.
2. **Checks read identity records, including Provenance across runs.** A boundary table's calling sample is recorded in the identity record even if absent from the file. Checks can read it when a later analysis uses the table as a reference set.
3. **Assets grow out of analysis runs.** A query file first written and successfully run for a type of analysis becomes an asset usable next time.
4. **Expert judgment is written as Measure definitions that guide decisions.** Skill documents describe tool calls and are given to the model in full at the start. We describe how to calculate meaningful quantities and provide the relevant text when the model needs to decide, with errors pointed out in the next response (end of this section).

Biological agents in two leading journals (Paper2Agent and Biomni) accumulate tools and environments. Their approaches and evidence that can be borrowed are discussed in the related-tools page. [`RELATED-WORK.md`](related-tools.md)

The scope of novelty in evaluation needs precision. Biology already has multistep agent benchmarks. OmicsBench decomposed 97 studies into 662 dependent subtasks, with a best score of 0.57. EpiBench has 106 epigenomics questions. Being the first multistep benchmark for biological agents is therefore unavailable as a novelty claim. Of 315 questions across the three benchmarks whose prompts we checked in full (BixBench, CompBioBench, BioAgent Bench), only two explicitly concern Hi-C, and neither is a multistep downstream matrix analysis (hard-question survey `20261111_bio-agent-bench-hard-tasks`). Our additions are real routine long-chain Hi-C analyses, a paired first-request comparison with a second-request control, and judging based on preregistered valid approaches with references calculated by independent code.

## Measure definitions and metrics in database semantic layers

Database semantic layers solve a problem where two teams calculate the same revenue metric in two ways and reports disagree. Each metric is defined once with its name, calculation, dimensions, and filters. Queries refer to defined metrics instead of creating them on the spot. Examples are dbt's metrics layer, LookML, and Snowflake semantic views.

We measured the same problem in our own assets. Before splitting into three layers, templates calculated the same quantity in different ways. Two templates used different tolerances for Loop retention. Two places used different default Pixel support for the same Loop Strength. One place pooled Replicates to check for a Peak and another did not. A scan can find discrepancies but cannot choose the authoritative definition. That decision must be made once in the Measure registry. The mapping follows.

| Database semantic layer | Measure definitions |
| --- | --- |
| Define each metric once and refer to it in queries | Register each Measure once and refer to it in queries |
| Dimension and granularity | Qualifiers (Downsampled to equal depth, window, tolerance) stored in identity columns of delivered tables |
| Metric governance prevents reports from changing a metric's calculation | Queries cannot change the Primary readout. Changing it means registering a different Measure |
| A query referencing an absent metric errors | The agent chooses Measure names from a closed vocabulary. The engine reports a wrong choice like a compilation error and suggests the closest names |

**Statistical validity adds a layer beyond database metrics.** Database metrics are usually deterministic aggregations, so they do not raise the question of whether a value is reliable. Measure definitions also state Bias correction, Baselines (such as variation when comparing control Replicates among themselves), and criteria. Conclusions have three outcomes: clear, Uncertain, or Not evaluable. A closer statistical precedent is the clinical trial estimand framework (ICH E9(R1)), which specifies population, variable, handling of intercurrent events, and summary measure before measurement. We combine one calculation per Measure with what makes that calculation valid, in a definition the agent can call and the engine can check.

**Decisions are made as in databases.** Within a company, the person responsible chooses and registers a definition of revenue. Science relies on evidence and consensus, and multiple definitions coexist more often. The framework does not adjudicate. Give each choice a name, specify it clearly, and make it checkable. If definitions coexist, register a Measure for each.

**Evidence for the framework.**
1. **Expressiveness.** Write and run all the Measures in at least one Analysis family in this format. Repeat for a common non-Hi-C epigenetic analysis to show the format was not made just for Hi-C.
2. **Usefulness.** Previously silent definition conflicts become visible errors, which can be counted in the old and new libraries. Improve over coding from scratch in a paired first-request comparison. Measure the effects of content and guidance separately (next subsection).
3. **Experts can author definitions.** Domain experts unfamiliar with the engine can add or change a Measure definition and supply its operators. This points in the same direction as independently installable assets.

## The model sees text in each case. Content and guidance differ

Skill documents, Verdict cards, compilation errors, and Measure names listed by Find are all text in the model's context. What matters is the content and when and how it is given to the model.

| | Skill documents (ChromSkills as an example) | HiCAgent |
| --- | --- | --- |
| What is written | Tool documentation, with commands and parameters. About 52 decisions in ten Hi-C skills are handed directly to users. For example, the TAD skill leaves seven algorithm parameters to the user, providing only defaults and suggested multiples of resolution | Measure definitions including Primary readout, Bias correction, Baselines, and criterion, each with Provenance from observed errors, expert review, or the original standard method |
| When it is given | Startup gives just names and one-sentence descriptions, and a matching request loads the whole document. The model then remembers and applies it itself | Only at a decision point, and only the part relevant to that step |
| In what form | Prose interpreted by the model | Closed names and fixed fields the model chooses from |
| What happens after an error | Interface errors such as missing tools, wrong parameters, missing files, and failed commands are reported. Wrong definitions and handoffs run and silently return "completed successfully" | The next response identifies nonexistent Measure names and the closest matches, identifies missing requested Measures, and puts the Verdict and key numbers on the card's first screen |

The ChromSkills column comes from our line-by-line audit of ten Hi-C skills. The audit read source and did not run the skills. A review under the layered asset design on 11-17 led to three changes above. The layer-by-layer comparison with OmicOS is in `COMPARISON.md`.

Splitting the two effects gives a clear reading of the control in which a coding agent reads our library as documentation.

- Against coding with ChromSkills, **guidance is the same (both read documentation) and content differs**, measuring the value of the definitions.
- Against our engine arm, **content is the same and guidance differs**, measuring the value of guidance at decision points.

Both comparisons are part of the claim. If the second shows little difference, the definitions are what matters and guidance is an additional benefit.

There is already a caution. Before and after layering Verdict cards (putting the Verdict and key numbers on the first screen versus the original long card), three questions with two runs per card type all gave correct conclusions. Calls, costs, and wall time showed no detectable difference. Variation between runs of the same card type exceeded the difference between types. Effects of guidance should show up on questions where definitions are easy to get wrong.
