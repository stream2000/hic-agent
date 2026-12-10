---
title: FAQ and troubleshooting
status: current
source: "src/hicrun/setup/doctor.py; src/hicrun/clean.py; src/hicrun/setup/ask.py; src/hicrun/serve/"
---

# FAQ and troubleshooting

## Questions

**Which agents work with it?** Any coding agent that can run shell commands. The installer links the HiCAgent skill
into Claude Code, Codex, Gemini CLI and Antigravity; `hic ask` starts Claude Code or Codex. An agent that takes tools
only from MCP uses the MCP endpoint of `hic serve`. The paper's runs used Codex with GPT-6.2 Sol and with a local
Qwen4-35B.

**No coding agent on the server?** Install Claude Code in your home, no root: `curl -fsSL https://claude.ai/install.sh
| bash`, then `hic setup agents`, and run `claude` in your project folder. From a laptop, VS Code or Cursor Remote-SSH
runs it there. Or keep the agent on your laptop and run `hic serve` on the server
([From your laptop's app](serve.md#from-your-laptops-app)).

**Which commands does the skill let the agent run without asking?** In Claude Code: `hic list`, `describe`,
`datasets`, `samples`, `query`, `measure`, `compare`, `ledger`, `problems`, `wait`, `history`, `methods`, `guide`,
`doctor`, `register` and `session`. Anything else (`hic python`, `export`, `clean`, `setup`, a script of its own)
asks you first, as your permission settings say.

**Can I use it without an agent?** Yes. `hic list` and `hic describe <name>` show the analyses; `hic measure`,
`hic query` and `hic compare` run them and print the same result pages ([Commands](commands.md) has a line for each); `import hicrun` gives the same calls in
Python. `hic export` makes a standalone package (the export bundle) whose `reproduce.sh` reruns every call of a session.

**Does anything leave my machine?** HiCAgent sends nothing anywhere; it only downloads the images, genome files and
the contact maps you give it by public URL. Your agent sends what it reads (your question, the commands' output, the
result pages, any file it opens) to its model provider, as it would without HiCAgent; the maps themselves stay on the
server unless the agent opens one.

**Can I use a local model?** Yes: HiCAgent does not choose the model. Point your coding agent at the model you run
(for example Codex with a local OpenAI-compatible endpoint), or give `hic ask --model`.

**How much disk does it take?** The code is about 35 MB. Images, genome files and results grow with use: about 5.3 GB
after the compartment comparison of the [example maps](your-data.md#example-data) in the light edition. `hic doctor --disk` shows what each part takes; `hic clean --dry-run` shows how
much `hic clean` can free (only what `hic` fetched and can fetch again).

**Do I need tmux or screen?** For long analyses on a server you reach by ssh, yes: start your agent inside `tmux`
or `screen`, so that a dropped connection does not end the conversation. A `hic` call itself runs in a process of
its own and goes on; the agent picks it up again with `hic wait`.

**My agent does not use HiCAgent.** The skill is read when the agent starts: start it again after the installer or
`hic setup agents` linked the skill (`hic doctor` lists the agents that have it).

**Where are my results?** In `./hic`, in the folder where you ran `hic` or started your agent: each project keeps
its own results, run log and sessions. `hic ui` run in that folder shows them; `hic doctor` names the folder.

## Installing and running on a server

**Can I trust `curl | bash`?** Read the script before you run it; it is short. To check the code it installs, take
the installer, the tarball and its checksum, check, and install from the file:

```sh
u=https://hicagent.japaneast.cloudapp.azure.com
curl -fsSLO $u/install.sh -O $u/hic-agent.tar.gz -O $u/hic-agent.tar.gz.sha256
sha256sum -c hic-agent.tar.gz.sha256
bash install.sh --from hic-agent.tar.gz
```

**Can I pin a version?** From a git source, yes: `bash install.sh --from <clone or URL> --version <branch, tag or
commit>`. The one-line install takes the site's current release; a rerun upgrades.

**I declined the installer's PATH line.** Add it yourself to your shell's startup file:
`export PATH="$HOME/.local/bin:$PATH"`.

**A batch scheduler, or a login node?** `hic` runs its jobs on the machine where it is called; it does not submit them
to a scheduler. Run the agent, or `hic`, inside a job on a compute node. `hic` uses the cores the process may run on
(the scheduler's allocation), and `cores=<n>` on a call or `cores:` in the config caps them; it sets no memory limit
of its own.

**Compute nodes without internet?** Fetch everything once from a machine that has it, into folders the nodes see:
`hic setup images --all` (or the images an analysis names) and `hic setup references <assembly>`; register maps by
URL there too. With internet, hg38, hg19, mm10 and mm39 are prepared on first use.

**Apptainer fills my home.** `hic` pulls each image into its images folder and keeps the layers in a cache there,
not in `~/.apptainer/cache`. Put the images on a larger disk with `--images <dir>` at install, or
`hic setup config --set images=<dir>`.

**Docker says permission denied.** Your account needs to be in the `docker` group (an administrator adds it), or use
Apptainer or Podman, which need no group.

## Troubleshooting

When a command fails for a known reason (a download, the container engine, a refused call), it prints one line with
the reason and what to do. Add `--debug` to see the whole traceback.

/// details | No container engine

`hic doctor` says so and prints the command that installs Apptainer in your home without root:

```sh
u=https://raw.githubusercontent.com/apptainer/apptainer/v1.5.5/tools
curl -fsSL $u/install-unprivileged.sh | bash -s - ~/.hicagent/apptainer
ln -sf ~/.hicagent/apptainer/bin/apptainer ~/.local/bin/
```

It needs `rpm2cpio` and `cpio`. Docker or Podman work as well; `hic` takes the first engine that works, in the order
Apptainer, Docker, Podman, or the one named by `engine:` in the config.

///

/// details | Codex and Apptainer

Apptainer cannot start inside Codex's own sandbox. `hic ask --agent codex` and `hic serve` therefore run Codex as the
evaluation runs it, with full access inside an Apptainer sandbox; `hic doctor` (Own code) and the first lines of each
run say which way it runs. If you run Codex yourself in its default sandbox, approve running `hic` outside the sandbox
when it asks; where that sandbox cannot start at all (no user namespaces, as on Ubuntu 24.04; `hic doctor` says so),
Codex does not ask: start it with `--sandbox danger-full-access`. With Docker or Podman, Codex runs in its own sandbox.

///

/// details | Not enough disk

Before a large download `hic` prints its size and the free space where it goes, and stops with the setting to change
when there is not enough. An Apptainer conversion of a registry image needs about five times the download, a Docker
or Podman load about four times, in the engine's store. Move the images elsewhere with
`hic setup config --set images=/data/sif`; free space with `hic clean`. An interrupted download goes on at the next
use.

///

/// details | `hic ui` or `hic serve` on a remote machine

Both listen on 127.0.0.1 only. Forward the port from your laptop and open the address on your laptop:

```sh
ssh -L 8765:127.0.0.1:8765 <server>
```

If the port is taken, `hic` uses the next free one and prints it; forward that one. If you forward to a different
local port for `hic serve`, set `serve_public_url` so the links in its replies match.

///

/// details | A call takes longer than my agent's shell allows

A composite analysis can take 30 minutes or more on large maps. The agent starts the call in its shell's background
mode and runs `hic wait`, which prints a line when the call moves on and then the result page. A call whose shell
is killed goes on: `hic wait <call id>` picks it up from a new shell. Calling again with the same inputs
and parameters reuses the finished jobs.

///

/// details | A condition or parameter is refused

A condition name the dataset does not have is refused with every condition and its samples. A composite analysis
takes only the parameters on its `hic describe <name> --detail` page; an unknown name is refused with the valid ones.

///

**Next:** [Commands](commands.md), or the full [configuration](../CONFIG.md).
