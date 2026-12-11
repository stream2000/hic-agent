---
name: hicagent
description: "Verified Hi-C and Micro-C analyses through the `hic` command, on .mcool, .cool and .hic contact maps: A/B compartments and their change, TADs and boundaries (insulation), loops (dots, HiCCUPS), contact decay P(s), differential contacts, replicate reproducibility (SCC), comparing two samples or conditions. Each call runs a standard tool in a registered container image and prints a page with its problems and decisions. Use it for any question about Hi-C contact maps, before writing your own analysis code."
allowed-tools: Bash(hic), Bash(hic list), Bash(hic list *), Bash(hic describe), Bash(hic describe *), Bash(hic datasets), Bash(hic datasets *), Bash(hic samples), Bash(hic samples *), Bash(hic query), Bash(hic query *), Bash(hic measure), Bash(hic measure *), Bash(hic compare), Bash(hic compare *), Bash(hic ledger), Bash(hic ledger *), Bash(hic problems), Bash(hic problems *), Bash(hic wait), Bash(hic wait *), Bash(hic history), Bash(hic history *), Bash(hic methods), Bash(hic methods *), Bash(hic guide), Bash(hic guide *), Bash(hic doctor), Bash(hic doctor *), Bash(hic register), Bash(hic register *), Bash(hic session), Bash(hic session *)
---

# Verified Hi-C analyses: `hic` and `import hicrun`

This library provides verified Hi-C analyses backed by standard tools in registered container images. Use it before writing your own code for the same analysis.

**Before your first `hic` call, run `hic guide` and read it whole**: how to find the analysis, how to read the page
every call prints (problems, choices, readings side by side, forks), the Python API. This skill is only its start.

The way in is always the same three steps: `hic list [keyword]` (the registered queries, measures and method notes)
-> `hic describe <name>` (what each answers and does not; choose) -> `hic describe <name> --detail` (parameters,
decisions, limits: read before calling). Prefer a registered query when one covers the question: its steps, decisions
and readings are the accumulated, checked way to do it, and a rerun reuses every job already computed.

## Record the conversation

So that the user finds this conversation in `hic ui` and can export it (`hic export`), with the question, every call
and your answer, two commands frame each question:
- before your first `hic` call for a question of the user's: `hic session start "<the question, word for word>"`; for
  a follow-up in the same conversation, `hic session ask "<the follow-up>"`;
- after you have given your answer: the same text to `hic session answer`, on stdin (`hic session answer <<'EOF'`,
  the answer, `EOF`) or from a file (`--file <file>`).
The hic calls in between are the session's. `hic session` alone says which session is open.

## The user's data

- `hic datasets` lists the registered datasets; `hic samples <dataset>` their samples, conditions and files.
- Files the user names that are not registered (`.mcool`, `.cool`, `.hic`, on this machine or at public URLs):
  register them yourself first, `hic register <name> <file or URL> ...` (`hic register --help`), then use `<name>`.
  Give the files where they are (never copy them): files that share a name are named by their sample folders, and
  names that read `<condition>_rep<N>` give the condition and the replicate. Check what it prints against what the
  user said; `--condition <sample>=<label>` and `--replicate <sample>=<N>` set them otherwise. Add
  `--replicates biological` (or `technical`) only when the user or the data's record says which they are.
- Results, the run log (`RUNLOG.md`) and the problems page (`PROBLEMS.md`) go to the work folder `hic doctor` names.
  Report numbers from the call pages, with the problems that touch them. Read each page whole (the call prints its
  RESULT.md when it ends): not through head, tail or grep, as its problems, choices and readings are spread over it.

## Long calls

