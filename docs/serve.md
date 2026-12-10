---
title: From your laptop, or as a service
status: current
source: "src/hicrun/serve/; src/hicrun/mcp.py; src/hicrun/session_folder.py; src/hicrun/ui/; src/hicrun/settings.py; a session run through hic_run"
---

# From your laptop, or as a service

`hic serve` runs one process on the machine that holds the data and the images: web pages (a Submit page, the page
of every session), an MCP endpoint for the agent in the app on your laptop, and a queue of headless agents. The
pages and the endpoint share one port, so one SSH tunnel serves both. Use it when the contact maps live on a shared
server.

## Start it

```console
$ hic serve
HiCAgent server at http://127.0.0.1:8765/  (pages /, submit /submit, agents /mcp)
From a laptop: https://hicagent.japaneast.cloudapp.azure.com/docs/serve.html#from-your-laptops-app; hic serve --print-mcp-config prints the lines for this machine
```

The port is the `ui_port` setting, 8765, or `--port`; if the port is taken it uses the next free one and prints that
one. It binds to 127.0.0.1 and has no accounts. If you forward to a different local port, set `serve_public_url` so
the links in the replies match.

/// details | A shared machine, a password, opening it to a network, keeping it running

To open it to a network instead, give an address to listen on and a user and password:

```sh
hic serve --bind 0.0.0.0 --auth USER:PASSWORD
```

This is HTTP basic authentication, which only keeps out an accidental visitor; there is no account system, so prefer
the SSH tunnel.

On 127.0.0.1 the server is reachable by every user logged in to this machine, not only by your tunnel, and a
handed-over question runs your agent with its login (see "The headless agent's own code"). On a machine you share,
start it with a password (`hic serve --auth USER:PASSWORD`); an MCP client then sends it as a header, for example
`claude mcp add --transport http --header "Authorization: Basic <base64 of USER:PASSWORD>" ...`.

The server keeps its results in `./hic` of the folder it starts in (`--work` names another). To keep it
running after you log out, start it as a user service, for example
`systemd-run --user --unit=hic-serve hic serve --port 8765`. `--print-mcp-config` prints the lines for the port you
give it (`--port`, as `hic serve` printed it when the default port was taken).

///

## From your laptop's app {#from-your-laptops-app}

HiCAgent is installed on the server that holds the maps, and `hic serve` runs there. Whoever started it runs
`hic serve --print-mcp-config` on the server: it prints the three steps with that machine's user, name and port, to
pass on as they are.

```console
$ hic serve --print-mcp-config
From your laptop: one tunnel serves both the pages, in your browser, and /mcp, for your agent.
  1. Open it and keep it open while you work (the name you ssh to, if it is another):
       ssh -N -L 8765:127.0.0.1:8765 ana@labserver
     The pages are then at http://127.0.0.1:8765/ (New question, and every session page your agent links to).
  2. Register the endpoint in your agent, once:
       Claude Code:  claude mcp add --transport http --scope user hicagent http://127.0.0.1:8765/mcp
       Codex:        codex mcp add hicagent --url http://127.0.0.1:8765/mcp
       Claude app:   claude_desktop_config.json (needs Node):  {"mcpServers": {"hicagent": {"command": "npx", "args": ["-y", "mcp-remote", "http://127.0.0.1:8765/mcp"]}}}
  3. Ask it: "What can I do with this?", or a question about your maps on the server, with their paths there.
```

1. **The tunnel.** `ssh -N -L <port>:127.0.0.1:<port> <you>@<server>` on the laptop, left open while you work.
   Through it the pages open in your browser at `http://127.0.0.1:<port>/`.
2. **The endpoint, once.** `claude mcp add --transport http --scope user hicagent http://127.0.0.1:<port>/mcp` for
   Claude Code, `codex mcp add hicagent --url ...` for Codex. The Claude desktop app reads only local commands from
   `claude_desktop_config.json`, so it reaches the endpoint through `mcp-remote` (it needs Node on the laptop).
3. **Ask.** For example: "What can I do with this?", or a question about maps that are on the server, giving their
   paths there.

/// details | Questions to ask once connected

- Do A/B compartments change between two conditions, and how strong is their separation?
- Are TAD boundaries lost, gained or weakened?
- Do loops change, and where?
- How do contacts fall with distance, P(s)?
- Are the replicates reproducible; could a difference be a library batch?
- Show a region: each condition's map, their ratio, the tracks under them.

