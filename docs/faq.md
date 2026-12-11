---
title: FAQ and troubleshooting
status: current
source: "src/hicrun/setup/doctor.py; src/hicrun/setup/start.py; src/hicrun/register.py; src/hicrun/detach.py; src/hicrun/clean.py; src/hicrun/setup/ask.py; src/hicrun/serve/; the trials of 12-10"
---

# FAQ and troubleshooting

Quick answers, then [troubleshooting](#troubleshooting) by symptom.

## Questions

**Which agents work with it?** Any coding agent that can run shell commands. The installer links the HiCAgent skill
into Claude Code, Codex, Gemini CLI and Antigravity; `hic ask` starts Claude Code or Codex. An agent that takes tools
only from MCP uses the MCP endpoint of `hic serve`. The paper's runs used Codex with GPT-6.2 Sol and with a local
Qwen4-35B.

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

## Troubleshooting {#troubleshooting}

Most trouble comes before the first analysis, from the coding agent itself. If your agent starts and answers on the
server, you are in good shape. When something is wrong and you do not know what, say to the agent:

```text
Run hic doctor and do what its lines say.
```

or run `hic doctor` yourself: each line that is not ready ends with the command that fixes it. When a `hic` command
fails for a known reason, it prints one line with the reason and what to do (`--debug` shows the whole traceback).
Below, symptom first, grouped by where you are.

### Your agent on the server

/// details | `claude: command not found`, or no coding agent on the server

Install one in your home, no root, then give it the skill and start it in your project folder:

```sh
curl -fsSL https://claude.ai/install.sh | bash
hic setup agents
```

From a laptop, VS Code or Cursor Remote-SSH runs the agent on the server. Or keep the agent on your laptop and run
`hic serve` on the server ([From your laptop's app](serve.md#from-your-laptops-app)).

///

/// details | `hic doctor`: "not logged in (its login has expired, or was never made)"

The agent's login on the server has expired. `hic doctor` gives the fix on the next line, for example for Codex:
"On the server, as the account that runs hic, run codex login (or set OPENAI_API_KEY in the profile's environment)".
For Claude Code it is `claude auth login`; for `hic serve`, which runs unattended, `claude setup-token` and
`CLAUDE_CODE_OAUTH_TOKEN` in the profile's environment. A session page that says **needs action**, or a `hic_job`
reply that starts "Needs action:", gives the same fix; then press Run again.

///

/// details | The agent does not use HiCAgent, or `hic doctor` says "skill outdated"

The skill was linked before the agent was installed, or an upgrade changed it. Link it again and start the agent
again (it reads the skill when it starts):

```sh
hic setup agents
```

///

/// details | Codex: "The server's shell sandbox failed before any command ran"

Codex's own sandbox needs user namespaces, which some servers do not allow (Ubuntu 24.04 by default); there it cannot
run any command and does not ask for approval. `hic doctor`'s Next line says so: "Codex's own sandbox cannot start on
this machine (it needs user namespaces): start it with codex --sandbox danger-full-access". Where the sandbox does
start, Codex asks before running `hic` outside it (an analysis starts containers): approve it. `hic ask` and
`hic serve` run Codex in HiCAgent's own Apptainer sandbox instead.

///

/// details | A run with Codex ends at once: "Codex does not start in the Apptainer sandbox"

An older install could not start Codex installed with npm inside the sandbox (exit 127). Run the install
line again to upgrade. If it still happens, `hic doctor`'s Own code line says why; give it to the server's
administrator, and meanwhile use Claude Code (`hic ask --agent claude`).

///

### Install

/// details | `hic: command not found`

`~/.local/bin` is not on your PATH (you declined the installer's offer). Add it to your shell's startup file:

```sh
export PATH="$HOME/.local/bin:$PATH"
```

///

/// details | `~/.local/bin/hic: ... No such file or directory`

The `hic` command points to an earlier install whose folder is gone (for example a test install with `--prefix`). Run
the install line again; it writes the command anew:

```sh
curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh | bash
```

///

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

/// details | Docker: "permission denied while trying to connect to the Docker daemon socket"

Your account is not in the `docker` group; an administrator adds it. Or use Apptainer or Podman, which need no group.

///

/// details | Not enough disk

Before a large download `hic` prints its size and the free space where it goes, and stops with the setting to change
when there is not enough. An Apptainer conversion of a registry image needs about five times the download, a Docker
or Podman load about four times, in the engine's store. Move the images elsewhere with
`hic setup config --set images=/data/sif`; free space with `hic clean`. An interrupted download goes on at the next
use.

///

### From your laptop

/// details | `bind [127.0.0.1]:8765: Address already in use`

Something on your laptop already uses port 8765. Use another local port for the tunnel and the endpoint, and tell the
server the address you use, so the links in its replies match:

```sh
ssh -N -L 8831:127.0.0.1:8765 you@labserver                                          # on the laptop
claude mcp add --transport http --scope user hicagent http://127.0.0.1:8831/mcp       # on the laptop, once
hic settings set serve_public_url http://127.0.0.1:8831 --reason "laptop tunnel port"  # on the server
```

///

/// details | The pages or the tools stop answering

The tunnel closed (the laptop slept, or the app restarted and took the tunnel with it). Open it again; the server and
its jobs went on, and `hic_job` picks a job up where it is.

///

/// details | The HiCAgent tools show up in every Claude Code session

`claude mcp add --scope user` registers the endpoint for all your projects. When you no longer use it:

```sh
claude mcp remove --scope user hicagent
```

///

/// details | The agent cannot read a file on the server ("The run environment could not access ...")

Your laptop's agent reads nothing on the server by itself. Give a sample sheet, a gene table or a folder of them to
`hic_submit` as `data`: the server's agent reads it as it is. Tables of a finished call come through `hic_result`, or
in the session's zip download.

///

/// details | Other people on the server can reach my `hic serve`

It listens on 127.0.0.1, which every account logged in to the server can reach, not only your tunnel. Start it with a
password: `hic serve --auth USER:PASSWORD` ([Start it](serve.md#start-it)).

///

### Registering your maps

/// details | `hic register: supply one or more distinct contact-map files`

A folder was given, or one file twice. Give the map files; for CustardPy output, the one file in each sample folder:

```sh
hic register rpe <CustardPyResults>/Cooler_hg38/*/cool/contact.bwa.q30.mcool
```

///

/// details | `Control_1: condition 'Control_1'` and `replicate unassigned`

Only names of the form `<condition>_rep<N>` give the condition and the replicate. Tell the agent which map is which
condition and replicate; it registers them again with `--condition` and `--replicate`.

///

/// details | `assembly unknown (the files do not record it ...)`

The line ends with the command that gives it, for example `hic register rad21 --assembly mm10`. Tell the agent the
genome, or run that line.

///

/// details | `dataset 'rpe' is already registered with other files`

"Registering the same files again updates it; for other files choose another name." To change a condition, a
replicate or the genome, register the same files again with what changes.

///

/// details | The pages say the units are unknown

Nobody said whether the replicates are biological or technical. Tell the agent (it asks you before it compares
conditions); it registers them again with `--replicates biological` or `technical`.

///

/// details | A condition or parameter is refused

A condition name the dataset does not have is refused with every condition and its samples. A composite analysis
takes only the parameters on its `hic describe <name> --detail` page; an unknown name is refused with the valid ones.

///

### Long runs

/// details | The first run takes tens of minutes

A first analysis on whole-genome maps computes every job: from minutes to an hour. A rerun, or a follow-up that needs
the same jobs, reuses them. On a shared machine, `cores=<n>` on a call (or `cores:` in the config) caps what it uses.

///

/// details | The terminal closed or ssh dropped during a call

The call goes on: a closed terminal, a dropped connection or a stopped agent ends the waiting, not the computing.
`hic wait <call id>` picks it up (`hic history` lists the calls). On a server whose logind kills a user's processes at
logout (`KillUserProcesses=yes`), start your agent inside `tmux` or `screen`.

///

/// details | `hic: call <id> stopped (Ctrl-C)`

Ctrl-C stops a call. The same command again reuses the jobs that had finished.

///

/// details | A call takes longer than my agent's shell allows

A composite analysis can take 30 minutes or more on large maps. The agent starts the call in its shell's background
mode and runs `hic wait`, which prints a line when the call moves on and then the result page. A call whose shell
is killed goes on: `hic wait <call id>` picks it up from a new shell. Calling again with the same inputs
and parameters reuses the finished jobs.

///

### Results

/// details | Where are my results?

In `./hic` of the folder where you started the agent: `hic ui` there shows each session (question, answer, calls,
figures); each session's folder, `hic/sessions/<id>/`, has a README of what is where.

///

/// details | The session page has no figures

The figures are drawn when the agent records its answer. Reload the page after the answer; if the agent did not
record one, ask it to.

///

/// details | Which sample is which in the downloaded tables

In a session's zip, each table is named `call-<n>-<analysis>-<sample>-<table>`: read the sample from the name, not from
the file's order.

///

/// details | "One unit a condition": no p-value

With one map per condition, nothing can be tested: the numbers are differences between these maps, by design. With
two or more biological replicates per condition, the same calls test between conditions.

///

/// details | "maps differ in depth ... rerun with depth_draws=1"

The Choices line gives the call that reads the maps at equal depth. Ask the agent to run it before resting a claim on
that reading.

///

**Next:** [Commands](commands.md), or the full [configuration](../CONFIG.md).
