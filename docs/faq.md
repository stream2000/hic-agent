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

**Which commands does the agent run without asking?** In Claude Code and Codex: `hic list`, `describe`,
`datasets`, `samples`, `query`, `measure`, `compare`, `ledger`, `problems`, `wait`, `history`, `methods`, `guide`,
`doctor`, `register` and `session` (Claude Code reads the list from the skill, Codex from the rules file
`hic setup agents` writes, and runs them outside its sandbox). Anything else (`hic python`, `export`, `clean`,
`setup`, a script of its own) asks you first, as your permission settings say.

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
fails for a known reason, it prints one line with the reason and what to do. Each entry below says first what is going
on, then what to do; each block is marked **Say to the agent** or **You type**.

The most common ones:

| What you see | Entry |
|---|---|
| Codex says it cannot run `hic`, or writes its own code instead | [Codex cannot run hic](#codex-cannot-run-hic) |
| ssh dropped, or the terminal closed, while an analysis ran | [ssh dropped](#ssh-dropped) |
| The dataset list on a shared server is full of names you do not know | [Names you do not know](#dataset-names) |

### Your agent on the server

/// details | `claude: command not found`, or no coding agent on the server

No coding agent is installed in your account on the server. Install one in your home (no administrator needed), give
it the HiCAgent skill, and start it in your project folder. **You type:**

```sh
curl -fsSL https://claude.ai/install.sh | bash
hic setup agents
```

From a laptop, VS Code or Cursor Remote-SSH runs the agent on the server. Or keep the agent on your laptop and run
`hic serve` on the server ([From your laptop's app](serve.md#from-your-laptops-app)).

///

/// details | `hic doctor`: "not logged in (its login has expired, or was never made)"

The agent's login on the server has expired, so it cannot reach its model. `hic doctor` gives the command on the next
line; for Codex it is "On the server, as the account that runs hic, run codex login (or set OPENAI_API_KEY in the
profile's environment)", for Claude Code `claude auth login`. For `hic serve`, which runs the agent with nobody at the
keyboard, use `claude setup-token` and put the token in `CLAUDE_CODE_OAUTH_TOKEN` in the profile's environment. A
session page that says **needs action**, or a reply that starts "Needs action:", gives the same command; after it,
press Run again.

///

/// details | The agent does not use HiCAgent, or `hic doctor` says "skill outdated"

The agent learns about `hic` from the HiCAgent skill, a page it reads when it starts. The skill was linked before the
agent was installed, or an upgrade changed it. Close the agent; then **you type**, and start the agent again:

```sh
hic setup agents
```

///

/// details | Codex says it cannot run `hic`, or writes its own code instead
    attrs: {id: codex-cannot-run-hic}

Codex runs every command inside a closed-off area of its own (its sandbox), where `hic` cannot save its results (the
`./hic` folder in your project folder) or start its analyses. You see `[Errno 30] Read-only file system: '.../hic'`,
or Codex asks for approval before every `hic` call, or, run from a script (`codex exec`) where nobody can approve, it
writes analysis code of its own instead. `hic setup agents` gives Codex a rules file that lets hic's analysis
commands run outside the sandbox; nothing else changes. `hic doctor`'s line for Codex says whether the file is there.

Close Codex. **You type:**

```sh
hic setup agents
```

Then start Codex again in your project folder. Run from a script in a folder that is not a git repository, Codex
refuses to start ("Not inside a trusted directory"); add `--skip-git-repo-check`:

```sh
codex exec --skip-git-repo-check "Check the quality of my maps"
```

///

/// details | Codex: every command but `hic` fails ("bwrap: Creating new namespace failed")

Codex's sandbox needs a Linux feature (user namespaces) that some servers do not allow, Ubuntu 24.04 among them.
There `hic` still runs, but every other command fails, reading a result file included; `hic doctor` says so on such a
server. Start Codex without its sandbox there: it then runs commands with your own permissions, as you do in your
shell. This changes only your own Codex; no administrator is needed. **You type:**

```sh
codex --sandbox danger-full-access
```

///

### Install

/// details | `hic: command not found`

`~/.local/bin`, where the installer puts `hic`, is not on your PATH (you declined the installer's offer). Add this
line to your shell's startup file (`~/.bashrc`) and open a new terminal:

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

Every analysis runs in a container, and no program that runs them (Apptainer, Docker or Podman) works here. `hic
doctor` says so and prints the command that installs Apptainer in your home without root:

```sh
u=https://raw.githubusercontent.com/apptainer/apptainer/v1.5.5/tools
curl -fsSL $u/install-unprivileged.sh | bash -s - ~/.hicagent/apptainer
ln -sf ~/.hicagent/apptainer/bin/apptainer ~/.local/bin/
```

It needs `rpm2cpio` and `cpio`. `hic` takes the first engine that works, in the order Apptainer, Docker, Podman, or
the one named by `engine:` in the config.

///

/// details | Docker: "permission denied while trying to connect to the Docker daemon socket"

Your account may not use Docker: it is not in the `docker` group. An administrator adds it; or use Apptainer or
Podman, which need no group.

///

/// details | Not enough disk

Before a large download `hic` prints its size and the free space where it goes, and stops when there is not enough.
Converting an image for Apptainer needs about five times the download, loading it into Docker or Podman about four
times. Move the images to a larger disk with `hic setup config --set images=/data/sif`; free space with `hic clean`
(only what `hic` downloaded and can download again). An interrupted download goes on at the next use.

///

### From your laptop

/// details | `bind [127.0.0.1]:8765: Address already in use`

Something on your laptop already uses port 8765. Use another local port for the tunnel and register the endpoint on
that port; the links in the server's replies follow the port your agent reached it on. **You type**, on the laptop:

```sh
ssh -N -L 8831:127.0.0.1:8765 you@labserver
claude mcp add --transport http --scope user hicagent http://127.0.0.1:8831/mcp   # once
```

///

/// details | The pages or the tools stop answering

The tunnel closed (the laptop slept, or the app restarted and took the tunnel with it). Open it again (the same
`ssh -N -L ...` line); the server and its jobs went on, and your agent picks a job up where it is.

///

/// details | The HiCAgent tools show up in every Claude Code session

`claude mcp add --scope user` registers the endpoint for all your projects. When you no longer use it:

```sh
claude mcp remove --scope user hicagent
```

///

/// details | The agent cannot read a file on the server ("The run environment could not access ...")

Your laptop's agent reads nothing on the server by itself. Ask it to hand the question over with the file: "Give my
sample sheet /data/project/samples.tsv to the agent on the server with the question". The server's agent reads it as
it is. Tables of a finished call come back through the agent, or in the session's zip download.

///

/// details | My question waits: "Waiting in the queue: 2 queued question(s) before it ..."

By default `hic serve` starts every question when it is submitted. A queue exists only when the server's owner set a
limit (`serve_max_jobs`); then the reply and the session page say how many questions it waits behind and how many run,
and it starts by itself when one ends. The owner lifts the limit with `hic settings set serve_max_jobs 0 --reason "..."`.

///

/// details | Other people on the server can reach my `hic serve`

It listens on 127.0.0.1, which every account logged in to the server can reach, not only your tunnel, and the agent
that answers a handed-over question runs as you, with your rights on the server: whoever reaches it can have that agent
read or change what your account can. On a machine you share, start it with a password: `hic serve --auth
USER:PASSWORD` ([Start it](serve.md#start-it)).

///

### Registering your maps

/// details | `no .mcool, .cool or .hic file in it or under it`, or `supply one or more distinct contact-map files`

The folder you named holds no contact map, in it or in any folder below it, or the same file was named twice. Give
the folder the pipeline wrote (for CustardPy, the folder that holds one folder per sample) or the map files
themselves. **Say to the agent**, for example:

```text
Register the maps under /data/CustardPyResults/Cooler_hg38 as rpe.
```

///

/// details | Every sample is its own condition: "the sample names read as replicates of fewer conditions ..."

The sample names look like replicates of fewer conditions (`Hap1-A`, `Hap1-B`, `Hap1-C`; `Control_1`, `Control_3`),
but `hic register` does not group them on its own: it registers each sample as its own condition and prints the line
that would group them (`hic register <name> --condition Hap1-A=Hap1 ... --replicate Hap1-A=1 ...`). Check the
grouping and say whether the replicates are biological or technical. **Say to the agent**, for example:

```text
Yes, Hap1-A/B/C are biological replicates of WT; register them that way.
```

Only names of the form `<condition>_rep<N>` give the condition and the replicate by themselves. A `--condition` that
names no sample is refused with the sample names.

///

/// details | The dataset list is full of names I do not recognise
    attrs: {id: dataset-names}

On a shared `hic serve` everyone sees every dataset: there are no accounts. A question handed over with map files
registers them under a name taken from their folders (for CustardPy output, the study folder above
`CustardPyResults`, such as `GSE95015_Haarhuis`), or uses the dataset that already holds exactly those maps. Each
dataset records the paths of its maps, so the agent can tell you which are yours. **Say to the agent:**

```text
Which datasets hold my maps under /data/project? Register them as hap1_wapl if none does, and use that from now on.
```

///

/// details | `assembly unknown (the files do not record it ...)`

The maps do not say which genome they were aligned to. The line ends with the command that gives it, for example
`hic register rad21 --assembly mm10`. Tell the agent the genome ("they are mm10").

///

/// details | `dataset 'rpe' is already registered with other files`

The name is taken by other maps. "Registering the same files again updates it; for other files choose another name."
To change a condition, a replicate or the genome, tell the agent; it registers the same files again with what
changes.

///

/// details | The pages say the units are unknown

A comparison counts independent samples (its "units"; the session page shows them in the design line of a result).
Nobody said whether the replicates are biological or technical, so each library counts as one. Tell the agent which
("the replicates are biological"); it registers them again with `--replicates biological` or `technical`.

///

/// details | A condition or parameter is refused

A condition name the dataset does not have is refused with every condition and its samples. A query (an analysis of
several steps, as `hic list` shows them) takes only the parameters on its `hic describe <name> --detail` page; an
unknown name is refused with the valid ones. The agent reads the refusal and corrects the call.

///

### Long runs

/// details | The first run takes tens of minutes

A first analysis on whole-genome maps computes every job: from minutes to an hour. A rerun, or a follow-up that needs
the same jobs, reuses them. On a shared machine, tell the agent how many cores to use ("use at most 16 cores"); it
gives `cores=16` to its calls.

///

/// details | The terminal closed or ssh dropped during a call
    attrs: {id: ssh-dropped}

The analysis goes on: a closed terminal, a dropped connection or a stopped agent ends the waiting, not the computing.
What is lost is the conversation, unless the agent ran inside `tmux` or `screen`. Log in again, `cd` to the same
project folder and start the agent there (the session is listed in `hic history`, and `hic ui` shows it). **Say to
the agent:**

```text
Pick up the analysis that was running and give me its result.
```

It finds the running call and waits for it. Next time, start the agent inside `tmux`, so the conversation itself
survives a dropped connection (some servers also stop everything you started when you log out). **You type:**

```sh
tmux new -s hic       # then start the agent in it; after a dropped connection, log in and:
tmux attach -t hic
```

///

/// details | `hic: call <id> stopped (Ctrl-C)`

Ctrl-C stops a call. Ask for the same analysis again: the jobs that had finished are reused.

///

/// details | A call takes longer than my agent's shell allows

A query can take 30 minutes or more on large maps, longer than an agent's shell command may run. The agent starts the
call in its shell's background mode and runs `hic wait`, which prints a line when the call moves on and then the
result page. If the agent stopped waiting, say "wait for the running call"; a call whose shell was stopped goes on.

///

### Results

/// details | Where are my results?

In `./hic` of the folder where you started the agent: `hic ui` there shows each session (question, answer, calls,
figures); each session's folder, `hic/sessions/<id>/`, has a README of what is where.

///

/// details | The session page has no figures

Each call draws the library's figure of its analysis when it ends: it is on the call's page and in the session's
Figures as soon as the call ends. The overview's figures, with what to look for in each, come with the report, made
when the agent records its answer: reload the page after the answer; if the agent did not record one, ask it to. A
call with no figure ran an analysis the library draws none for (`hic figure list` names those it draws).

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

The maps were sequenced to different depths, and this reading depends on depth. The result page's Choices line gives
the call that reads the maps at equal depth. Ask the agent to run it before you rest a claim on that reading.

///

**Next:** [Commands](commands.md), or the full [configuration](../CONFIG.md).
