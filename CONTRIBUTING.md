# Contributing to HiCAgent

Set up the environment using the [README](README.md). Tell readers what user-visible behavior changed, how to
reproduce it, and what you verified. Keep field and interface documentation beside the code that defines it
(`src/hicrun/USAGE.md` is what an agent reads).

Do not edit the documents in a feature change. Say in the change's description what each affected document must now
say; the maintainers update the documents and their Chinese mirrors together in one reviewed change, before the usage
guide is next given to an agent and before a release. Docstrings, command help, error messages and tests change with
the code. This table is the one place that says which texts follow a change, in the order to change them; a text
that is generated or points elsewhere is not listed:

| What changed | Where it is said |
|---|---|
| A command's form or output (`register`, `query`, `measure`, `compare`, `wait`, ...), a parameter, a section of a call result, report or card | `src/hicrun/USAGE.md` (the source; the skill and `hic guide` print it, and the MCP guide is it after a preface) → `plugins/hicagent/skills/hicagent/SKILL.md` (generated: `python -m hicrun.setup.agents --write-plugin`) → `cli.py` `START` and the command's help → `docs/commands.md` and the pages that use it (`quickstart.md`, `examples.md`, `your-data.md`, `results.md`, `faq.md`) → `docs/interaction-design.md` when it changes what an agent sees or how it waits → the project site's pages that show the command (`root/index.html`, `root/install/index.html`) |
| The MCP endpoint: its instructions, a tool or the guide's preface; what `hic serve` prints | `src/hicrun/serve/mcp_http.py` (instructions, `GUIDE`, the service's tools), `src/hicrun/mcp.py` (the read-only tools), `src/hicrun/serve/remote.py` (`links`: the page, zip and folder lines a finished reply ends with), `src/hicrun/serve/__init__.py` (`start_text`, `laptop_text`, and `DOCS`, the link to the heading "From your laptop's app") → `docs/serve.md` (the tool table, "Start it", "From your laptop's app", "Hand the question over" for `hic_submit`'s choices, "Take the results home") |
| The pages of `hic ui` and `hic serve`: the frame of every page, a page's contents, the Live thread, addresses, the Submit page, the Files view | `src/hicrun/ui/shell.py` with `console.css` and `console.js` (the frame: top bar, title and state, summary card, the page's list on the left, tabs), `src/hicrun/ui/__init__.py` (what each page holds and on-demand serving), `src/hicrun/ui/live.py` (the Live and Log thread), `src/hicrun/ui/reading.py` (Overview), `src/hicrun/ui/links.py` (addresses and offline relative links), `src/hicrun/serve/web.py` (Submit), `src/hicrun/ui/files.py` (the Files view) → `docs/serve.md` ("The pages"), `docs/results.md` ("The session page" and its screenshot, `docs/images/session-page.png`; "Looking at the files of a session" and `docs/images/files-view.png`), `docs/reproduce.md` and `docs/interaction-design.md` |
| The session folder's layout or its README | `src/hicrun/session_folder.py` (its module text is the layout) → `src/hicrun/setup/ask.py` `prompt_text` (the lines that give the agent the layout) → `docs/serve.md` ("What is recorded") |
| The headless agent of `hic ask` and `hic serve` (its prompt, its own code) | `src/hicrun/setup/ask.py` (`prompt_text`, `decide`, `agent_command`, and its module text, which `hic ask --help` prints) → `docs/serve.md` ("The headless agent's own code") |
| The next step after install, where to use it from, what the agent can do on each route | `src/hicrun/setup/doctor.py` `start_lines` (the installer's last screen and `hic doctor --next`) → `docs/install.md` (the table, with what the agent can do, and the example output; quickstart and serve.md point at it) → `README.md` "Use it" → the project site's `root/index.html` and `root/install/index.html` (the short version of `docs/install.md`) |
| A setting | `src/hicrun/settings.py` or `config.py` → `CONFIG.md` |
| A registry field, or what `hic register` writes | `src/hicrun/register.py` → `data/registry/FIELDS.md` |
| A definition field of a measure, query or figure | the asset set's YAML (the catalog, `hic describe` and the pages are made from it) → its `AUTHORING.md` → `docs/analyses.md` when the counts or areas change |
| The tier | `scripts/test/tier.sh` → `docs/TESTING.md` |
| Anything a user notices | `CHANGELOG.md`, Unreleased |

The project site's pages (`root/...`) are in the site repository (`hicagent-site`), not here; they are updated in the
same release round as the documents. Every document above with a Chinese mirror (`docs/zh/MIRRORS.tsv`) changes with it: `python3 scripts/docs/zh_status.py
--stale` lists the mirrors whose source changed, and `scripts/release/docs_lint.py` checks each page's `source:` and
its links.

What the runtime shows an agent follows one rule: a choice the library settles is not shown; a choice that depends
on the data is shown with the facts to judge it, as a gate or a settled line of the call result; two readings the
data cannot settle between stand side by side, with the rows where they differ in sign as a fact. The runtime judges
no direction: a fork is opened only where a query declares readings as ways to read one thing and their declared
conclusions differ ([AGENTS.md](AGENTS.md)). The job cache is keyed on
content (the recipe and its helpers, the image digest, the inputs, the parameters, the reference tables); put nothing
in the key that does not change a result.

Use synthetic fixtures for tests and put work folders and output files in temporary directories. When you find a
recurring failure, add a check that would have caught it if you can.

Run `scripts/test/tier.sh core` on every change; it is the only tier, and it blocks. The asset set's tests
(`scripts/test/integration.sh` in the assets repository) are the integration test: the maintainers run them against
this checkout before the usage guide is next given to an agent and, with `--references` (the reference scripts run
again), before a release. When a change touches how jobs run or what a page is made of (`src/hicrun/run.py`,
`api.py`, `maps.py`, `design.py`, `data.py`, `page.py`, `result.py`), run by name the asset tests it can break
(`integration.sh <images> <checkout> -k '<group or script>'`). Before a release, run the tier through the offline harness and scan the
proposed commit. A test that fails while the code is right is deleted or loosened in the same commit, with the reason
([docs/TESTING.md](docs/TESTING.md)).

```sh
scripts/test/tier.sh core
HICAGENT_CLEAN_IMAGE=/path/to/test-base.sif scripts/test/clean_env.sh
python scripts/release/check.py --rev HEAD
```

Where the runtime's main jobs live: `api.py` binds a call (measure, compare, query) and writes its records;
`maps.py` makes the registered maps a measure reads ready (layer, normalization, `.hic` conversion, equal-depth
draws, the weight check, the depth jobs); `design.py` reads a call's design from the registry (who is compared, the
units, strata and pairs, and the unit gates); `run.py` keys, runs and reuses jobs; `data.py` reads the registry;
`result.py` holds the result objects and the records; `page.py` renders the page. The numbers of a comparison
(tests, the strata yardstick, the paired change) are computed by the asset set's `compare.py`, not here.

Pages under `docs/` start with front matter (`title`, `status: current`, `source`), describe the current practice
only, and keep private material out (host names, absolute paths, personal names, credentials).
`scripts/release/docs_lint.py` checks the front matter, relative links and the repository paths a page names.

See [AGENTS.md](AGENTS.md) for the asset and evaluation conventions.