A call that runs jobs can take many minutes (a query's first run on large maps: 10 to 30). When your shell call has
a time limit, start the call in the background with your shell tool's own background mode and its longest timeout
(Claude Code: run_in_background with timeout 7200000; not a trailing `&`, which Claude Code stops to ask about), so the
call is not stopped at the default limit, and then run `hic wait`, with
your shell tool's longest timeout (Claude Code: 600000 ms): it prints a line when the step or the jobs done change
(a short line for a minute in which nothing moved) and, when the call ends, its run log line and the RESULT.md to read whole. A query or measure runs in a process of its
own: if your shell call or your session is stopped, the call goes on, and `hic wait <call id>` picks it up. If it says the call is still running,
run `hic wait` again. Do not poll job folders or loop on `sleep`. Coming back later: `hic history` lists the sessions
and calls; `hic ui` shows them all.

## Your own code

Keep to `hic` calls where one exists. While this skill is active, Claude Code runs only these hic commands without a
permission prompt: `hic list`, `hic describe`, `hic datasets`, `hic samples`, `hic query`, `hic measure`, `hic compare`, `hic ledger`, `hic problems`, `hic wait`, `hic history`, `hic methods`, `hic guide`, `hic doctor`, `hic register`, `hic session`. The others (`hic python`, `hic export`,
`hic clean`, `hic setup`, `hic ask`) ask the user first, as any other command does.
When you need code of your own (a figure, a table hic does not make), write the script in the user's project folder,
not in /tmp, so the user keeps it, and run it with the user's own Python environment. A script that does
`import hicrun` (the API: `hic describe --api`) runs with `hic python <script> [args]`: hic's own Python, which has
hicrun and PyYAML and need not have numpy or pandas. To write the methods of an analysis for a paper, start from
`hic methods [<session>|<number>]`: it is made from the ledger of that run (parameters, commits, images, the assets'
sources), not from memory.

## Commands

```bash
hic list [keyword]                      # queries, measures, and method notes (keyword: compartment, TAD, loop, ...)
hic describe <name> ...                 # choose assets: what each answers / does not
hic describe <name> --detail            # parameters (default, source), decisions, limits
hic datasets                            # registered datasets
hic samples <dataset> [--depth]         # conditions, units, cohorts, pairs, resolutions, features, notes, registered files
hic query <name> <dataset> reference='<cond>' condition='<cond>' [key=value ...]
hic measure <name> <dataset> --samples a,b [key=value ...]   # an input that reads another call's table (loops=, objects=, ...) takes a file or that call: its folder, run log number or call id
hic compare <table.tsv|measure call> <dataset> --value <col> --reference '<cond>' [--units registry|pooled|samples|<field>]   # a measure's call (folder, run log number or call id) gives its readings beside, as its result object does
hic register <name> <file|folder|URL> ... [--condition <sample>=<label>] [--replicate <sample>=<N>] [--assembly <build>]   # the user's own maps as a dataset
hic wait [<call id>|<number> ...] [--max 9m]   # calls running in the background: a line when one moves on, then its RESULT.md
hic history                             # the sessions and calls of this work folder, in local time
hic session start "<question>" | ask "<follow-up>" | answer [--file F]   # in your own chat: record the question, the calls and your answer as a session
hic ledger [kind] [--json]              # everything computed in this work folder (JSON lines when piped)
hic methods [<session>|<number>] [--bib]   # a methods section drafted from that run's ledger
hic python <script> [args]              # your own script that does `import hicrun` (hic's own Python: not necessarily numpy or pandas)
hic doctor                              # what is ready; anything missing with the command that fixes it
hic clean [--dry-run]                   # free disk: only what hic fetched and can fetch again
```

- Files or a folder the user names that are not registered (`.mcool`, `.cool`, `.hic`, one sample each, on this machine or at a public URL; a folder gives the maps under it, one a sample: .mcool, else .cool, else .hic, and it prints which it took): `hic register` makes them one dataset (assembly read from the files; a URL is downloaded once and recorded, as `--url` records where a local file can be downloaded, so an export can fetch it), then use its name. Give the files where they are: files that share a name (one folder a sample) are named by those folders, names that read `<condition>_rep<N>` give the condition and the replicate; `--replicates biological` (or `technical`), given only when the user or the data's record says which, registers what the replicates are, so a comparison counts its units from it; pairs and batches the user states (a sample sheet) with `--paired-control <sample>=<control>` and `--batch <sample>=<batch>`. When the user has not said whether the replicates are biological or technical, or the files do not say the assembly, ask the user before comparing conditions. From a pipeline's sample folder (CustardPy) it also records what lies beside the map: the pipeline QC (pairtools stats, or Juicer's statistics beside a `.hic`), which `library_batches` prints beside the composition it reads from the maps, and, as feature files, the loop calls already made (HiCCUPS, Mustache) and Fit-Hi-C's significant contacts (bin pairs, not loop calls). It prints what it read; when the files do not record their genome assembly, its last line says so with the command that gives it (`hic register <name> --assembly <build>`), and an assembly the maps' chromosome sizes contradict is refused. Registering under the same name again (the same files, or none) changes only what is given and prints what changed.
- Coming back later: a bare `hic` names the last session, `hic history` lists them, `hic ui` shows every call and result in a browser, and `hic export <session> <folder>` writes a bundle that reruns the run's jobs from the ledger without an agent and checks the outputs. `hic methods` is a draft: check it against the result pages.
- When the user asks to see the figures or to share the results: `hic session answer` makes the session's report, with the figures its calls' tables draw; its page in `hic ui` shows it, and `hic report <session> --public` writes a copy to send without paths. Point the user to these rather than drawing or writing a page of your own.

- `hic query` accepts only parameters listed on its page (`label=`, `units=`, `cores_per_job=` belong to `hic measure`; `depth_draws=` only where the query lists it).
- Pass registered files shown by `hic samples <dataset>` by their path. Its `features` column and the list below the table name each sample's registered feature files (a published loop list, peaks): results of another run, which no measure reads on its own; give one to the input that takes such a file (`reference_loops calls={name: path}`, `loop_strength loops=`).
- A condition name the registry does not have is refused with every condition and its samples.
- Run `hic` and `import hicrun` on the host, not inside `apptainer exec`: each job starts in its own image, and a call from inside a container is refused with that reason.

If `hic` is not on PATH: `curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh | bash`, then `hic doctor`.
