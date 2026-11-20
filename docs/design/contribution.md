---
title: Contribution
status: current
source: "docs/CONTRIBUTION.md:1-102;docs/CONTRIBUTION.md:142-150"
---

# HiCAgent's contribution

This page sets out what HiCAgent contributes, set against current practice in databases and bioinformatics agents. External figures and quotations were checked against their originals, with sources at the end. [`DESIGN.md`](problem.md) · [`RELATED-WORK.md`](related-tools.md)

**In one sentence.** Bioinformatics agents currently stop at giving models expert documentation to read. HiCAgent implements the next level already validated in databases, a semantic layer that defines how to calculate each quantity in a domain. The model only selects Measures and fills in parameters, while the engine calculates, checks, and declines when needed. In addition to database metrics, HiCAgent adds two things specific to biological data: statistical definitions and data identity and Provenance.

---

## The problem: incorrect conclusions that look plausible

The most dangerous errors in Hi-C analysis produce no error. These examples were measured on local data.

- In a batch of PC1 outputs without a phasing track, 360 of 682 chromosome tracks correlated negatively with gene density. The A/B compartments had flipped labels along the entire chromosome even though files and formats were valid.
- For the same question, "What fraction of control boundaries lose insulation after CTCF knockdown?", the median insulation Change was +0.114 with reference boundaries called on the Control condition, and −0.056 with boundaries called on the Treatment condition itself. The direction reversed. The boundary table itself does not record where it was called.
- A coding agent rewrote standard methods on the spot, for example merging autosomes only and balancing only intra-chromosomal contacts. It ran quickly but only 4 of 19 conclusions matched the reference answer. The agreed method matched all 19.

The field already recognizes this as its leading issue. A 2026 Cell Genomics perspective argues that agentic genomics shifts the bottleneck in computational biology "from pipeline construction to validation." It says systems consistently show "silent degradation to plausible-looking but incorrect results."

The errors concern how to calculate valid quantities, including where to choose a reference set, what to use as a Baseline, and what counts as Beyond replicate variation. The commands themselves can be valid. These judgments depend on experimental design and cannot be made by the tool authors, so they do not appear in tool documentation.

## Databases have already taken this path

Database approaches to letting models answer questions about data divide into three levels, with public comparison data.

| Level | What the model receives | What assembles the result | What failure looks like |
| --- | --- | --- | --- |
| One | Table structure only | The model writes SQL | Plausible but incorrect numbers |
| Two | Table structure plus business documentation | The model reads the documentation and writes SQL | Fewer errors, but the remaining errors stay silent |
| Three | Semantic layer (predefined metrics) plus reviewed queries | The model chooses metrics and dimensions, and the engine assembles SQL | If it cannot answer, it says so |

Two results show the differences between the levels.

- **The second level gives a large improvement.** On GSK pharmacovigilance queries, GPT-4 achieved 8.3% accuracy with table structure only and 78.3% with a business context document (Painter et al., JAMIA Open 2025). This establishes the value of documentation.
- **The third level removes the remaining gap and changes how failure appears.** The 2026 dbt Labs benchmark ran 11 questions 20 times each. On modeled data, Claude Sonnet 4.6 went from 90.0% accuracy with text-to-SQL to 98.2% with a semantic layer. GPT-5.3 Codex went from 84.1% to 100%. Both reached 100% for questions within semantic-layer coverage. In the original account, with text-to-SQL failure means a plausible but incorrect answer, and with a semantic layer it means an error. It never returns invalid data.

The conclusion in databases is that trustworthy answers come from predefining what metrics mean and having the engine execute those definitions. This is a mature industry practice built through extensive investment. HiCAgent applies the validated architecture to scientific analysis.

## Bioinformatics agents stop at the second level

| Database level | Bioinformatics equivalent |
| --- | --- |
| One: table structure only | A coding agent starting from scratch with data and a shell |
| Two: business documentation | Skill documents such as ChromSkills (Genome Biology 2026), or retrieving past experience to aid generation, as in BioMedAgent (Nature Biomedical Engineering 2026) |
| Three: semantic layer plus reviewed queries | HiCAgent |

ChromSkills writes expert decision logic and parameter rules as modular, human-readable skills (Genome Biology 2026). Giving agents domain expert judgment is therefore a recognized problem. Our line-by-line review of its ten Hi-C skills found two things.

- Most of what is written is tool documentation, giving commands and parameters. About 52 decisions go directly to the user. Backend comments state that the tools do not guess parameters and run with what is supplied.
- No skill defines where to choose a reference set, what to use as a Baseline, or what counts as Beyond replicate variation.

The Cell Genomics perspective also uses "semantic layer," saying skill documents provide it by encapsulating domain experts' decisions. That is a broad usage. In the database classification, documents for models to read are level two. A third-level semantic layer requires the engine to execute definitions without the model assembling results itself. In the perspective's sense the semantic layer consists of skill documents encapsulating expert decisions; in HiCAgent it consists of engine-executed Measure definitions.

BioMedAgent combines memory retrieval with self-evolution. It retrieves previously successful tool uses and gives them to the model to redo the work. The counterpart in databases retrieves successful past queries to help generate new SQL, so it remains level two. BioMedAgent accumulates tool usage, and we accumulate Measure definitions and data Provenance.

## HiCAgent: the third level in bioinformatics

Assets have three layers.

- **Computational capability.** Operators such as calculating an Insulation score, using mature libraries directly where possible.
- **Measure definitions.** Define what makes each calculation valid once for all Questions.
- **Scientific Questions.** Reviewed question-level workflows that specify only the Measures needed, open parameter values, and criteria for reading conclusions.

