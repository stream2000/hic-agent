# HiCAgent

HiCAgent is a command-line tool, `hic`, and a library of Hi-C analyses that AI coding agents call. Each analysis runs
a standard tool (cooltools, cooler, CustardPy and others) in a fixed container image. The choices that depend on the
data, such as which eigenvector to use for compartments and its sign, are settled by a stored decision tree, and the
result page prints the choices and checks before the numbers. The agent plans the analysis and interprets the
results; every call is recorded and can be replayed without the agent.

- Project home, install page and an example run: <https://hicagent.japaneast.cloudapp.azure.com/>
- Benchmark and run archive (questions, rubrics, reference notes, run trajectories):
  <https://hicagent.japaneast.cloudapp.azure.com/benchmark/>
- Code: `git clone --recurse-submodules https://hicagent.japaneast.cloudapp.azure.com/git/hic-agent.git` (read-only;
  the analysis library is the submodule at `assets/`, `hic-agent-assets.git` beside it). The GitHub repositories
  become public when the paper is published.

HiCAgent is tested on Linux. On macOS, the installer uses Docker Desktop; the problem that stopped `hic demo` there
(images not found under Docker's containerd image store) is fixed, and a run on a Mac is still to come.

## Install

```sh
curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh | bash
```

No root; everything goes into your home: the code and the library in `~/.hicagent/`, the settings in
`~/.hicagent/config.yaml` ([CONFIG.md](CONFIG.md)) and one command, `~/.local/bin/hic`. It takes a few seconds (a
minute when it has to make a Python with PyYAML), links the HiCAgent skill into the coding agents it finds (Claude
Code, Codex, Gemini CLI, Antigravity) and ends with `hic doctor`. Run it again to upgrade. The script is short: read
it before you run it. Options go after `bash -s --` (`--help` lists them):

```sh
curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh | bash -s -- --edition full --yes
```

**Requirements.** An ordinary user account and a container engine: Apptainer, Docker or Podman. On Linux, Apptainer
and Docker have run every analysis end to end; Podman has not yet. On macOS, use Docker Desktop. Docker's containerd image store (the default of Docker Desktop and of
Docker Engine 29) needs no setting, and `hic doctor` reports a credential helper named in `~/.docker/config.json`
(such as a leftover `"credsStore": "desktop"`) that is not on your PATH. With no engine,
`hic doctor` prints the one command that installs Apptainer in your home. Nothing else is installed on the host: the
analysis software is in the images, each downloaded the first time a job needs it.

**Light or full edition.** `--edition` chooses which images the analyses run in:

| Edition | What runs | The demo downloads |
|---|---|---|
| `light` (default) | 71 of the 78 analyses, and the comparison step, run in `custardpy-slim-3.6.1` (1.4 GB), registered as giving the same outputs as `custardpy-3.6.1` (tables byte-identical, Cooler files equal in content, on the reference data). The others run in the image they name. | 3.7 GB |
| `full` | Every analysis runs in the image it names: the configuration the evaluation ran (`custardpy-3.6.1` alone is 27.6 GB). | about 30 GB |

The edition is the setting `prefer_light_images` in the config; the analysis definitions are the same in both. The
result page and `hic methods` say when a job ran in a substitute image, and `hic doctor` shows which edition is on.
Switch later with `hic settings set prefer_light_images false --reason "..."` (or `true`). Rerunning the installer
without `--edition` keeps your config as it is.

## First result

```sh
hic doctor        # one line per thing hic needs; each one not ready ends with the command that fixes it
hic demo          # a public mouse Micro-C example, end to end
```

`hic demo` downloads two Micro-C maps of mouse ES cells (chr1 and chr12, RAD21 degron untreated and after auxin;
Hsieh et al. 2022, GEO GSE178982), registers them and runs one composite analysis: do A/B compartments change when
cohesin is removed? The first time, it downloads the maps (0.4 GB), the light image (1.4 GB), UCSC's mm10 genome
(0.9 GB, for the GC table that orients the compartment eigenvector) and the image that computes that table (1.0 GB),
all from the project portal (the maps and the genome fall back to OSF and UCSC); it needs about 6 GB free in your
home. Measured on a Linux server in a fresh home: 9.5 minutes the first time (3 of them downloading), about 20
seconds after. `hic demo --plan` says what it still has to download. It prints the result page and a one-line
answer.

When a command fails for a known reason (a download, the container engine, a refused call), it prints one line
with the reason and what to do; `--debug` (or `HICRUN_DEBUG=1`) shows the whole traceback.

## Ask about your own data

In Claude Code or Codex, opened in the folder that holds your maps, ask as you would ask a colleague; the agent finds
the analysis and runs it with `hic`. Claude Code asks once to load the skill; after that the analysis commands run
without a prompt, while `hic python`, `clean`, `setup`, `export` and `ask` ask as any other command does. Or from
your terminal, with the agent working headless:

```sh
hic ask "Do TAD boundaries weaken after auxin?" --data untreated=untreated.mcool auxin=auxin.mcool
```

`hic ask` registers the files, starts the agent (`--agent auto|claude|codex`) and records the session (question,
answer, transcript, calls). Maps can be .mcool, .cool or Juicer .hic. Codex's sandbox cannot start Apptainer, so with
Codex on an Apptainer host `hic ask` asks you once to allow full access (`--full-access`, or `ask_full_access: true`
in the config) or to use `--agent claude`.

