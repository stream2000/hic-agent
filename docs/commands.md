---
title: Commands
status: current
source: "src/hicrun/cli.py (hic --help and each command's --help)"
---

# Commands

Every `hic` command, one line each, with the most common use. `hic --help` gives the same list; `hic <command>
--help` gives the options of one. `hic guide` prints the full usage an agent reads.

## Find an analysis

| Command | What it does | Example |
|---|---|---|
| `hic list [keyword]` | every composite analysis, analysis and method note, one line each, by area or keyword | `hic list loops` |
| `hic describe <name>...` | what each answers and does not, a composite analysis's steps; for choosing | `hic describe compartment_comparison` |
| `hic describe <name> --detail` | parameters (default, source, alternatives), decisions, limits, the call, outputs; for running | `hic describe loop_strength --detail` |
| `hic describe <name> --code` | the script behind an analysis | `hic describe decay_curve --code` |
| `hic describe --api` | the Python call contract of `import hicrun` | `hic describe --api` |

## Run

| Command | What it does | Example |
|---|---|---|
| `hic query <name> <dataset> key=value...` | run a composite analysis | `hic query compartment_comparison demo_rad21 reference=UT condition=IAA` |
| `hic measure <name> <dataset> [--samples a,b] key=value...` | run one analysis | `hic measure decay_curve demo_rad21` |
| `hic compare <table.tsv> <dataset> --value <column> --reference <condition>` | compare one value between conditions over the registered design | `hic compare values.tsv demo_rad21 --value slope_1 --reference UT` |
| `hic wait [<call>...] [--max 9m]` | wait for calls running elsewhere (call ids or run log numbers): a line a minute, then its result page | `hic wait` |
| `hic python <script> [args]` | run your own script with the Python and `import hicrun` that `hic` uses | `hic python my_plot.py` |

Parameter values are read as YAML: `resolution=100000`, `chroms=[chr1,chr6]`.

## Data

| Command | What it does | Example |
|---|---|---|
| `hic register <name> <files or URLs>...` | register `.mcool`, `.cool` or `.hic` files, where they are, or public URLs, as one dataset | `hic register rad21 maps/UT_rep1.mcool maps/IAA_rep1.mcool --assembly mm10 --replicates biological` |
| `hic register <name> --check` | check a registered dataset and its files | `hic register rad21 --check` |
| `hic datasets` | the registered datasets | `hic datasets` |
| `hic samples <dataset> [--depth]` | samples with condition, unit, pairs, resolutions; `--depth` adds contacts and map resolution | `hic samples demo_rad21 --depth` |
| `hic demo [--ask] [--plan]` | download a small public dataset, register it and run one composite analysis | `hic demo` |

## Ask an agent

| Command | What it does | Example |
|---|---|---|
| `hic ask "<question>" [--data <maps>] [--agent <agent>]` | answer with your coding agent, headless, recorded as a session; `--data` takes files or a dataset, `--agent` auto, claude or codex | `hic ask "Do TAD boundaries weaken after auxin?" --data demo_rad21` |
| `hic session start`, `ask`, `answer` | in an agent's own chat: record the question, the calls and the answer as a session | `hic session start "Do loops change?"` |
| `hic serve` | the service for a shared machine: Submit page, queue of headless agents, MCP endpoint | `hic serve --print-mcp-config` |

## Come back to a run

| Command | What it does | Example |
|---|---|---|
| `hic` | the last session or call, and the commands to go on | `hic` |
| `hic history [-n 20]` | one line per session and per call, in local time | `hic history` |
| `hic ui` | the history in the browser: questions, calls, result pages, figures | `hic ui --port 8765` |
| `hic problems` | every problem of this run's calls, once | `hic problems` |
| `hic ledger [kind] [--json]` | the call log: everything computed in this work folder | `hic ledger --json` |
| `hic methods [<session>] [--bib]` | a methods section drafted from the call log of that run | `hic methods --bib` |
| `hic report <session> [--public]` | the report of a finished session as one page | `hic report last` |
| `hic export <session> <folder> [--zip]` | a bundle that reruns and verifies the run without the agent | `hic export 20261210-095925-b6d8 bundle --zip` |
| `hic figure list`, `render` | the figures a report draws from a session's tables | `hic figure list` |

## Settings and setup

| Command | What it does | Example |
|---|---|---|
| `hic doctor [--disk]` | is everything ready: one line per item, with the command that fixes it | `hic doctor` |
| `hic settings` | runtime settings and laboratory defaults, with who changed each and why | `hic settings` |
| `hic settings set <key> <value> --reason "..."` | change a setting or a laboratory default | `hic settings set prefer_light_images false --reason "full edition"` |
| `hic settings parameters [<name>]` | the parameters a laboratory default can be set for | `hic settings parameters loop_strength` |
| `hic setup images [<names>] [--all]` | fetch the container images now (else on first use) | `hic setup images --all` |
| `hic setup references <assembly>` | prepare an assembly's references now (hg38, hg19, mm10, mm39) | `hic setup references hg38` |
| `hic setup config [--set key=value]` | write or change `~/.hicagent/config.yaml` | `hic setup config --set images=/data/sif` |
| `hic setup agents [--remove]` | link the HiCAgent skill into your agents, or remove the links | `hic setup agents` |
| `hic clean [--dry-run]` | free disk: only what `hic` fetched and can fetch again | `hic clean --dry-run` |

`--debug` anywhere on a command line (or `HICRUN_DEBUG=1`) shows the whole traceback of a known failure, which
otherwise prints as one line with what to do.
