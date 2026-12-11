# HiCAgent

**Hi-C analyses that AI coding agents call, with the data-dependent choices settled and shown.**

[Project home](https://hicagent.japaneast.cloudapp.azure.com/) ·
[Install](docs/install.md) ·
[Paper and benchmark](https://hicagent.japaneast.cloudapp.azure.com/paper/) ·
[Documentation](docs/index.md)

An AI agent that analyses Hi-C data makes many small data-dependent choices on the fly: which eigenvector is the compartment track,
which of two normalisations to use, what counts as a replicate. Each looks reasonable alone, and together they can
reverse the conclusion. HiCAgent is a command-line tool, `hic`, and a library of 78 analyses that the agent calls
instead. Each analysis runs a standard tool (cooltools, cooler, CustardPy and others) in a fixed container image. Each
data-dependent choice is settled by a stored decision tree, and the result page prints how it was settled and the
checks above the numbers. The agent still plans the analysis and interprets the result. Every call is recorded and
can be replayed without the agent.

## Quick start

Install on the machine that holds your contact maps (no root; everything goes into your home):

```sh
curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh | bash
```

Then start your coding agent in your project folder and say what you want; the agent types the `hic` commands:

```sh
cd ~/my-project
claude                                                                       # or codex
```

```text
My maps are in ~/data/hic (mm10): UT is untreated, IAA is after auxin, two independent replicates each.
What changes after auxin?
```

The agent registers the maps where they are (nothing is copied), tells you what it read (check the conditions, the
replicates and the genome), runs the analyses and answers. `hic ui` shows the questions, answers, calls and figures
in the browser. No maps at hand: ask it to register the two public [example maps](docs/your-data.md#example-data)
and tell you what changes when cohesin is removed; that question took 15 minutes with Claude Code (the images and
genome files, 3.3 GB in the light edition, come on top the first time).

You need an ordinary user account and a container engine (Apptainer, Docker or Podman); the analysis software is in
the images, each downloaded the first time a job needs it. HiCAgent is tested on Linux and on an Apple-silicon Mac
(Colima with Rosetta). [Quick start](docs/quickstart.md): one question from start to finish, with what came back;
[Examples](docs/examples.md); [Install details](docs/install.md): requirements, macOS, light and full editions,
uninstall, building from a clone.

## Use it

**In your coding agent (recommended).** Install on the machine that holds your contact maps and run the agent there:
ssh in (or use VS Code or Cursor Remote-SSH), start Claude Code or Codex in your project folder and ask as you would
ask a colleague. The installer links the HiCAgent skill into the agents it finds (Claude Code, Codex, Gemini CLI,
Antigravity); with it the agent registers your maps, finds the analysis (`hic list`, `hic describe`) and runs it.
The agent can do everything here: it reads every result file and writes its own code next to the library.

**From the app on your laptop, or through a browser.** `hic serve` on the machine that holds the data gives a Submit
page and session pages in the browser, and an MCP endpoint for the agent in the app on your laptop (Claude Code,
Codex, the Claude app), which runs the library's analyses there or hands a whole question to an agent on the server:
[From your laptop, or as a service](docs/serve.md). A headless run from a terminal, `hic ask`, is in
[Commands](docs/commands.md).

## What the agent calls

Three kinds of call. Each prints its result page when it ends (`RESULT.md` in the call's folder) and adds a line to
the run log.

| Call | Command | What it does |
|---|---|---|
| analysis | `hic measure` | computes one defined quantity with a standard tool; every parameter has a default and a source |
| composite analysis | `hic query` | answers one kind of question end to end by combining analyses, with the checks and data-dependent choices it declares |
| comparison | `hic compare` | tests one value between conditions over the dataset's design (replicates, strata, pairs) |

```sh
hic list compartments                            # the analyses of one area, one line each
hic describe compartment_comparison --detail     # parameters (default, source), choices, limits, the call
hic query compartment_comparison my_dataset reference='Normal colon' condition='Primary colorectal tumour'
```

The library has 78 analyses and 6 composite analyses in 8 areas: compartments, TADs and boundaries, loops, contact
decay, nuclear organization, map quality, contact maps, and association with genes, marks and other features. Each is
checked against a direct run of its standard tool. How an agent uses `hic`:
[USAGE.md](src/hicrun/USAGE.md); what it is shown at each step: [interaction design](docs/interaction-design.md).
The same calls from Python: `import hicrun as hic`.

## Afterwards

`hic ui` shows every session in the browser: the question, the answer, what it rests on, the calls, the figures and
the files. For the rest, ask your agent ("draft the methods for this session", "export it for a colleague"); these
are what it runs, and you can type them too:

```sh
hic history                            # every session and call, in local time
hic methods                            # a methods section drafted from the run's ledger, to check
hic export <session> <folder> [--zip]  # a bundle that reruns and verifies the run without the agent
hic clean --dry-run                    # how much disk hic can free (only what it fetched and can fetch again)
```

Every job is written to the call log (`hic ledger`): the analysis code and image digests, inputs, parameters (default or changed) and
output digests. The standalone package (the export bundle) holds the result pages, `reproduce.sh` (reruns every job with the same library
commit, image digests and parameters), `verify.sh` (compares the outputs with the recorded digests, Cooler files by
content) and the inputs with their checksums and sources. No agent is needed to replay. `hic ui` serves on 127.0.0.1
only; on a remote machine forward the port (`ssh -L 8765:localhost:8765 <host>`).

## Change the library

The library is a git repository. When a result page shows a data-dependent choice settled in a way that does not fit your data, or an
analysis is missing, change it on a branch (a coding agent in the `assets/` folder has `AUTHORING.md` and the existing analyses to
write from), check it with the library's tests, run the same question again with that branch, and compare the two
result pages: [Changing the library](docs/assets.md).

## Documentation

The documentation site is at <https://hicagent.japaneast.cloudapp.azure.com/docs/>; the same pages are in
[docs/](docs/index.md):

- Get started: [overview](docs/index.md), [install](docs/install.md), [quick start](docs/quickstart.md),
  [examples](docs/examples.md)
- Use: [your own data](docs/your-data.md), [reading a result page](docs/results.md),
  [finding an analysis](docs/analyses.md), [running as a service](docs/serve.md),
  [coming back and replaying](docs/reproduce.md), [defaults and the library](docs/customize.md)
- Reference: [commands](docs/commands.md), [FAQ and troubleshooting](docs/faq.md), [configuration](CONFIG.md),
  [dataset file fields](data/registry/FIELDS.md), [what changed](CHANGELOG.md)
- Development: [contributing](CONTRIBUTING.md), [testing](docs/TESTING.md),
  [the design of what an agent is shown](docs/interaction-design.md), [how an agent uses hic](src/hicrun/USAGE.md);
  the library's `AUTHORING.md` and `MEASURE-DESIGN.md` in `assets/`

Code: `git clone --recurse-submodules https://hicagent.japaneast.cloudapp.azure.com/git/hic-agent.git` (read-only; the
library is the submodule at `assets/`). The GitHub repositories become public when the paper is published.

## Evidence

HiCAgent is evaluated on questions taken from published Hi-C studies, with the same coding agent and model run with
and without it. The [paper page](https://hicagent.japaneast.cloudapp.azure.com/paper/) gives the results, and the
[benchmark](https://hicagent.japaneast.cloudapp.azure.com/benchmark/) holds the questions, how they are scored and
every scored run; [docs/evaluation.md](docs/evaluation.md) says how the evaluation is run.

## Citation

*HiCAgent: a Hi-C analysis library with deterministic decision trees for AI agents* (manuscript
in preparation). Until the paper is out, please cite the software: HiCAgent: Hi-C analyses for AI agents.
<https://hicagent.japaneast.cloudapp.azure.com/> (2026). The [paper page](https://hicagent.japaneast.cloudapp.azure.com/paper/)
has the current citation.

## License

The HiCAgent code is licensed under the MIT License. See [LICENSE](LICENSE) and [NOTICE](NOTICE) for third-party credits
and terms.
