# Contributing to HiCAgent

Set up the environment using the [README](README.md). Tell readers what user-visible behavior changed, how to
reproduce it, and what you verified. Keep field and interface documentation beside the code that defines it
(`src/hicrun/USAGE.md` is what an agent reads).

Change the documents in the same commit as the code. A change to what an agent sees (a command, a parameter, an
output, a section of a call result, report or card) updates `src/hicrun/USAGE.md`. A change to the definition fields updates the
asset set's `sets/light/AUTHORING.md`. A change to configuration updates `CONFIG.md`; a change to the tier updates
`docs/TESTING.md`. A document with a Chinese mirror (`docs/zh/MIRRORS.tsv`) gets its mirror updated in the same
commit; `python3 scripts/docs/zh_status.py` lists the mirrors whose source changed.

What the runtime shows an agent follows one rule: a choice the library settles is not shown; a choice that depends
on the data is shown with the facts to judge it, at the top of the call result; a fork the data cannot settle shows
both readings together and reports when they disagree in sign ([AGENTS.md](AGENTS.md)). The job cache is keyed on
content (the recipe and its helpers, the image digest, the inputs, the parameters, the reference tables); put nothing
in the key that does not change a result.

Use synthetic fixtures for tests and put work folders and output files in temporary directories. When you find a
recurring failure, add a check that would have caught it if you can.

Run `scripts/test/tier.sh core` on every change; it is the only tier, and it blocks. When a change touches how jobs
run (`src/hicrun/run.py`, `api.py`, `data.py`), also run the asset set's checks (`sets/light/checks/run.sh` in the
assets repository) against this checkout. Before a release, run the tier through the offline harness and scan the
proposed commit. A test that fails while the code is right is deleted or loosened in the same commit, with the reason
([docs/TESTING.md](docs/TESTING.md)).

```sh
scripts/test/tier.sh core
HICAGENT_CLEAN_IMAGE=/path/to/test-base.sif scripts/test/clean_env.sh
python scripts/release/check.py --rev HEAD
```

Pages under `docs/` start with front matter (`title`, `status: current`, `source`), describe the current practice
only, and keep private material out (host names, absolute paths, personal names, credentials).
`scripts/release/docs_lint.py` checks the front matter, relative links and the repository paths a page names.

See [AGENTS.md](AGENTS.md) for the asset and evaluation conventions.