///

An agent run on the server itself can do more than one in your laptop's app ([Install](install.md) compares the
routes). Nothing else is installed on the laptop and nothing is read there. Your agent cannot read the server's files or run
code there. It registers your maps with `hic_run` (the paths are the server's), then either runs single analyses
itself with `hic_run` or hands the whole question to an agent on the server with `hic_submit`. Each finished run
gives a link to its result page, with the figures: it opens in your browser through the same tunnel. A session also
downloads as a zip, for your agent to work on the tables with its own code.

/// details | Which agent and model answer a handed-over question (profiles)

When the agent hands a question over, the server's agent and model are those of a profile, listed in `profiles.yaml`
beside the config file (with none, each logged-in agent is a profile of its default model):

```yaml
profiles:
  - name: Claude Code · Opus
    harness: claude          # or codex
    model: claude-opus-5-5
  - name: Codex · Sol
    harness: codex
    env:                     # handed to the agent, never recorded; file: reads a value from a file
      CODEX_HOME: /home/lab/.codex-gateway
```

The agents are logged in on the server as the user who runs `hic serve`. `hic_profiles` lists the
profiles the server's administrator set up (each an agent and its model, and whether it runs code of its own here),
and `hic_submit profile=<name>` picks one.
Your own agent keeps its own model setting.

///

## The pages

A bar across the top leads to Sessions (every question asked here, the running ones first), Datasets and Analyses; on
the right, New question opens the Submit page, then Settings. A session's page has its summary card, the list of its
sections (Overview, Figures, Calls, Files, Log) and its calls on the left, what the answer rests on and the agent's
log step by step: [The session page](results.md#the-session-page).

## Two ways to use it

/// tab | Hand the question over

Click New question at the top of the pages and type the question, or call `hic_submit` from an agent with the
question as the user asked it. A headless agent on the server (Claude Code or Codex, with the model you choose) answers
it with HiCAgent. A first run on large maps can take an hour or more (a rerun reuses every finished job). Call
`hic_job` with `wait=50` again until it ends, or come back to it later: the job goes on either way, and while it runs
`hic_job` lists the calls made so far. Polling faster only fills the conversation.
When it ends you get the answer with what it rests on: how each data-dependent choice was settled, the problems to
handle, the choices left open (open forks) and the figures worth looking at. A long answer is read in parts (`hic_job id=<id> from=<n>`).

Use this for a whole analysis: the headless agent works on the server as the evaluation runs it, with hic and with
code of its own (a figure, a table) in a sandbox, and its conversation is recorded.

**The model and the own code.** The Submit page has a Model list beside Agent: the models the chosen profile's agent
can use here, the profile's default first, and other… for any full model id (`hic_submit model=`; `hic_profiles` lists
the same). hic keeps no list of model names: they are read from the agent and its configuration (a profile's own
gateway, when it answers `/v1/models`; Codex's model catalog, `codex debug models`; Claude Code's aliases, as its
`--help` names them). A name the agent rejects fails the job at once, with the agent's own message on the page and in
`hic_job`. A profile whose agent cannot start here (not logged in, its sandbox does not start) is shown as unavailable,
with the reason and the fix, and `hic_submit` refuses it the same way; a job that could not start shows Needs action
with the fix, and Run again after it. Under
Advanced, Own code offers the modes that can run on this machine (`hic_submit own_code=`; empty is the profile's
setting); what each mode means and who may choose it are in
[The headless agent's own code](#the-headless-agents-own-code). The agent, the model and the own-code mode a job ran
with are recorded and shown in its page's summary card and the line under it, and Run again starts from them. An agent
working through the tools leaves both out unless you ask for one.

///

//// tab | Run the analysis yourself

Your own agent (for example Claude in a desktop app) finds an analysis with `hic_list` and `hic_describe`, runs it
with `hic_run` and reads the result. `hic_run` runs `hic query`, `hic measure`, `hic compare` and `hic register`
only, as an agent with a shell would, so a long call is not ended by your agent's own time limit.

/// details | A whole exchange, call by call

```text
hic_run  argv=["measure", "decay_slope", "demo_rad21"]
         question="Does the slope of P(s) change after cohesin loss?"
-> Session 20261210-100710-1923, run 1: still running. Wait with hic_run(session="20261210-100710-1923", run=1, wait=50).

hic_run  session="20261210-100710-1923"  run=1  wait=50
-> Session 20261210-100710-1923, run 1: finished

   # measure decay_slope: 1 problem
   2 samples at 10 kb. Folder: ~/my-project/hic/decay_slope/69f2107252
   ## Problems
   1. Design (one unit a condition, 2 of 2 conditions: UT, IAA). …
   ## Choices
   chroms=all_nuclear (default, a decision); slope_ranges = auto: 100000-1000000, 1000000-10000000 (tail start 97735986 bp) in every one of 2 samples …
   ## Result
   | slope_1 (main: the combined slope over the first range (range_1), by default the loop scale (0.1-1 Mb)) | condition=UT -1.12 (cis_far_over_trans_1 570), condition=IAA -1.07 (cis_far_over_trans_1 390) |
   …

hic_run  session="20261210-100710-1923"  answer="The loop-scale slope of P(s) is -1.12 untreated and -1.07 …"
-> Session 20261210-100710-1923: answer recorded (1 call(s)); its report is made
```

///

The first call opens a session and returns its id; give the user's question, word for word, to name it, and give the
session with the next calls to keep them together. A call still running says so: ask again with `session`, `run`
and `wait=50`. When your agent has answered, `hic_run` with `session` and `answer` records the answer beside the
calls.

Use this to check one number or one value. Your agent runs single calls and gets back data and checks (values,
choices, problems); it cannot run its own code on the server, which runs only the commands above. To look further
than a result page shows, take the results home (next section); a whole analysis with figures and code of its own is
handed over ([The headless agent's own code](#the-headless-agents-own-code)).

////

A follow-up is quick either way: a job that already ran in the same project folder is reused.

## Take the results home

| To | Use |
|---|---|
| list what a call wrote | `hic_result` with `page=files`: its files and its jobs' and steps' tables and figures (names, sizes, rows of each table; paths relative to the server's `./hic`, as in every reply) |
| read a table or a text file | `hic_result` with `file=<name>`: one page at a time, the header with every page, `from_row` to go on |
| get a figure | `hic_result` with `file=<a .png>`, or `hic_job` with `figure=N` for a finished job |
| see the result page and its figures | the page link that `hic_job` and a finished `hic_run` give, opened in your browser through the tunnel |
| download the whole run | the link `/export-<session>.zip` that `hic_job`, a finished `hic_run` and the session page (Download) give: the standalone package (the export bundle) `hic export --zip` makes. It unpacks to the session folder's layout with its README on top, beside the result pages, the recorded inputs and the replay recipe |
| work on the server | the folder each reply ends with ("Folder on the server"), the same folder as "On the server" in the session page's summary card |

A contact map stays on the server.

### Looking at the files of a session

Files, in a session page's list, shows its folder as the README does (scripts, figures, tables, the report, the log)
and each call's files (its result page, tables and figures, its jobs' tables). A file opens by its kind, read-only:
a picture is shown (`figures/` as a grid), code and logs as text with line numbers, a table's first 200 rows with its
row count, Markdown rendered; anything else gives its size and a download link. Only the files these lists hold are
opened, as `hic_result` reads them. `hic ui` has the same view.

![The files of a session: the folder's README, the agent's script, figures and tables, and the calls' files](images/files-view.png)

## What is recorded

Every call that `hic_run` or a headless agent makes is a call of a session in the server's `./hic` and appears in
`hic ui` and `hic export` like any other. A session's folder, `./hic/sessions/<id>/`, has one layout:

| In the folder | What it holds |
|---|---|
| `README.md` | what is where: the question, agent, model, own-code mode and when; the answer, each hic call with its folder in `./hic` and its result, each script with what it reads and writes, each figure and table; the two ways to run it again. hic writes it from the record when the session ends; no model wrote it |
| `answer.md` | the answer |
| `scripts/`, `figures/`, `tables/` | the headless agent's own code and what it made (its prompt gives it this layout; a file left at the top is moved into place at the end, and the README says so) |
| `report/` | the session's report (`hic report`) |
| `log/` | `prompt.md`, `transcript.jsonl`, `hic-ask.log`, `agent.stderr`; `runs/` for `hic_run`'s calls |
| `session.json` | the record |

hic's own results stay in `./hic`, where the README points. A session from before this layout is read as it is. A
question handed over is reproducible as a whole: the headless agent's transcript
is part of its session. When your own agent runs the calls, the thread between them stays in its own conversation,
and the calls can be rerun one by one. A remote agent reads the result pages, the definition pages and code, the
files a call wrote and the dataset files; no other file on the server.

## The tools

| Tool | What it does |
|---|---|
| `hic_list`, `hic_describe`, `hic_datasets`, `hic_samples` | find and read analyses and datasets (read-only) |
| `hic_history`, `hic_result`, `hic_problems`, `hic_methods` | read what the calls and jobs did: sessions and calls, result pages, the tables and figures a call wrote, problems, a methods draft |
| `hic_run` | run `hic query`, `measure`, `compare` or `register` on the server, as a call of a session; `argv=["guide"]` returns the guide |
| `hic_profiles`, `hic_submit`, `hic_job`, `hic_cancel` | hand a question to a headless agent: profiles, submit, state and answer, cancel (`hic_cancel` with a `hic_run` session stops its calls) |

Your agent reads as the local skill does, what it needs when it needs it. In every conversation it gets a few lines
(what HiCAgent is, that it is not on the server, the guide to read before the first analysis, the page link) and one
or two sentences a tool. Before its first analysis it reads the guide, `hic_run argv=["guide"]`: the guide an agent on
the server reads (`hic guide`), after a short part that maps each command to a tool. Each reply says the next step where there is one: how to register a dataset that is not
there, how to give an assembly the files do not record, how to wait for a run.

## The headless agent's own code

The agent that answers a handed-over question is the agent the evaluation measures, Claude Code or Codex as the
profile says: it runs hic and code of its own, and a sandbox keeps it safe, the same Apptainer sandbox the evaluation
runs both in. Claude Code runs with its permission prompts skipped, Codex with full access and no approvals, inside a
private root (a temporary folder only you can read, removed when the run ends). It sees, read-write, the server's `./hic`
(its session folder is in it), the images and the references (fetched or built on first need, as outside), the
folder of the dataset files and the download folder (`data`), so it registers maps itself, a public URL included; read-only, hic,
the asset set and the files the datasets name. A file elsewhere on the server is visible only when it is
registered or given with the question. Its own Python scripts run in one of the images; the nested job containers
start inside it as they do outside. A Codex profile's `env` may name a `CODEX_HOME` (a gateway's `config.toml` and
the model catalog it names): it is bound into the sandbox.

/// details | The sandbox, the login inside it, machines without Apptainer, per-profile modes

The agent's login is in the sandbox: its credentials file is bound into its home, and a profile's `env` (an API key)
is in its environment, so whoever may submit a question can have the agent print them. On a lab server with no
accounts that is the same trust as the shell; bind `hic serve` to a network only for people you would give that login.
Only hic's, Anthropic's and the shell-timeout variables, the proxies and the profile's own keys go into the sandbox.

When the run ends, however it ends, any hic call the agent left running is stopped (the session records which), as
nobody reads it any more; a rerun reuses its finished jobs.

Where Apptainer does not run the jobs (a Mac, a Docker-only machine), there is no such sandbox: headless Claude Code
runs hic's analysis commands and the reading commands only, and Codex runs in its own workspace sandbox, from which
Docker or Podman start the jobs. `hic doctor` (Own code) says which, and so does the `access:` line of each run
(`own code off (no sandbox here): ...`). On an Apptainer host where no sandbox starts, Codex is refused. The operator can
change this per profile in `profiles.yaml` (beside the config file), the same for both: `own_code: off` keeps a
profile to the restricted way everywhere, and `own_code: host` skips the permission prompts (Codex: full access) with
no sandbox, at the operator's risk. A profile with no `own_code` takes the mode chosen at submit
([Hand the question over](#two-ways-to-use-it)), and a mode that cannot run on this machine is refused there with the
reason; a profile with `own_code` set keeps it and refuses another value, which is how an operator removes a mode for
everyone. With no accounts, anyone who can reach the server can submit a question with `own_code=host`; `--auth`
([Start it](#start-it)) limits that to those who have the password.

///

## Settings

Set with `hic settings set <key> <value> --reason "..."` or on the Settings page:

| Setting | What it sets |
|---|---|
| `serve_max_jobs` | questions run at the same time (default 2) |
| `serve_asset_refs` | library versions the Submit page and `hic_submit` offer besides the running one ([Defaults and the library](customize.md#change-the-library)) |
| `serve_public_url` | the address put in the links the tools return, when you reach the server through a forward on another port |

**Next:** [Coming back and replaying](reproduce.md).
