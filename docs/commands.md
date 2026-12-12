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
| `hic describe --detail <name>...` | parameters, sources, choices, limits, calls and outputs | `hic describe --detail loop_strength reference_loops loop_calls` |
| `hic describe <name> --code` | the script behind an analysis | `hic describe decay_curve --code` |
| `hic describe --api` | the Python call contract of `import hicrun` | `hic describe --api` |

Before writing calls, run `hic describe --detail a b c` once, most important name first. All pages share
about 6,000 tokens. If pages remain, the output gives their count and one follow-up command. Run it in a
separate shell call. Parallel detail commands can overflow the client reply.

## Run

| Command | What it does | Example |
|---|---|---|
| `hic query <name> <dataset>` | run a composite analysis; `key=value` sets a parameter, `cores=<n>` the cores of this call. A call typed in a shell runs in a process of its own: a killed shell leaves it running, Ctrl-C stops it | `hic query compartment_comparison demo_rad21 reference=UT condition=IAA` |
| `hic measure <name> <dataset>` | run one analysis; `--samples a,b` picks samples, `key=value` sets a parameter, `cores=<n>` the cores of this call | `hic measure decay_curve demo_rad21` |
| `hic compare <table or measure call> <dataset>` | compare one value (`--value <column>`) between conditions over the dataset's design, against `--reference <condition>`; a measure's call (its folder, run log number or call id) adds its values beside | `hic compare values.tsv demo_rad21 --value slope_1 --reference UT` |
| `hic wait [<call>...] [--max 9m]` | wait for calls running elsewhere (call ids or run log numbers): a line when one moves on, then its result page | `hic wait` |
| `hic python <script> [args]` | run your own script that does `import hicrun`, with the Python `hic` uses (it need not have numpy, pandas or matplotlib) | `hic python my_plot.py` |

Parameter values are read as YAML: `resolution=100000`, `chroms=[chr1,chr6]`.

- `hic measure loop_calls demo_rad21 dots_resolutions=[10000]` fixes the layer. Omit `resolution` or
  give the same value. Missing default dots layers (10 and 25 kb) in `loop_calls` or `reference_loops`
  use the nearest shared layers within 4–28 kb. Choices shows how the call set changed.
- For `loop_strength` on fixed loops, compare the full-depth mean O/E with a second call adding
  `depth_draws=1`. The pile-up page gives the cis range and ratio, with no cutoff. Only per-bin measures
  raise the Rao resolution problem. Aggregates retain `depth.tsv` and the card's Depth line.
  For three or more conditions, copy `samples` from a pair in `depth_targets.tsv` to `--samples`
  and remake any inputs that depend on the selected maps.
- In `hic compare`, read whole-map total and cis counts beside nuclear trans share. Read the effect intervals
  on the same units. Each estimate must lie in the other's interval for agreement within intervals.
  A change interval containing zero leaves direction unresolved. Missing estimates stay missing.
  If no stratum's absolute change exceeds the reference spread, every measure reports a Validity problem.
  `PROBLEMS.md` counts contrasts exceeding it in all, some or no strata.
- In Python, supply one row per sample and pair key to `pair_by`. Paired rows in `comparison.tsv`
  give contributing effects and unnormalized weights in `stratum_effects` and `stratum_weights` (JSON).
  See [Reading a result page](results.md) for the weights and order of subtraction.

## Data

| Command | What it does | Example |
|---|---|---|
| `hic register <name> <files, folders or URLs>...` | record which `.mcool`, `.cool` or `.hic` contact map (a file where it is, the maps under a folder, one a sample, or a public URL) is which sample, condition and replicate, as one dataset (from a CustardPy sample folder also its QC and loop calls); the same files again update it | `hic register huvec CustardPyResults/Cooler_hg38 --replicates biological` |
| `hic register <name> --check` | check a dataset file against its files | `hic register rad21 --check` |
| `hic datasets` | the datasets | `hic datasets` |
| `hic samples <dataset> [--depth] [--detail]` | samples with condition, unit (independent biological replicate), pairs, resolutions; `--depth` adds contacts and map resolution, `--detail` prints each feature file's path | `hic samples demo_rad21 --depth` |

## Ask an agent

| Command | What it does | Example |
|---|---|---|
| `hic ask "<question>" [--headless]` | answer with your coding agent, recorded as a session; `--data` takes files or a dataset, `--agent` auto, claude or codex, `--model` chooses the model; `--headless` runs to the end with no questions (default interactive: figures for a reader) | `hic ask "Do TAD boundaries weaken after auxin?" --data demo_rad21` |
| `hic session start`, `ask`, `answer` | in an agent's own chat: record the question, the calls and the answer as a session | `hic session start "Do loops change?"` |
| `hic serve` | the service on the machine with the data: Submit page, result pages, queue of headless agents, MCP endpoint for the app on your laptop; takes `--port`, `--bind`, `--auth USER:PASSWORD`, `--max-jobs N`, and `--print-mcp-config` (prints the tunnel and registration lines) | `hic serve --print-mcp-config` |

