---
title: Related tools
status: current
source: "docs/RELATED-WORK.md:5-23;docs/RELATED-WORK.md:26-32;docs/RELATED-WORK.md:35-35; publication records checked 2026-11-18"
---

# Related tools

## What kind of assets biological agents keep

Projects use the same terms, such as "constrained execution", "assets" or "Hi-C agent", for different approaches. What distinguishes them is who performs the next similar analysis and what they use. Publication details were checked against public records on 2026-11-18; where a journal version could not be confirmed, the table cites the preprint or the code repository.

| Work | Source | What is retained | How the next analysis is done |
| --- | --- | --- | --- |
| ChatSpatial, OmicClaw | Preprints | Reviewed tools and parameter formats, with fields and parameters checked before execution | The model reassembles the analysis and the program checks each step's call |
| BioMedAgent | Nature Biomedical Engineering, DOI 10.1038/s41551-026-01634-6 | Experience stored as tool suggestions, workflow descriptions, and code snippets | The material is retrieved into context and the model uses it to redo the work |
| Paper2Agent | Nature, DOI 10.1038/s41586-026-11044-y | Tools converted from paper code, with fixed step order in prompt templates | The model combines the tools to redo the work |
| ToolUniverse, SkillFoundry | Preprints | Tool libraries and skill packs | The model selects tools and redoes the work |
| ChromSkills | Open-source skill library (GitHub `BIsnake2001/ChromSkills`); journal version not confirmed | Skill documents for Hi-C and other topics, written for the model to read | The model reads them and redoes the work |
| Coala | Bioinformatics, DOI 10.1093/bioinformatics/btag641 | A toolset converted from CWL tool descriptions, with a demo covering mcool and cooltools insulation | The LLM acts as the workflow engine and chains the tools on the spot |
| BioMaster | Preprint, bioRxiv DOI 10.1101/2025.01.23.634608 | Workflow descriptions and tool instructions for retrieval | The model plans, executes, and revises when it encounters errors |
| HiCAgent | This repository | Three asset layers ([asset-layers.md](asset-layers.md)): operators, measure definitions (how a quantity must be calculated to count, shared by all questions), and reviewed question templates (queries, with explicit steps and scientific decisions). Runs retain their sources. Successful measure definitions can be reviewed for promotion into the library | The engine compiles and directly executes the retained workflow. The calculation rules come from the shared measure definition and the caller only fills in parameters |

There are precedents of the same kind outside biological agents. Databases have verified queries. BigQuery and Databricks Genie match and execute fixed logic, while Snowflake uses the queries as examples to aid generation. nf-core and Galaxy have reviewed workflows that execute fixed pipelines from raw data to standard outputs. They do not match workflows to analysis questions.

In the published work we surveyed (through November 2026), the assets of biological agents were knowledge or tools for the model to read and use to redo the work. We found no engine that directly executes reviewed workflows retained from analysis runs. This statement covers the scope of that survey only: individual parts of the combination appear in the work above, and whether the combination gives a net benefit is what the evaluation measures ([evaluation/index.md](../evaluation/index.md)), on the first request (the main comparison) and on the second request (the control).

## Precedents for measure definitions

Measure definitions have two kinds of precedents, each covering half the ground (see also [existing-practice.md](existing-practice.md)).

- **Metrics in database semantic layers.** Examples include dbt's metrics layer, LookML, and Snowflake semantic views. They make sure a quantity is calculated in one way: each metric is defined once and queries refer to it. In the data community, others have already argued for giving large models governed metrics and keeping them from writing SQL directly. Giving an agent structured metric definitions is therefore an existing idea.
- **The statistical estimand framework.** ICH E9(R1) in clinical trials addresses how to calculate a meaningful quantity. Before measuring, specify the population, variable, handling of intercurrent events, and summary measure.

Widely adopted standards in bioinformatics specify other layers. MIAME specifies what an experiment must report, CWL and nf-core specify how workflows are written and reviewed, and ENCODE data standards specify what makes an experiment acceptable. How to calculate a meaningful downstream quantity is currently described in the methods of papers or in prose in skill documents.
