---
title: Defaults and the library
status: current
source: "src/hicrun/settings.py; src/hicrun/config.py; src/hicrun/serve/assets.py; assets/AUTHORING.md"
---

# Defaults and the library

Every parameter of an analysis has a value from one of three layers. The first that sets it wins:

| Layer | Set by | Lasts for | Shown on the result page as |
|---|---|---|---|
| per-call value | `key=value` on the call (`hic query … view=arms`) | that call | `(yours)` |
| laboratory default | `hic settings set <analysis>.<parameter> <value> --reason "..."` | every later call on this installation | `(laboratory default, set by <who> on <date>: <reason>; definition default <value>)` |
| library default | the analysis definition in the library | every call | not listed, unless it settles a data-dependent choice: `(default, a decision)` or `(default, the data decide)` |

Each parameter also has a **level** in its definition: `locked` parameters are part of what is measured and cannot
be changed; `convention` parameters (an outside convention, such as the bin size of a published pipeline) can take a
laboratory default; `question` parameters belong to the call. `hic settings parameters <analysis>` lists the ones a
laboratory may set, with their sources and alternatives.

## Set a laboratory default

```console
$ hic settings set compartment_eigenvector.view arms --reason "our maps have large pericentromeric blocks; read E1 per arm"
compartment_eigenvector.view: set to arms (~/.hicagent/settings.db)
Calls that do not give it now use this value; each says so beside the parameter (RESULT.md, CARD.md, the run log, the ledger). Jobs computed with another value are not reused for it.

$ hic settings history
when                       who   key                           from     to    reason
2026-12-10T10:05:12+09:00  you   compartment_eigenvector.view  (unset)  arms  our maps have large pericentromeric blocks; …
```

`hic settings unset <key> --reason "..."` removes it; the Settings page of `hic ui` does the same. A change without a
reason is refused, so the history says why every default differs from the library's.

## Change the library

When a result page shows a data-dependent choice settled in a way that does not fit your data, or an analysis is
missing, change the library itself. The library (the `assets/` folder of the checkout: definitions, decision trees, scripts, figures) is a git
repository, and a change is a commit on a branch. You run the same question again with that branch and compare the
two result pages; no command of HiCAgent's own is needed.

**1. Make a branch in its own folder.** A job that takes the default version reads the checkout itself, so do not edit
it there:

```sh
git -C ~/.hicagent/hic-agent/assets \
  worktree add ~/fix-eigenvector -b fix-eigenvector
```

Open your coding agent in `~/fix-eigenvector`. The folder holds `AGENTS.md`,
[`AUTHORING.md`](../assets/AUTHORING.md) (how a definition, a decision tree and a test row are written) and
[`MEASURE-DESIGN.md`](../assets/MEASURE-DESIGN.md) (why analyses are built as they are); an agent that reads them and
the definitions of similar analyses writes the change in the library's own form. A new analysis is a definition under
`measures/`, its script under `recipes/`, a row in `tests/cases.yaml` and the standard tool's output on the same input, to check it against.

**2. Check it** with the library's tests of what you changed:
`scripts/test/integration.sh <images> <core checkout> -k '<name>'`. Commit with the reason and the session where you
saw the problem in the message.

**3. Run the same question with it.**

/// tab | With `hic serve`

```sh
hic settings set serve_asset_refs main,fix-eigenvector \
  --reason "trying the eigenvector fix"
```

The Submit page (Advanced: Asset version) and `hic_submit` (`assets="fix-eigenvector"`) now offer the branch, and
"Run again with other settings" on a session page opens the form with that session's question and data. The job
runs on a read-only snapshot of the branch, so you can keep editing.

///

/// tab | From the terminal

```sh
HICRUN_ASSETS=~/fix-eigenvector hic ask "<the same question>" --data <dataset>
```

///

Each result page says which library commit made it, so the two sessions in `hic ui` are the same question, the same
runtime and two library versions.

**4. Keep it or drop it.** To use the branch by default, check it out in the library folder
(`git -C ~/.hicagent/hic-agent/assets checkout fix-eigenvector`; the installer leaves the library detached on the
release, so a merge there would be lost). To drop it, remove the folder and the branch
(`git -C ~/.hicagent/hic-agent/assets worktree remove ~/fix-eigenvector`, then `branch -D fix-eigenvector`). To give
it to the maintainers, send the commits (`git format-patch main..fix-eigenvector`); the messages carry the reason and
the session.

/// note | Upgrading

The installer puts the library checkout on the new release. Your branches are untouched; to keep using one by
default, rebase it on the new release and check it out again.

///

**Next:** [Commands](commands.md).