## Come back to a run

| Command | What it does | Example |
|---|---|---|
| `hic` | the last session or call, and the commands to go on | `hic` |
| `hic history [-n 20] [--session ID \| --all]` | your own session (a headless run's, or the open question of a chat) and one line per call of it; outside a session, or with `--all`, one line per session and call, in local time | `hic history --all` |
| `hic ui [--port N] [--work DIR] [--build DIR]` | the history in the browser: questions, calls, result pages, figures; `--build` writes a static site (`--public`, `--session ID`, `--max-asset-kb N` for shareable public pages) | `hic ui --port 8765` |
| `hic problems [--session ID \| --all]` | every problem of your session's calls, once (outside a session, or with `--all`: the whole work folder's, `PROBLEMS.md`) | `hic problems` |
| `hic ledger [kind] [--json]` | the call log: everything computed in this project's `./hic` | `hic ledger --json` |
| `hic methods [<session or call>] [--bib]` | a methods section drafted from the call log of that run | `hic methods --bib` |
| `hic report [<session>] [--public]` | the report of a session as one page; made already when a session ends and each time an agent records its answer | `hic report last --public` |
| `hic export <session or work folder> <folder> [--zip]` | a standalone package (the export bundle) that reruns and verifies the run without the agent | `hic export 20261210-095925-b6d8 bundle --zip` |
| `hic figure list`, `render <name> <call>...` | the library's figures: which measure each draws from; draw one from calls (several calls of one measure in one figure, such as six loci side by side). In `hic serve` and `hic ask` each call's figure is drawn when it ends | `hic figure render region_tracks 3 4 5 6 7 8` |

In a shared work folder, bare `hic wait` follows your session or, outside one, standalone calls.
`hic methods` uses the session's completed calls or the latest completed work outside a session.
`hic report` and `hic report last` select a completed session in scope. Select explicitly with
`hic wait 12`, `hic methods 12` or `hic report <session>`. A run log entry marked `(reused)` has its own
call number and shares an earlier result path.

To change the layout of a single-region contact map without repeating the analysis, run
`hic figure render region_map 12 --param shape=triangle --file map.svg`. The default format is PNG.
Use `.pdf` or `.svg` for vector output. For ratio maps, `ratio_map` draws saved values at the original
resolution. The `region_tracks` caption identifies any additional smoothing, masking or binning.
When the main reading uses several equal-depth draws, each draw gets a separate labelled figure.

For tracks computed later in the same session, rerun `hic figure render region_tracks 12` on map call 12.
Explicit track calls take precedence for their measures. The report keeps its saved figure.
For saddles, `max_samples` counts distinct maps across class sets.

## Settings and setup

| Command | What it does | Example |
|---|---|---|
| `hic doctor [--disk] [--settings]` | is everything ready: one line per item, with the command that fixes it, then the next step for this machine (`--next` prints only that); `--settings` adds every setting and where it comes from | `hic doctor` |
| `hic version` (or `hic --version`) | hicrun's version and commit, the first line of `hic doctor` | `hic --version` |
| `hic guide` | the usage guide your agent reads (the skill holds the same text) | `hic guide` |
| `hic settings` | runtime settings and laboratory defaults, with who changed each and why | `hic settings` |
| `hic settings set <key> <value>`, `unset <key>` | change or clear a setting or laboratory default; `--reason "..."` is required | `hic settings set prefer_light_images false --reason "full edition"` |
| `hic settings history [<key>]` | every settings change, newest first (when, who, from, to, reason) | `hic settings history` |
| `hic settings parameters [<name>]` | the parameters a laboratory default can be set for | `hic settings parameters loop_strength` |
| `hic setup images [<names>] [--all]` | fetch the container images now (else on first use) | `hic setup images --all` |
| `hic setup references <assembly>` | prepare an assembly's genome files now (hg38, hg19, mm10, mm39) | `hic setup references hg38` |
| `hic setup config [--set key=value]` | write or change `~/.hicagent/config.yaml` | `hic setup config --set images=/data/sif` |
| `hic setup agents [--remove]` | link the HiCAgent skill into your agents, or remove the links | `hic setup agents` |
| `hic clean [--dry-run]` | free disk: only what `hic` fetched and can fetch again | `hic clean --dry-run` |

`--debug` anywhere on a command line (or `HICRUN_DEBUG=1`) shows the whole traceback of a known failure, which
otherwise prints as one line with what to do.
