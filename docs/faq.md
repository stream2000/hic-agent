---
title: FAQ and troubleshooting
status: current
source: "src/hicrun/setup/doctor.py; src/hicrun/clean.py; src/hicrun/setup/ask.py; src/hicrun/serve/"
---

# FAQ and troubleshooting

## Questions

**Which agents work with it?** Any coding agent that can run shell commands. The installer links the HiCAgent skill
into Claude Code, Codex, Gemini CLI and Antigravity; `hic ask` starts Claude Code or Codex. An agent that takes tools
only from MCP uses the MCP endpoint of `hic serve`.

**Can I use it without an agent?** Yes. `hic list` and `hic describe <name>` show the analyses; `hic measure`,
`hic query` and `hic compare` run them and print the same result pages; `import hicrun` gives the same calls in
Python. `hic export` makes a standalone package (the export bundle) whose `reproduce.sh` reruns every call of a session.

**Does anything leave my machine?** HiCAgent sends nothing anywhere; it only downloads the images, genome files and
demo contact maps it names. Your agent sends what it reads (result pages, your question) to its model provider, as it would
without HiCAgent.

**Can I use a local model?** Yes: HiCAgent does not choose the model. Point your coding agent at the model you run
(for example Codex with a local OpenAI-compatible endpoint), or give `hic ask --model`.

**How much disk does it take?** The code is about 35 MB. Images, genome files and results grow with use: about 5.3 GB
after the demo in the light edition. `hic doctor --disk` shows what each part takes; `hic clean --dry-run` shows how
much `hic clean` can free (only what `hic` fetched and can fetch again).

**Where are my results?** In `./hic`, in the folder where you ran `hic` or started your agent: each project keeps
its own results, run log and sessions. `hic ui` run in that folder shows them; `hic doctor` names the folder.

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
when it asks, or start Codex with `--sandbox danger-full-access`. With Docker or Podman, Codex runs in its own sandbox.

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
