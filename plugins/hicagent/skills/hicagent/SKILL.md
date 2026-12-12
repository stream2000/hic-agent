---
name: hicagent
description: "Verified Hi-C and Micro-C analyses through the `hic` command, on .mcool, .cool and .hic contact maps: A/B compartments and their change, TADs and boundaries (insulation), loops (dots, HiCCUPS), contact decay P(s), differential contacts, replicate reproducibility (SCC), comparing two samples or conditions. Each call runs a standard tool in a registered container image and prints a page with its problems and decisions. Use it for any question about Hi-C contact maps, before writing your own analysis code."
allowed-tools: Bash(hic), Bash(hic list), Bash(hic list *), Bash(hic describe), Bash(hic describe *), Bash(hic datasets), Bash(hic datasets *), Bash(hic samples), Bash(hic samples *), Bash(hic query), Bash(hic query *), Bash(hic measure), Bash(hic measure *), Bash(hic compare), Bash(hic compare *), Bash(hic figure), Bash(hic figure *), Bash(hic ledger), Bash(hic ledger *), Bash(hic problems), Bash(hic problems *), Bash(hic wait), Bash(hic wait *), Bash(hic history), Bash(hic history *), Bash(hic methods), Bash(hic methods *), Bash(hic guide), Bash(hic guide *), Bash(hic doctor), Bash(hic doctor *), Bash(hic register), Bash(hic register *), Bash(hic session), Bash(hic session *)
---

# Verified Hi-C analyses: `hic` and `import hicrun`

This library provides verified Hi-C analyses backed by standard tools in registered container images. Use it before writing your own code for the same analysis.

**Before your first `hic` call, run `hic guide` and read it whole**: how to find the analysis, how to read the page
every call prints (problems, choices, readings side by side, forks), the Python API. This skill is only its start.

Find candidates with `hic list [keyword]` and choose with `hic describe <name> ...`. Prefer a registered query
when one covers the question. Before writing calls, run `hic describe --detail a b c` once, most important name
first. All pages share one budget. Read parameters, decisions and limits. If pages remain, it gives their count.
Run the one follow-up command it prints in a separate shell call. Parallel detail commands can overflow the client reply.

## Record the conversation

So that the user finds this conversation in `hic ui` and can export it (`hic export`), with the question, every call
and your answer, two commands frame each question:
- before your first `hic` call for a question of the user's: `hic session start "<the question, word for word>"`; for
  a follow-up in the same conversation, `hic session ask "<the follow-up>"`;
