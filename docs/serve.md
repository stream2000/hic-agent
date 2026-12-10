---
title: Running as a service
status: current
source: "src/hicrun/serve/; src/hicrun/mcp.py; src/hicrun/settings.py; a session run through hic_run"
---

# Run HiCAgent as a service

`hic serve` runs one process on the machine that holds the data and the images: a Submit page for people, an MCP
endpoint for agents on other machines, and a queue of headless agents. Use it when the maps live on a shared server.

## Start it

```console
$ hic serve --port 18765
HiCAgent server at http://127.0.0.1:18765/ (settings: /settings.html, submit: /submit, MCP: /mcp)
To register the MCP endpoint (http://127.0.0.1:18765/mcp): hic serve --print-mcp-config --port 18765
```

Without `--port` it takes the `ui_port` setting, 8765.

It binds to 127.0.0.1 and has no accounts. From another machine, forward the port first:

```sh
ssh -L 8765:127.0.0.1:8765 <server>
```

If the port is taken it uses the next free one and says so. `hic serve --print-mcp-config` prints the lines that
register the endpoint:

```text
Claude Code:
  claude mcp add --transport http --scope user hicagent http://127.0.0.1:8765/mcp

Codex (~/.codex/config.toml):
  [mcp_servers.hicagent]
  url = "http://127.0.0.1:8765/mcp"
```

If you forward to a different local port, set `serve_public_url` so the links in the replies match.

## Two ways to use it

/// tab | Hand the question over

Type the question on the Submit page, or call `hic_submit` from an agent with the question as the user asked it. A
headless agent on the server (Claude Code or Codex, with the model you choose) answers it with HiCAgent. A first run
on large maps can take an hour or more (a rerun reuses every finished job). Call `hic_job` with `wait=50` again until
it ends, or come back to it later: the job goes on either way, and while it runs `hic_job` lists the calls made so
far. Polling faster only fills the conversation.
When it ends you get the answer with what it rests on: the choices made, the problems to handle, the open forks and
the figures worth looking at. A long answer is read in parts (`hic_job id=<id> from=<n>`).

Use this for a whole analysis: the headless agent has a shell on the server and its conversation is recorded.

///

/// tab | Run the analysis yourself

Your own agent (for example Claude in a desktop app) finds an analysis with `hic_list` and `hic_describe`, runs it
with `hic_run` and reads the result. `hic_run` runs `hic query`, `hic measure` and `hic compare` only, as an agent
with a shell would, so a long call is not ended by your agent's own time limit.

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

The first call opens a session and returns its id; give the user's question, word for word, to name it, and give the
session with the next calls to keep them together. A call still running says so: ask again with `session`, `run`
and `wait=50`. When your agent has answered, `hic_run` with `session` and `answer` records the answer beside the
calls.

Use this to check one number or one reading; your agent cannot run its own code on the server.

///

A follow-up is quick either way: a job that already ran in the same work folder is reused.

## Take the results home

| To | Use |
|---|---|
| list what a call wrote | `hic_result` with `page=files` (names, sizes, rows of each table) |
| read a table or a text file | `hic_result` with `file=<name>`: one page at a time, the header with every page, `from_row` to go on |
| get a figure | `hic_result` with `file=<a .png>`, or `hic_job` with `figure=N` for a finished job |
| download the whole run | the link `/export-<session>.zip` that `hic_job` and the session page give: the bundle `hic export --zip` makes |

A contact matrix stays on the server.

## What is recorded

Every call that `hic_run` or a headless agent makes is a call of a session in the work folder and appears in `hic ui`
and `hic export` like any other. A question handed over is reproducible as a whole: the headless agent's transcript
is part of its session. When your own agent runs the calls, the thread between them stays in its own conversation,
and the calls can be rerun one by one. A remote agent reads the result pages, the definition pages and code, the
files a call wrote and the registrations; no other file on the server.

## The tools

| Tool | What it does |
|---|---|
| `hic_list`, `hic_describe`, `hic_datasets`, `hic_samples`, `hic_methods` | find and read analyses and datasets (read-only) |
| `hic_history`, `hic_result`, `hic_problems`, `hic_settings` | read what the calls did: result pages, the tables and figures a call wrote, problems, the laboratory's settings |
| `hic_run` | run `hic query`, `measure` or `compare` on the server, as a call of a session |
| `hic_profiles`, `hic_submit`, `hic_job`, `hic_jobs`, `hic_cancel` | hand a question to a headless agent: profiles and datasets, submit, state and answer, latest jobs, cancel |

## Settings

Set with `hic settings set <key> <value> --reason "..."` or on the Settings page:

| Setting | What it sets |
|---|---|
| `serve_max_jobs` | questions run at the same time (default 2) |
| `serve_asset_refs` | library versions the Submit page and `hic_submit` offer besides the running one ([Defaults and the library](customize.md#change-the-library)) |
| `serve_public_url` | the address put in the links the tools return, when you reach the server through a forward on another port |

`hic serve --bind <address> --auth user:password` opens it to a network with HTTP basic authentication; there is no
account system, so prefer the SSH forward.

**Next:** [Coming back and replaying](reproduce.md).
