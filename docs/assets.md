---
title: Changing the library
status: current
source: "src/hicrun/serve/assets.py; assets/AUTHORING.md; scripts/test/integration.sh"
---

# Changing the library

The library (the `assets/` folder of the checkout: definitions, decision trees, recipes, figures) is a git repository,
and a change to it is a commit. You read a result page, find that a definition is wrong or that an analysis is missing,
change the library on a branch, run the same question again with that branch, and compare the two result pages. No
command of HiCAgent's own is needed.

**1. Change it on a branch, not in the folder jobs use.** A job that takes the default version reads the checkout
itself, so editing it there changes what new jobs read at once. Make a second working folder:

```sh
git -C assets worktree add ~/fix-eigenvector -b fix-eigenvector
```

Open your coding agent in `~/fix-eigenvector` (on a server: over ssh, on the machine that has the data). The folder
holds `AGENTS.md`, `AUTHORING.md` (how a definition, a decision and a test row are written) and `MEASURE-DESIGN.md`
(why measures are built the way they are); an agent that reads them and the definitions of similar analyses writes a
change in the library's own form. A new analysis is the same: a definition under `measures/`, its script under
`recipes/`, a row in `tests/cases.yaml` and the reference that checks it against the standard tool.

**2. Check it.** `scripts/test/integration.sh <images> <core checkout> -k '<name of what you changed>'` runs the
definition checks and the test rows of that name (AUTHORING.md, Tests). Commit with the reason and the session where
you saw the problem in the message.

**3. Run the same question again with it.** Offer the branch to the server and submit again:

```sh
hic settings set serve_asset_refs main,fix-eigenvector --reason "trying the eigenvector fix"
```

The Submit page (Advanced: Asset version) and `hic_submit` (`assets="fix-eigenvector"`) now list it; "Run again with
other settings" on a session page opens the form with that session's question and data. The job runs on a read-only
snapshot of the branch, so you can keep editing. Without a server, `HICRUN_ASSETS=~/fix-eigenvector hic ask ...`.
Both sessions are in the history; each result page says which library commit made it, so the comparison is the same
question, the same runtime, two library versions.

**4. Keep it.** Happy with the difference: make it the version everything uses by default (`git -C assets checkout
fix-eigenvector`; the checkout comes with the library detached on the release, so a merge there would be lost) and
take it off the offered list. Not happy: delete the branch (`git -C assets worktree remove ~/fix-eigenvector`, then
`git -C assets branch -D fix-eigenvector`). To give a change to the maintainers,
send the commits (`git -C assets format-patch main..fix-eigenvector`); the messages carry the reason and the session.

**Parameter values** (the laboratory's default for a convention parameter) are not a change of the library: they stay
with `hic settings set <key> <value> --reason ...`.

**Upgrading.** The installer puts the checkout on the new release. Keep the checkout on the release, your changes on
branches, and they are untouched; to use a branch by default, rebase it on the new release and check it out.