In your own chat the skill has the agent frame each question with `hic session start` (or `hic session ask` for a
follow-up) and `hic session answer`, so the question, its calls and the answer are recorded as a session, as
`hic ask` records one: `hic ui`, `hic history` and `hic export` show both kinds.

## What the agent calls

The library has three kinds of call. Each one prints its result page (`RESULT.md` in the call's folder) when it ends
and adds a line to the run log (`<work>/RUNLOG.md`):

- an **analysis** (run with `hic measure`) computes one defined quantity with a standard tool; every parameter has a
  default and a source, and its `CARD.md` is the full record of the call;
- a **composite analysis** (run with `hic query`) answers one kind of question end to end by combining analyses; its
  result page gives the reading of each part, with the checks and the data-dependent choices it declares;
- a **comparison** (run with `hic compare`) tests one value between conditions with the dataset's registered design
  (biological replicates, strata, pairs).

```sh
hic list compartments                            # the analyses of one area, one line each
hic describe compartment_comparison --detail     # parameters (default, source), choices, limits, the call
hic query compartment_comparison my_dataset reference='Normal colon' condition='Primary colorectal tumour'
```

Every job is recorded in a ledger (`<work>/ledger.jsonl`): the analysis code and image digests, inputs, parameters
(default or changed) and output digests. The same job asked again in one work folder is answered from its folder.
How an agent uses `hic`: [src/hicrun/USAGE.md](src/hicrun/USAGE.md); the design of what it prints:
[docs/interaction-design.md](docs/interaction-design.md). The same calls from Python: `import hicrun as hic`.

## Afterwards

```sh
hic                                    # the last session and where its answer is
hic history                            # every session and call, in local time
hic ui                                 # all of it in the browser: questions, calls, results, figures, problems
hic register <name> a.mcool b.mcool --condition a.mcool=WT --condition b.mcool=KO   # your own maps as a dataset
hic methods                            # a methods section drafted from the run's ledger, to check
hic export <session> <folder> [--zip]  # a bundle that reruns and verifies the run without the agent
hic clean --dry-run                    # how much disk hic can free (only what it fetched and can fetch again)
```

A call's page in `hic ui` opens with its problems, the result and the figures; the full report, the call card and
every table (each with a download link) are folded below. A session's page gives the answer, then the agent's
commands and messages from its transcript, then the calls; its address is `session-<id>.html`, which stays the same
as sessions are added.

`hic ui` serves on 127.0.0.1 only, on port 8765 (the `ui_port` setting), or the next free one when that is taken; it
prints the address. On a remote machine, forward the port (`ssh -L 8765:localhost:8765 <host>`), and on
a shared server remember that other users of that machine can open the port too. `hic ui --build <folder>` writes the
pages as a static site to share.

The export bundle holds the result pages, `reproduce.sh` (reruns every job of the run's ledger with `hic`: the same
library commit, image digests and parameters), `verify.sh` (compares the outputs with the recorded digests, Cooler
files by content, and fails on any gap), `environment.json` and `inputs.json`. Maps and reference files are listed
with their checksum and source: those with a public URL are downloaded and checked, the others the colleague puts in
place. No agent is needed to replay.

## Uninstall

```sh
bash ~/.hicagent/hic-agent/install.sh --uninstall   # lists what the installer recorded making, then removes only that; data, config and images stay
hic setup agents --remove                          # only the skill links in your agents
```

## From a clone

```sh
git clone --recurse-submodules https://hicagent.japaneast.cloudapp.azure.com/git/hic-agent.git
cd hic-agent && bash install.sh --from .
```

The `hic` command needs Python 3.10 or later with PyYAML (`bin/hic` uses `/usr/bin/python3`, or `HICRUN_PYTHON`).
Without the installer's config file, `prefer_light_images` is off (the full edition). The images are listed with
their digests in `assets/images.yaml`. In Docker, the [Dockerfile](Dockerfile)'s header gives the build and run lines
(jobs run as sibling containers); `.devcontainer/` opens a Codespace ready for `hic demo`.

For development, create the Conda environment (`conda env create -f environment.yml`) and run the tests:

```sh
scripts/test/tier.sh core          # tests/: the command-line tool, synthetic data only; blocks every commit
```

The library's own tests run in their images from the library repository: `scripts/test/integration.sh <images> <this
checkout>` (with `--references` before a release). See [docs/TESTING.md](docs/TESTING.md).

## Documentation

- [How an agent uses hic](src/hicrun/USAGE.md) and [the design of what it prints](docs/interaction-design.md)
- [Configuration](CONFIG.md) and [dataset registration](data/registry/FIELDS.md)
- [Testing](docs/TESTING.md) and [how HiCAgent is evaluated](docs/evaluation.md)
- [What changed](CHANGELOG.md)

## Citation and license

Paper: *HiCAgent: settling the data-dependent analysis choices that decide AI agents' conclusions in genomics*
(manuscript in preparation). Until it is out, please cite this repository; the project home has the current
citation.

The HiCAgent code is licensed under Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE) for third-party credits
and terms.