- after you have answered: the answer as the person will read it (`hic session answer --help` says how) to
  `hic session answer`, on stdin (`hic session answer <<'EOF'`,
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

Keep to `hic` calls where one exists. While this skill is active, Claude Code runs these hic commands without a
permission prompt: `hic list`, `hic describe`, `hic datasets`, `hic samples`, `hic query`, `hic measure`, `hic compare`, `hic figure`, `hic ledger`, `hic problems`, `hic wait`, `hic history`, `hic methods`, `hic guide`, `hic doctor`, `hic register`, `hic session`. The others (`hic python`, `hic export`, `hic clean`,
`hic setup`, `hic ask`) ask the user first, as any other command does.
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
hic describe --detail a b c             # one call, most important name first. Run the printed continuation separately.
hic datasets                            # registered datasets
hic samples <dataset> [--depth] [--detail]   # conditions, units, cohorts, pairs, resolutions, features (--detail: each file's path), notes
hic query <name> <dataset> reference='<cond>' condition='<cond>' [key=value ...]
hic measure <name> <dataset> --samples a,b [key=value ...]   # an input that reads another call's table (loops=, objects=, ...) takes a file or that call: its folder, run log number or call id
hic compare <table.tsv|measure call> <dataset> --value <col> --reference '<cond>' [--units registry|pooled|samples|<field>]   # a measure's call (folder, run log number or call id) gives its readings beside, as its result object does
hic register <name> <file|folder|URL> ... [--condition <sample>=<label>] [--replicate <sample>=<N>] [--assembly <build>]   # the user's own maps as a dataset
hic wait [<call id>|<number> ...] [--max 9m]   # calls running in the background: a line when one moves on, then its RESULT.md
hic history [--all]                     # your session and its calls (outside one, or --all: every session and call), in local time; hic problems takes --all too
hic session start "<question>" | ask "<follow-up>" | answer [--file F]   # in your own chat: record the question, the calls and your answer as a session
hic ledger [kind] [--json]              # everything computed in this work folder (JSON lines when piped)
hic methods [<session>|<number>] [--bib]   # a methods section drafted from that run's ledger
hic python <script> [args]              # your own script that does `import hicrun` (hic's own Python: not necessarily numpy or pandas)
hic doctor                              # what is ready; anything missing with the command that fixes it
                                        # a setup or hic failure its own message does not settle: docs/faq.md#troubleshooting in the folder hic doctor names
hic clean [--dry-run]                   # free disk: only what hic fetched and can fetch again
```

- **Depth**. The Rao map-resolution problem applies to per-bin features. Aggregates (P(s), compartments, saddles, pile-ups) keep `cis_contacts` and `map_resolution_bp` in `depth.tsv` and the card. Undrawn `loop_strength`, `site_pair_contacts`, `loop_anchor_pair_contacts` and `site_stripe_profile` print the shallowest and deepest maps, their cis counts and ratio as a reading. There is no fold cutoff. Loop Choices explains why full depth is usual at fixed positions (mean O/E need not move with depth, though shallower maps are noisier). Add `depth_draws=1` for a sensitivity check.
- **Loop sets**. If either default dots layer (10 and 25 kb) is missing, `loop_calls` and `reference_loops` use the nearest shared layers within 4–28 kb. Choices names the different call set. With `dots_resolutions=[10000]`, omit `resolution` or give `10000`. Pass the `loop_strength` result to `compare` or as `loop_recovery(values=...)` to read each caller's set beside the union (`by_set.tsv`). Check selection shares even if every map contributed. A reversed treatment direction leaves recovery fraction empty with both changes shown. Compare the raw reference level separately from overshoot (fraction above one).
- **Comparisons**. Depth gives whole-map totals and cis counts beside nuclear trans share. Read each effect with its interval. A change interval spanning zero leaves direction unresolved. Agreement within intervals requires comparable units and each estimate inside the other's interval. For every measure, including `decay_ratio`, a Validity problem appears if every stratum’s absolute change is at most the reference spread. `PROBLEMS.md` counts contrasts exceeding that spread in all, some or no strata. Give `pair_by` one row per sample and pair key.
- **Compartments**. For a specific layout, run `compartment_baseline` on the reference samples and pass its result as `track=` to `compartment_strength` across conditions. Read fixed and own (`strength_own`) E1 side by side at full depth. A registered time series on own E1 can add `strength_pooled`. The card times making and reading a companion together when it runs. Check retention among bins of each starting mean sign and among unanimous starts (mixed outcomes count against unanimous retention), each chromosome's r range and the lowest pair. Pooled TADCompare shares describe the pooled maps. Use unit comparisons for the same-condition range.
- **Shared work folders**. Bare `hic wait` follows your session, or standalone calls outside one. `hic methods` uses your completed calls, otherwise the latest completed work. `hic report` or `hic report last` selects a completed session in scope. Give a call or session ID to select one explicitly. `(reused)` marks another call with the same result path.

- Files or a folder the user names that are not registered (`.mcool`, `.cool`, `.hic`, one sample each, on this machine or at a public URL; a folder gives the maps under it, one a sample: .mcool, else .cool, else .hic, and it prints which it took): `hic register` makes them one dataset (assembly read from the files; a URL is downloaded once and recorded, as `--url` records where a local file can be downloaded, so an export can fetch it), then use its name. Give the files where they are: files that share a name (one folder a sample) are named by those folders, names that read `<condition>_rep<N>` give the condition and the replicate; `--replicates biological` (or `technical`), given only when the user or the data's record says which, registers what the replicates are, so a comparison counts its units from it; pairs and batches the user states (a sample sheet) with `--paired-control <sample>=<control>` and `--batch <sample>=<batch>`. When the user has not said whether the replicates are biological or technical, or the files do not say the assembly, ask the user before comparing conditions. From a pipeline's sample folder (CustardPy) it also records what lies beside the map: the pipeline QC (pairtools stats, or Juicer's statistics beside a `.hic`), which `library_batches` prints beside the composition it reads from the maps, and, as feature files, the loop calls already made (HiCCUPS, Mustache), Fit-Hi-C's significant contacts (bin pairs, not loop calls) and Arrowhead's contact domains; and the folders of the pipeline's own results (`Eigen/`, `InsulationScore/`, `TAD/`), which no measure reads: read them as files to set the lab's results beside the library's. It prints what it read; when the sample names read as replicates of fewer conditions (`Hap1-A`, `Hap1-B`; `Control_1`, `Control_3`), it registers each sample as its own condition and prints a proposed `hic register <name> --condition … --replicate …` line: check the grouping with the user before you run it; when the files do not record their genome assembly, its last line says so with the command that gives it (`hic register <name> --assembly <build>`), and an assembly the maps' chromosome sizes contradict is refused. Registering under the same name again (the same files, or none) changes only what is given and prints what changed.
- Coming back later: a bare `hic` names the last session, `hic history` lists them, `hic ui` shows every call and result in a browser, and `hic export <session> <folder>` writes a bundle that reruns the run's jobs from the ledger without an agent and checks the outputs. `hic methods` is a draft: check it against the result pages.
- A call whose analysis has a library figure draws it when it ends; its page names the file under Figures, and `hic figure render <figure> <call>...` draws one from several calls (several loci side by side). Show the user these and draw a figure of your own only for what they cannot show. The session's report is your answers laid out with the run's records: write each as `hic session answer --help` says (the conclusion first, the figure it rests on, each number citing its call); its page in `hic ui` shows it, and `hic report <session> --public` writes a copy to send without paths, so a page of your own is not needed.

- Redraw a saved map with `hic figure render region_map 12 --param shape=triangle --file map.svg` (PNG by default, also PDF). For exact ratios use `ratio_map`. The `region_tracks` caption names display transformations. Each labelled equal-depth draw is one resampling of the same data.
- A region panel uses tracks already in the same session for its dataset and maps. Run `hic figure render region_tracks 12` again after later track calls. Explicit track calls take precedence for their measures. The report retains the saved figure. On saddles `max_samples` counts distinct maps across class sets.
- `hic query` accepts only parameters listed on its page (`label=`, `units=`, `cores_per_job=` belong to `hic measure`; `depth_draws=` only where the query lists it).
- Pass registered files shown by `hic samples <dataset> --detail` by their path. Its `features` column counts each sample's registered feature files (a published loop list, domain calls, peaks) and the list below the table names each kind; `--detail` gives each sample's file and path, and the paths of the pipeline's own results. They are results of another run, which no measure reads on its own; give one to the input that takes such a file (`reference_loops calls={name: path}` or `domains=`, `loop_strength loops=`).
- A condition name the registry does not have is refused with every condition and its samples.
- Run `hic` and `import hicrun` on the host, not inside `apptainer exec`: each job starts in its own image, and a call from inside a container is refused with that reason. When `hic` fails because of your own sandbox or permissions (a read-only file system, a command your harness refuses), stop and tell the user what access to grant (`hic` writes `./hic` in the folder it runs in and starts containers); do not reproduce the analysis by other means.

If `hic` is not on PATH: `curl -fsSL https://hicagent.japaneast.cloudapp.azure.com/install.sh | bash`, then `hic doctor`.
