---
title: Running HiCAgent as a service
status: current
source: "src/hicrun/serve/; src/hicrun/mcp.py; src/hicrun/settings.py"
---

# Running HiCAgent as a service

`hic serve` runs one process on the machine that holds the data (and the images): a Submit page for people, an MCP
endpoint for agents on other machines, and a queue of headless agents. It binds to 127.0.0.1 and has no accounts; from
another machine, forward the port (`ssh -L 8765:127.0.0.1:8765 <server>`). If the port is taken it uses the next free
one and prints the address it chose.

```sh
hic serve                          # prints the address of the page and of the MCP endpoint
hic serve --print-mcp-config       # how to register the endpoint in Claude Code and Codex (add --port if it moved)
```

## Two ways to use it

**Hand the question over.** Type it on the Submit page, or call `hic_submit` from an agent. A headless agent on the
server (Claude Code or Codex, with the model you choose) answers it with HiCAgent. You get a session page and, when it
ends, the answer with what it rests on: the choices made, the problems to handle, the open forks, the figures worth
looking at. `hic_job` with `wait=50` waits for it; a long answer is read in parts with `from`.

**Run the analysis yourself.** Your own agent (for example Claude in an app on a laptop) finds an analysis with
`hic_list` and `hic_describe`, runs it with `hic_run` and reads the result. The server runs the command as an agent
with a shell would, so a long call is not ended by your agent's own shell timeout.

```text
hic_run  argv=["query", "boundary_comparison", "demo_rad21"]
         -> Session 20261209-160201-9a73, run 1: finished   (the call's result page: problems, choices, readings)
hic_run  session="20261209-160201-9a73"  argv=["measure", "insulation_profile", "demo_rad21"]
hic_result  call="last"      the whole result page of the last call
hic_problems                 every problem of the calls, once
```

`hic_run` runs `hic query`, `hic measure` and `hic compare` only. A call opens a session and returns its id; give the
user's question, word for word, to name it (without one the command line is the name), and give the session with the next
calls to keep them together. A call that is still running says so; ask again with `session`, `run` and `wait=50`.
When your agent has answered the user, `hic_run` with `session` and `answer` records the answer: the session page then shows
it beside the calls, with the report; a session whose answer is never recorded has its calls and no report.

What each way is for. A whole analysis (several calls, a figure, a report, a record of how the answer came) is done by
handing the question over: the headless agent has a shell on the server, so it can look at anything it needs, and its
conversation is recorded. With `hic_run` your agent runs single calls and gets back data and checks (readings, choices,
problems): it cannot run its own code on the server, because the server runs what its operator registered and nothing
more. To look further than a result page shows, take the results home (next section), or, if an exploration turns out to
be useful, make it a measure or a query in the library ([changing the library](assets.md)).

## Using it well

- **Register it.** `hic serve --print-mcp-config` prints the line for Claude Code and Codex. From another machine forward the
  port first (`ssh -L 8765:127.0.0.1:8765 <server>`); if you forward to a different local port, set `serve_public_url` so the
  links in the replies match.
- **Ask the question as the user asked it.** `hic_submit`'s `question` (and `hic_run`'s) is recorded as the session's
  question, so give it the question itself, not instructions about the tools. One question may ask for several analyses
  (two in one question ran in under four minutes).
- **Wait with `wait=50`.** A submitted question takes a few minutes to ten. Call `hic_job` with `wait=50` again until it
  ends; polling faster only fills the conversation. If your client ends the call at a shorter time, use a smaller `wait`.
- **Read a long answer in parts.** `hic_job` shows the first part of the answer and says where the rest starts
  (`hic_job id=<id> from=<n>`).
- **A follow-up is quick.** A call whose inputs, parameters and image were run before in the same work folder is reused, so a
  second question on the same data starts from the finished results.
- **Links are the server's.** A page or report link points at the server's address; read the results with the tools
  (`hic_result`, `hic_job`), or download the run.
- **Which way.** Hand the question over for a whole analysis; use `hic_run` to check one number or one reading. A call's
  arguments are `query <name> <dataset> key=value ...`, as on the command line.

## Taking the results home

- **Read a table.** `hic_result` with `page=files` lists what a call wrote (names, sizes, rows of a table); with `file=<name>`
  it returns a page of one table or text file, the header with every page, `from_row` to go on. Only tables, text and
  figures are read this way; a contact matrix stays on the server.
- **Get the figures.** `hic_result` with `file=<a .png>` returns a figure a call wrote as an image; `hic_job` with `figure=N`
  returns one of the figures of a finished job (its answer lists them).
- **Download the run.** `hic_job` gives the link `/export-<session>.zip` (also on the session page): the bundle
  `hic export <session> <folder> --zip` makes, with the result pages and tables, the scripts, the recorded inputs and the
  replay recipe. The server builds it when asked.

What your own agent does with these files on your side is not recorded by HiCAgent, like the thread between its calls.

## The tools

| Tool | What it does |
|---|---|
| `hic_list`, `hic_describe`, `hic_datasets`, `hic_samples`, `hic_methods` | Find and read analyses (their definitions, and with `code` the code behind them) and datasets (read-only; also `hic mcp` on a local machine). |
| `hic_history`, `hic_result`, `hic_problems`, `hic_settings` | Read what the calls did: result pages, the tables and figures a call wrote, problems, the laboratory's settings (read-only). |
| `hic_run` | Run `hic query`, `measure` or `compare` on the server, as a call of a chat session. |
| `hic_profiles`, `hic_submit`, `hic_job`, `hic_jobs`, `hic_cancel` | Hand a question to a headless agent: its profiles and datasets, submit, state and answer (with the download link and its figures), latest jobs, cancel. |

## What a remote agent can see, and what is recorded

A remote agent sees what a result page shows (readings, choices, problems, where the answer is), the definition pages
(`hic_describe` with `detail`, with their sources), the code behind an analysis (`hic_describe` with `code` and one
name: a measure's recipe or a query's script, numbered, in parts when long), the tables, text and figures a call wrote
(`hic_result` with `file`) and the datasets' registrations. It does not read other files on the server. That an agent needs the code to use an analysis is a sign that its definition page is
incomplete and should be fixed.

Every call that `hic_run` or a headless agent makes is a call of a session in the work folder, with its arguments, the
asset version and its results, and appears in `hic ui` and `hic export` like any other. What is not recorded is the
thread between the calls when your own agent runs the analysis: which calls to make, in what order, how to read them.
That stays in its own conversation, so such an analysis can be rerun call by call, but is not reproducible as a whole.
A question handed over is: the headless agent's transcript is part of its session.

## Settings

`hic settings` (or the Settings page of `hic ui`): `serve_max_jobs` (questions run at the same time, default 2),
`serve_asset_refs` (versions of the library the Submit page and `hic_submit` offer besides the running one; see
[changing the library](assets.md)) and `serve_public_url` (the address put in the links the tools return, when you
reach the server through a forward on another port).
