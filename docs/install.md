---
title: Install
status: current
source: "install.sh; src/hicrun/setup/doctor.py; src/hicrun/config.py; a fresh install on a Linux server"
---

# Install

Install HiCAgent on the server that holds your contact maps, then talk to your coding agent there. One line, no root,
a few seconds.

## Install

```sh
curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh | bash
```

You need an ordinary user account and a container engine (Apptainer, Docker or Podman); with none, the installer
prints the one command that installs Apptainer in your home. Everything goes into your home (`~/.hicagent/` and the
command `~/.local/bin/hic`); the analysis software is in container images, each downloaded the first time a job needs
it. The installer links the HiCAgent skill into the coding agents it finds, checks the machine and ends with the next
step for it:

```text
Ready: nothing blocks a run.
Next:
    cd to your project folder, run claude (or codex, agy) and say what you want, e.g. "Register the two example maps at https://hicagent.japaneast.cloudapp.azure.com/data/demo/dRAD21_UT.mm10.mapq_30.mcool and https://hicagent.japaneast.cloudapp.azure.com/data/demo/dRAD21_IAA.mm10.mapq_30.mcool (RAD21 degron mouse ES cells, untreated UT and auxin IAA, mm10) as demo_rad21, then tell me what changes when cohesin is removed."
```