The mapping to database semantic layers follows.

| Database | HiCAgent |
| --- | --- |
| Meanings of tables and columns | Dataset registration with sample tables, condition aliases, and defaults |
| Define a metric once and reference it from queries | Register a Measure once and reference it from Questions |
| Dimension and granularity | Qualifiers such as Downsampled to equal depth, window, and tolerance |
| Reports cannot change a metric's algorithm | A Question cannot change the Primary readout. Register a different Measure to change it |
| Referencing an absent metric produces an error | Choose Measure names from a closed vocabulary. The engine flags wrong names like compiler errors and suggests the closest ones |
| Verified query | Reviewed question-level workflow executed directly on a match |
| Free queries over the semantic layer (choose metrics and dimensions, and the engine assembles SQL) | Free composition of standard Measures. Users select, add, and remove Measures, and the engine computes and checks them by definition |

**Support both uses and evaluate them separately.**

- **Verify.** The workflow is designed against the answer. It follows the paper's standard method and is written and checked against known outputs (Source Data and supplementary tables). A match executes it as written with few open parameters. It answers whether the standard analysis can be accurately reproduced and whether the agent followed it.
- **Free analysis.** Measures are the semantic layer. Users who know them can select, add, remove, and compose them in their own words without matching a fixed workflow. The Measure definitions still guarantee methods and checks. The composition itself has not been reviewed, and conclusions follow each Measure's own criterion.

The relationship is the same as in databases. Verified queries keep answers to common questions accurate. The semantic layer calculates with correct definitions for questions no one wrote in advance. The near-term priority is verify, reproducing standard outputs from papers within tolerance. Free analysis uses the same Measures and is evaluated later.

**The model sees text in each case. Content and guidance differ.** Skill documents, Verdict cards, and compilation errors all enter the model's context as text. They differ in two ways.

- **What is written.** How to call a tool, or how to calculate a meaningful quantity.
- **How it is given.** Give the whole document at the start and rely on the model to remember and use it, or give only relevant material at each decision with closed names and flag mistakes in the next return.

These are precisely the two differences between database levels two and three.

**Two additions beyond databases.**

1. **Statistical validity.** Database metrics are mostly deterministic aggregations. Biological quantities must also establish whether a difference is credible. Measure definitions specify Bias correction, Baselines (for example variation between control Replicates), and criteria. Conclusions are clear, Uncertain, or Not evaluable. The closest statistical precedent is the clinical trial estimand framework (ICH E9(R1)). It specifies population, variable, handling of intercurrent events, and summary measure before measurement.
2. **Identity and Provenance.** A semantic layer fixes metric meanings without checking whether inputs themselves are correct. Many fatal biological data errors arise in inputs. Examples are which condition a reference set came from, whether PC1 was phased, whether balancing weights multiply or divide, and whether two inputs use the same reference assembly. Every HiCAgent datum has an identity record. Checks read these records, including Provenance across runs.

In one sentence, **use an architecture already validated by databases and add statistical definitions and identity and Provenance specific to biological data.**

## Contribution

1. **The Measure definition layer and its format.** Specify Primary readout, Secondary readouts, Bias correction, Baselines, criterion, Qualifiers, and the Provenance of each, from measured errors, expert review, or an original standard method. Expressing the three Hi-C Analysis families (Insulation and boundaries, A/B compartments, and Loops) in this format gives the domain executable measurement rules.
2. **Guide decisions and execute in the engine.** The model only selects Measures and fills in open parameters. The engine calculates, checks, and assembles outputs. When it cannot answer it returns Not evaluable instead of forcing a conclusion.
3. **A transferable framework.** Domain experts can use the same approach to build their own semantic layers. Expert decisions work like company metric definitions. When definitions coexist, register a Measure for each. Writing one common non-Hi-C epigenetic analysis in the format would show it was not made only for Hi-C.
4. **Assets grow with use.** For a Question absent from the library, the agent assembles a workflow from existing operators and Measure definitions. Save workflows that run, then review and add them to the main library so the next similar question matches. Expert judgment is written once and executed thereafter.

## Sources

- ChromSkills, Genome Biology 2026, DOI 10.1186/s13059-026-04263-z.
- Corpas, Guio, Fatumo, Agentic genomics: From pipeline automation to autonomous validation, Cell Genomics 2026;6(8):101305, DOI 10.1016/j.xgen.2026.101305. Original quotations: "We argue that agentic genomics shifts the bottleneck in computational biology from pipeline construction to validation." "silent degradation to plausible-looking but incorrect results" "What agent-native skills add is the semantic layer: the skill encapsulates the domain expert's decisions…" https://pmc.ncbi.nlm.nih.gov/articles/PMC13477014/
- dbt Labs, Semantic Layer vs. Text-to-SQL (2026). This vendor benchmark uses one Dataset. https://docs.getdbt.com/blog/semantic-layer-vs-text-to-sql-2026 · https://github.com/dbt-labs/dbt-llm-sl-bench
- Painter et al., Automating pharmacovigilance evidence generation: using large language models to produce context-aware SQL, JAMIA Open 2025, arXiv 2406.10690 (GSK). https://www.ncbi.nlm.nih.gov/pmc/articles/PMC11806702/
- BioMedAgent, Nature Biomedical Engineering 2026, DOI 10.1038/s41551-026-01634-6.
- ICH E9(R1), Addendum on estimands and sensitivity analysis in clinical trials.
- Measured Hi-C examples, sections 1.2 and 1.3. [`DESIGN.md`](problem.md)
