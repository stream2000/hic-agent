---
title: Install
status: current
source: "install.sh; src/hicrun/setup/doctor.py; src/hicrun/config.py; a fresh install on a Linux server"
---

# Install

Install HiCAgent on the machine that holds your maps and the compute, and run your agent there. Where you sit only
changes how you reach it:

| Your situation | Install on | How you use it | What your agent can do |
|---|---|---|---|
| Your maps are on a server you reach (the usual case; recommended) | that server | any way that runs the agent on that machine: a terminal over ssh, VS Code or Cursor Remote-SSH, or an agent app whose workspace is on the server. `cd` to your project and run `claude` or `codex`: the installer linked the skill into it. `hic serve` is not needed; `hic ui` shows the result pages (forward its port) | Everything. It calls hic in its own shell with your permissions, reads every result file, writes and runs its own code next to the library, and uses your other tools. This is the agent the evaluation measures |
| You want to stay in the app on your laptop (Claude Code, Codex, the Claude desktop app) | that server, then `hic serve` there | open the SSH tunnel and register the endpoint with the lines `hic serve --print-mcp-config` prints, then ask in your app ([From your laptop's app](serve.md#from-your-laptops-app)) | The library's analyses through the MCP tools. A whole question can be handed to the agent on the server, which runs its own code there in a sandbox. Your laptop agent cannot read the server's files; it downloads a session to work on it locally |
| You do not use a terminal | nothing: the lab's server runs `hic serve` | its Submit page and session pages in a browser | Ask a question; read the answer, what it rests on, the figures |
| You want to try it on a Mac | the Mac, with Colima (about 20 GB of images in its virtual machine) | for the demo and for trying; for real data, install on the server that holds it | As the first row, on small data |

On the first route the skill lets Claude Code run hic's analysis commands without asking and restricts nothing else.
If you run Codex yourself in its default sandbox, approve running `hic` outside the sandbox when it asks (an analysis
starts containers, which the sandbox does not allow), or start Codex with `--sandbox danger-full-access`. This is only
about your own interactive Codex: `hic ask`, `hic serve` and the evaluation run Codex with full access inside an
Apptainer sandbox.

The short version, one line and a first result, is on the project site's
[Install page](https://hicagent.japaneast.cloudapp.azure.com/install/). This page has the details.

```sh
curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh | bash
```

No root is needed; everything goes into your home: the code and the library in `~/.hicagent/`, the settings in
`~/.hicagent/config.yaml` and one command, `~/.local/bin/hic`. Results are not kept there: each project keeps its own
in `./hic`, in the folder where you run `hic` or your agent. The installer takes a few seconds, links the HiCAgent
skill into the coding agents it finds (Claude Code, Codex, Gemini CLI, Antigravity), runs `hic doctor` and ends with
the next step for this machine, read from it rather than asked. The script is short: read it before you run it.
Options go after `bash -s --` (`--help` lists them):

```sh
curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh \
  | bash -s -- --edition full --yes
```

Run the same line again to upgrade; it keeps your config, the edition included. The installer finds or makes a Python
with PyYAML itself, and offers to add `~/.local/bin` to your shell's PATH. An agent you install later gets the skill
with `hic setup agents`.

Images (up to about 30 GB) and genome references (a few GB an assembly) are fetched on first use into
`~/.hicagent/images` and `~/.hicagent/references`, and maps registered by URL into `~/.hicagent/data`. On a home with a
quota, put them on a larger disk: `--images <dir> --references <dir>` here, or the keys `images:`, `references:` and
`data:` of the config file ([CONFIG.md](../CONFIG.md)).

## Requirements

An ordinary user account and a container engine: Apptainer, Docker or Podman. Nothing else is installed on the host:
the analysis software is in the container images, each downloaded the first time a job needs it.

/// tab | Linux

Apptainer and Docker have run every analysis end to end; Podman has not yet. With no engine, `hic doctor` prints the
one command that installs Apptainer in your home.

///

/// tab | macOS

Use an engine with a Linux virtual machine. HiCAgent has been run on an Apple-silicon Mac with
[Colima](https://github.com/abiosoft/colima) (a release binary, no administrator rights needed), started with:

```sh
colima start --vm-type vz --vz-rosetta
```

The installer, `hic doctor` and `hic demo` ran there, the demo in about 4 minutes. Docker Desktop is the other usual
route; it has not been tried. The images are built for x86_64, so on Apple silicon Rosetta makes them much faster
than plain emulation.

///

/// tab | Windows

Not tested.

///

/// warning | Disk inside a Docker virtual machine

Unpacked inside the virtual machine the images take more room than their download size: the first TAD-boundary
question pulls two more images, and with the light image the three came to about 20 GB in the VM. Give it the disk.

///

## Light or full edition

`--edition` chooses which images the analyses run in. The analysis definitions are the same in both.

| Edition | What runs | The demo downloads |
|---|---|---|
| `light` (default) | 71 of the 78 analyses, and the comparison step, run in `custardpy-slim-3.6.1` (1.4 GB), declared to give the same outputs as `custardpy-3.6.1` (tables byte-identical, Cooler files equal in content, on the verification data). The others run in the image they name. | 3.7 GB |
| `full` | Every analysis runs in the image it names (`custardpy-3.6.1` alone is 27.6 GB). | about 30 GB |

The result page and `hic methods` say when a job ran in a substitute image. Switch later with
`hic settings set prefer_light_images false --reason "..."` (or `true`).

## What the installer prints

The end of a fresh install on a Linux server over ssh (Apptainer, three agents found, none logged in yet):

```text
==> Doctor
HiCAgent doctor: hicrun 0.9.0 (a62cff4) at ~/.hicagent/hic-agent (12 items ok)
  warn  claude  2.1.340 (Claude Code); not logged in; skill installed
                -> claude, then /login
  warn  codex   codex-cli 0.172.0; not logged in; skill installed
                -> codex login
  warn  agy     1.5.27; not logged in; skill installed
                -> agy, then sign in

Ready: nothing blocks a run.

HiCAgent is installed in ~/.hicagent (~/.local/bin/hic; config ~/.hicagent/config.yaml).
  Agents:   claude (not logged in), codex (not logged in), agy (not logged in)
  Engine:   apptainer
  Next:
    The HiCAgent skill is linked into claude, codex, agy; cd to your project folder and run claude (or codex, agy), then ask about your Hi-C data in your own words
    Codex in its default sandbox: approve running hic outside the sandbox when it asks (the analyses start containers), or start it with --sandbox danger-full-access
    Your maps: the agent registers them where they are (hic register <name> <folder or files>); no maps at hand: hic demo (about 10 min the first time; downloads 0.4 GB of maps; under a minute after)
```

From here your agent can take over: start it in your project folder (`cd <project>`, then `claude` or `codex`) and
tell it where your contact maps are and what you want to know. The commands below are what it runs; you can type them
yourself too.

Each line that is not ready ends with the command that fixes it; a `warn` does not block a run. The `Next` lines are
read from the machine, not asked. With no coding agent on a server you reached by ssh, they give the line that
installs Claude Code in your home (`curl -fsSL https://claude.ai/install.sh | bash`, no root), say that VS Code or
Cursor Remote-SSH runs it there from your laptop, and offer `hic serve` for the app on your laptop instead. On a Mac
they say it is for trying and the demo. Run `hic doctor` at any time to see the same check and the same next steps;
`hic doctor --disk` adds the disk used by the images, the genome files, the results in `./hic` and the engine's store.

## Uninstall

The installer's `--uninstall` removes only what it recorded making; `hic setup agents --remove` removes only the skill
links in your agents:

```sh
bash ~/.hicagent/hic-agent/install.sh --uninstall
hic setup agents --remove
```

Your data, config and images stay; remove the images folder yourself to free its space.

## From a clone

```sh
git clone --recurse-submodules \
  https://hicagent.japaneast.cloudapp.azure.com/git/hic-agent.git
cd hic-agent && bash install.sh --from .
```

The clone is read-only; the library is the submodule at `assets/`. The GitHub repositories become public when the
paper is published. The `hic` command needs Python 3.10 or later with PyYAML. Without the installer's config file,
`prefer_light_images` is off (the full edition). The [Dockerfile](../Dockerfile)'s header gives the lines to build and
run HiCAgent in Docker, and `.devcontainer/` opens a Codespace ready for `hic demo`. The folders and every setting are in [Configuration](../CONFIG.md); the development setup is in
[Contributing](../CONTRIBUTING.md).

**Next:** [Quick start](quickstart.md): describe your contact maps and ask your agent, or run the demo.
