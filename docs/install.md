---
title: Install
status: current
source: "install.sh; README.md (before it was shortened)"
---

# Install

The short version is in the README (Quick start). This page has the details.

```sh
curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh | bash
```

No root; everything goes into your home: the code and the library in `~/.hicagent/`, the settings in
`~/.hicagent/config.yaml` (`CONFIG.md`) and one command, `~/.local/bin/hic`. It takes a few seconds (a
minute when it has to make a Python with PyYAML), links the HiCAgent skill into the coding agents it finds (Claude
Code, Codex, Gemini CLI, Antigravity) and ends with `hic doctor`. Run it again to upgrade. The script is short: read
it before you run it. Options go after `bash -s --` (`--help` lists them):

```sh
curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh | bash -s -- --edition full --yes
```

## Requirements

An ordinary user account and a container engine: Apptainer, Docker or Podman. On Linux, Apptainer and Docker have run
every analysis end to end; Podman has not yet. On macOS, HiCAgent has been run on an Apple-silicon Mac with Colima (a release binary, no administrator rights needed)
started with `colima start --vm-type vz --vz-rosetta`: the installer, `hic doctor` and `hic demo` ran there, the demo
in about 4 minutes. Docker Desktop is the other usual route; we have not tried it. The images are linux/amd64, so on
Apple silicon Rosetta makes them much faster. Unpacked inside the Docker VM the images take more room than their
download size: the first TAD-boundary question pulls two more images (hmmlearn and TADCompare), and with `custardpy-
slim` the three came to about 20 GB in the VM, so give it the disk. Windows is not tested.

Docker's containerd image store (the default of Docker Desktop and of
Docker Engine 29) needs no setting, and `hic doctor` reports a credential helper named in `~/.docker/config.json`
(such as a leftover `"credsStore": "desktop"`) that is not on your PATH. With no engine, `hic doctor` prints the one
command that installs Apptainer in your home. Nothing else is installed on the host: the analysis software is in the
images, each downloaded the first time a job needs it.

## Light or full edition

`--edition` chooses which images the analyses run in:

| Edition | What runs | The demo downloads |
|---|---|---|
| `light` (default) | 71 of the 78 analyses, and the comparison step, run in `custardpy-slim-3.6.1` (1.4 GB), registered as giving the same outputs as `custardpy-3.6.1` (tables byte-identical, Cooler files equal in content, on the reference data). The others run in the image they name. | 3.7 GB |
| `full` | Every analysis runs in the image it names: the configuration the evaluation ran (`custardpy-3.6.1` alone is 27.6 GB). | about 30 GB |

The edition is the setting `prefer_light_images` in the config; the analysis definitions are the same in both. The
result page and `hic methods` say when a job ran in a substitute image, and `hic doctor` shows which edition is on.
Switch later with `hic settings set prefer_light_images false --reason "..."` (or `true`). Rerunning the installer
without `--edition` keeps your config as it is.

## The demo

`hic demo` downloads two Micro-C maps of mouse ES cells (chr1 and chr12, RAD21 degron untreated and after auxin;
Hsieh et al. 2022, GEO GSE178982), registers them and runs one composite analysis: do A/B compartments change when
cohesin is removed? The first time, it downloads the maps (0.4 GB), the light image (1.4 GB), UCSC's mm10 genome
(0.9 GB, for the GC table that orients the compartment eigenvector) and the image that computes that table (1.0 GB),
all from the project portal (the maps and the genome fall back to OSF and UCSC); it needs about 6 GB free in your
home. Measured on a Linux server in a fresh home: 9.5 minutes the first time (3 of them downloading), about 20
seconds after. `hic demo --plan` says what it still has to download. It prints the result page and a one-line answer.

When a command fails for a known reason (a download, the container engine, a refused call), it prints one line with
the reason and what to do; `--debug` (or `HICRUN_DEBUG=1`) shows the whole traceback.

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
their digests in `assets/images.yaml`. In Docker, the [Dockerfile](../Dockerfile)'s header gives the build and run
lines (jobs run as sibling containers); `.devcontainer/` opens a Codespace ready for `hic demo`.

For development, create the Conda environment (`conda env create -f environment.yml`) and run the tests:

```sh
scripts/test/tier.sh core          # tests/: the command-line tool, synthetic data only; blocks every commit
```

The library's own tests run in their images from the library repository: `scripts/test/integration.sh <images> <this
checkout>` (with `--references` before a release). See [TESTING.md](TESTING.md).
