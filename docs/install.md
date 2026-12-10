---
title: Install
status: current
source: "install.sh; src/hicrun/setup/doctor.py; src/hicrun/config.py; a fresh install on a Linux server"
---

# Install

```sh
curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh | bash
```

No root is needed; everything goes into your home: the code and the library in `~/.hicagent/`, the settings in
`~/.hicagent/config.yaml` and one command, `~/.local/bin/hic`. Results are not kept there: each project keeps its own
in `./hic`, in the folder where you run `hic` or your agent. The installer takes a few seconds, links the HiCAgent
skill into the coding agents it finds (Claude Code, Codex, Gemini CLI, Antigravity) and ends with `hic doctor`. The
script is short: read it before you run it. Options go after
`bash -s --` (`--help` lists them):

```sh
curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh | bash -s -- --edition full --yes
```

Run the same line again to upgrade.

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
| `light` (default) | 71 of the 78 analyses, and the comparison step, run in `custardpy-slim-3.6.1` (1.4 GB), registered as giving the same outputs as `custardpy-3.6.1` (tables byte-identical, Cooler files equal in content, on the reference data). The others run in the image they name. | 3.7 GB |
| `full` | Every analysis runs in the image it names (`custardpy-3.6.1` alone is 27.6 GB). | about 30 GB |

The result page and `hic methods` say when a job ran in a substitute image. Switch later with
`hic settings set prefer_light_images false --reason "..."` (or `true`).

## What the installer prints

The end of a fresh install on a Linux server (Apptainer, three agents found, none logged in yet):

```text
==> Doctor
HiCAgent doctor: hicrun 0.9.0 (4b25c7c) at ~/.hicagent/hic-agent (10 items ok)
  warn  Images      ~/.hicagent/images: 0 of 7 present; the rest (25.9 GB) are pulled on first use; 487.7 GB free
                    -> hic setup images --all   (optional: pull them all now)
  warn  References  none at ~/.hicagent/references; made for an assembly when an analysis first needs it
                    -> hic setup references hg38   (optional: prepare one now)
  warn  claude      2.1.340 (Claude Code); not logged in; skill installed
                    -> claude, then /login
  warn  codex       codex-cli 0.172.0; not logged in; skill installed
                    -> codex login
  warn  agy         1.5.27; not logged in; skill installed
                    -> agy, then sign in

Ready: nothing blocks a run. Start with: hic register <name> <your maps>, or hic demo with no maps at hand
```

Each line that is not ready ends with the command that fixes it; a `warn` does not block a run. Run `hic doctor` at
any time to see the same check; `hic doctor --disk` adds the disk used by the images, the references, the work folder
and the engine's store.

## Uninstall

```sh
bash ~/.hicagent/hic-agent/install.sh --uninstall   # removes only what the installer recorded making
hic setup agents --remove                          # only the skill links in your agents
```

Your data, config and images stay.

## From a clone

```sh
git clone --recurse-submodules https://hicagent.japaneast.cloudapp.azure.com/git/hic-agent.git
cd hic-agent && bash install.sh --from .
```

The clone is read-only; the library is the submodule at `assets/`. The GitHub repositories become public when the
paper is published. The `hic` command needs Python 3.10 or later with PyYAML. Without the installer's config file,
`prefer_light_images` is off (the full edition). The [Dockerfile](../Dockerfile)'s header gives the lines to build and
run HiCAgent in Docker, and `.devcontainer/` opens a Codespace ready for `hic demo`. The folders and every setting are in [Configuration](../CONFIG.md); the development setup is in
[Contributing](../CONTRIBUTING.md).

**Next:** [Quick start](quickstart.md): register your maps and ask your agent, or run the demo.