A line that is not ready ends with the command that fixes it; `hic doctor` runs the same check again at any time.
Something does not work: [Troubleshooting](faq.md#troubleshooting).

## Then ask your agent

```sh
cd ~/my-project
claude
```

```text
My maps are in ~/data/hic (mm10): UT is untreated, IAA is after auxin, two independent replicates each.
What changes after auxin?
```

The agent registers the maps where they are, tells you what it read and runs the analyses; `hic ui` shows the results
in the browser. The [Quick start](quickstart.md) follows one question from start to finish; [Your own
data](your-data.md) says what to tell the agent about your maps. The project site's
[Install page](https://hicagent.japaneast.cloudapp.azure.com/install/) is the short version of this page.

## Reference

/// details | Which machine, and the other routes

Install where the maps and the compute are, and run the agent there. Where you sit only changes how you reach it:

| Your situation | Install on | How you use it | What your agent can do |
|---|---|---|---|
| Your maps are on a server you reach (the usual case; recommended) | that server | any way that runs the agent on that machine: a terminal over ssh, VS Code or Cursor Remote-SSH, or an agent app whose workspace is on the server. `cd` to your project and run `claude` or `codex`: the installer linked the skill into it. `hic serve` is not needed; `hic ui` shows the result pages (forward its port) | Everything. It calls hic in its own shell with your permissions, reads every result file, writes and runs its own code next to the library, and uses your other tools. This is the agent the evaluation measures |
| You want to stay in the app on your laptop (Claude Code, Codex, the Claude desktop app) | that server, then `hic serve` there | open the SSH tunnel and register the endpoint with the lines `hic serve --print-mcp-config` prints, then ask in your app ([From your laptop's app](serve.md#from-your-laptops-app)) | The library's analyses through the MCP tools. A whole question can be handed to the agent on the server, which runs there as the operator's own agent, with code of its own. Your laptop agent cannot read the server's files; it downloads a session to work on it locally |
| You do not use a terminal | nothing: the lab's server runs `hic serve` | its Submit page and session pages in a browser | Ask a question; read the answer, what it rests on, the figures |
| You want to try it on a Mac | the Mac, with Colima (about 20 GB of images in its virtual machine) | for trying it, on the [example maps](your-data.md#example-data); for real data, install on the server that holds it | As the first row, on small data |

///

/// details | Options, upgrade, PATH, agents installed later

Options go after `bash -s --`:

```sh
curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh \
  | bash -s -- --edition full --yes
```

| Option | What it does |
|---|---|
| `--edition light` or `full` | which images the analyses run in (below) |
| `--images <dir>`, `--references <dir>` | where images and genome files go (below) |
| `--prefix <dir>` | install into `<dir>` instead of `~/.hicagent` |
| `--no-agents` | link the skill into no agent |
| `--yes` | answer yes to every question |
| `--dry-run` | print what it would do; change nothing |
| `--version <ref>` | with a git source (`--from`), the branch, tag or commit to install |
| `--uninstall` | remove what the installer made |

The head of the script lists them all. Run the same line again to upgrade; it keeps your config, the edition
included. The installer finds or makes a Python with PyYAML itself, and offers to add `~/.local/bin` to your shell's
PATH; if you decline, add `export PATH="$HOME/.local/bin:$PATH"` to your shell's startup file yourself. An agent you install later gets the
skill with `hic setup agents`. The script is short: read it before you run it. The settings are in
`~/.hicagent/config.yaml`; results are not kept in `~/.hicagent`: each project keeps its own in `./hic`.

///

/// details | Images and genome files on another disk

Images (up to about 30 GB) and genome references (a few GB an assembly) are fetched on first use into
`~/.hicagent/images` and `~/.hicagent/references`, and maps registered by URL into `~/.hicagent/data`. On a home with
a quota, put them on a larger disk: `--images <dir> --references <dir>` at install, or the keys `images:`,
`references:` and `data:` of the config file ([CONFIG.md](../CONFIG.md)). `hic doctor --disk` shows the disk each
part uses. hg38, hg19, mm10 and mm39 are prepared automatically on first use.

///

/// details | Light or full edition

`--edition` chooses which images the analyses run in. The analysis definitions are the same in both.

| Edition | What runs | Downloads for the compartment comparison of the example maps |
|---|---|---|
| `light` (default) | 71 of the 78 analyses, and the comparison step, run in `custardpy-slim-3.6.1` (1.4 GB), declared to give the same outputs as `custardpy-3.6.1` (tables byte-identical, Cooler files equal in content, on the verification data). The others run in the image they name. | 3.7 GB |
| `full` | Every analysis runs in the image it names (`custardpy-3.6.1` alone is 27.6 GB). | about 30 GB |

The result page and `hic methods` say when a job ran in a substitute image. Switch later with
`hic settings set prefer_light_images false --reason "..."` (or `true`).

///

//// details | Container engines, macOS, Windows

/// tab | Linux

Apptainer and Docker have run every analysis end to end; Podman has not yet. Docker needs your account in the
`docker` group. With no engine, `hic doctor` prints the
one command that installs Apptainer in your home.

///

/// tab | macOS

Use an engine with a Linux virtual machine. HiCAgent has been run on an Apple-silicon Mac with
[Colima](https://github.com/abiosoft/colima) (a release binary, no administrator rights needed), started with:

```sh
colima start --vm-type vz --vz-rosetta
```

The VM had 6 cores and 12 GB of memory.

The installer and `hic doctor` ran there, and an analysis ran on the example maps: the compartment comparison of
the two maps, in about 4 minutes. Docker Desktop is the other usual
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

////

/// details | Codex in its sandbox

On the first route Claude Code and Codex both run hic's analysis commands without asking (`hic list`, `describe`,
`samples`, `query`, `measure`, `compare`, `register`, `wait` and the other read and run commands) and restrict nothing
else. For Claude Code the skill says so; for Codex, `hic setup agents` (the installer runs it) writes a rules file of
Codex's own, `~/.codex/rules/hicagent.rules`, with the same list: Codex runs those commands outside its sandbox,
because they write the work folder `./hic` in your project folder and start containers, which the sandbox does not
allow. Your Codex sandbox mode and approval setting are not changed: `hic python`, `hic ask`, `hic clean`,
`hic setup`, `hic export` and every other command go through them as before. `hic setup agents --remove` removes the
file.

Codex without a terminal (`codex exec`, in a script) needs one more word in a folder that is not a git repository:

```sh
codex exec --skip-git-repo-check "Register my maps in /data/project/maps as project and check their quality"
```

On a machine where Codex's sandbox cannot start at all (no user namespaces, as on Ubuntu 24.04), hic's commands still
run, but every other command fails (`bwrap: Creating new namespace failed`), reading a result file included: start
Codex there with `--sandbox danger-full-access` (the installer's last line and `hic doctor` say so on such a machine).
This is about your own Codex: `hic ask` and `hic serve` run Codex with full access.

///

/// details | The installer's whole last screen

The end of a fresh install on a Linux server over ssh (Apptainer, three agents found, none logged in yet):

```text
==> Doctor
HiCAgent doctor: hicrun 0.9.0 (a62cff4) at ~/.hicagent/hic-agent (12 items ok)
  warn  claude  2.1.340 (Claude Code); not logged in (its login has expired, or was never made); skill installed
                -> On the server, as the account that runs hic, run claude auth login (for a service that runs unattended: claude setup-token, and set CLAUDE_CODE_OAUTH_TOKEN in the profile's environment); then run hic doctor again
  warn  codex   codex-cli 0.172.0; not logged in (its login has expired, or was never made); skill installed
                -> On the server, as the account that runs hic, run codex login (or set OPENAI_API_KEY in the profile's environment); then run hic doctor again
  warn  agy     1.5.27; not logged in; skill installed
                -> agy, then sign in

Ready for analyses. Before an agent runs here (hic ask, hic serve), act on: claude, codex, agy (above).

HiCAgent is installed in ~/.hicagent (~/.local/bin/hic; config ~/.hicagent/config.yaml).
  Agents:   claude (not logged in), codex (not logged in), agy (not logged in)
  Engine:   apptainer
  Next:
    cd to your project folder, run claude (or codex, agy) and say what you want, e.g. "Register the two example maps at https://hicagent.japaneast.cloudapp.azure.com/data/demo/dRAD21_UT.mm10.mapq_30.mcool and https://hicagent.japaneast.cloudapp.azure.com/data/demo/dRAD21_IAA.mm10.mapq_30.mcool (RAD21 degron mouse ES cells, untreated UT and auxin IAA, mm10) as demo_rad21, then tell me what changes when cohesin is removed."
```


A `warn` does not block a run. The `Next` line is read from the machine, not asked: with no dataset registered yet it
gives the sentence for the [example maps](your-data.md#example-data), with one, a sentence about your own maps. With
no coding agent on a server you reached by ssh, it gives the line that installs Claude Code in your home (no root),
says that VS Code or Cursor Remote-SSH runs it there from your laptop, and offers `hic serve` for the app on your
laptop instead.

///

## Uninstall

The installer's `--uninstall` removes only what it recorded making; `hic setup agents --remove` removes only the skill
links in your agents:

```sh
bash ~/.hicagent/hic-agent/install.sh --uninstall
hic setup agents --remove
```

Your data, config and images stay; remove the images folder yourself to free its space (`~/.hicagent/images`, or
the folder given with `--images`).

## From a clone

```sh
git clone --recurse-submodules \
  https://hicagent.japaneast.cloudapp.azure.com/git/hic-agent.git
cd hic-agent && bash install.sh --from .
```

The installer's one line uses the same code as a tarball; to check it before installing, see
[Can I trust curl | bash?](faq.md#installing-and-running-on-a-server). The clone is read-only; the library is the submodule at `assets/`. The GitHub repositories become public when the
paper is published. The `hic` command needs Python 3.10 or later with PyYAML. Without the installer's config file,
`prefer_light_images` is off (the full edition). The [Dockerfile](../Dockerfile)'s header gives the lines to build and
run HiCAgent in Docker, and `.devcontainer/` opens a Codespace ready to use. The folders and every setting are in [Configuration](../CONFIG.md); the development setup is in
[Contributing](../CONTRIBUTING.md).

**Next:** [Quick start](quickstart.md).
