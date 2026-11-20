---
title: Contributing to the docs
status: current
source: "docs/README.md (section for people changing docs); scripts/release/docs_lint.py; scripts/release/check.py; CONTRIBUTING.md; mkdocs.yml"
---

# Contributing to the docs

This page says how the documentation is written and what is checked before a change is accepted. Follow it when you add a page, change behavior that a page describes, or record a design decision.

## Describe the current practice

A page states what the code and the shipped assets do at this commit. It does not tell the story of how they got there.

- No dates of internal events, no "was changed from", no "previously". History is in git.
- Write in English, in plain, concrete, short sentences. Name things with the terms in [the glossary](../queries/glossary.md).
- Do not hedge ("results may vary", "read this separately"). State the scope and the limit once, where it matters.
- Put repository file paths in inline code (`assets/sets/core/operators/insulation_profile.yaml`). Link to other pages with relative links. A link to a file outside `docs/` is fine only if it resolves from the page.
- Keep private material out: machine and host names, absolute paths on any machine, gateways and endpoints, personal names and addresses, credentials, quotes from people, and paths into run directories. The release scan and the docs lint both reject them.
- When behavior changes, change the page that describes it in the same change. Keep field and interface documentation beside the code that defines it, and let a page link to that code.

## Every number has a basis

A number in a page is one of these, and the page says which:

- **A library number** (how many queries, measures, operators, checks, parameters): never typed by hand. These are generated from the library by the scripts in `scripts/docs/`. Where a page needs one, it holds a generated region

  ```text
  <!-- generated:library-counts -->
  <!-- /generated -->
  ```

  and the generator fills it. Do not edit inside the region.
- **A method parameter** (a window, a tolerance, a threshold): quoted from the asset YAML, and the page names the YAML file as its basis.
- **A measurement** (a time, a memory size, a count from a run): say what was measured, on what input and under what conditions. If a speed is quoted, say which kind of disk it was measured on.
- **An evaluation result:** cite the result file the number is read from; do not retype it.

A number that cannot be sourced is removed, not softened.

## Which page holds what

| Kind | Holds | Does not hold |
| --- | --- | --- |
| Design (`docs/design/`) | Why: the problem, the reasoning, the alternatives set aside | Field lists and step-by-step instructions |
| Method (`docs/method/`) | How the engine works: compile, execute, reuse | Decisions and their history |
| Reference (`docs/reference/`) | What exists: fields, types, return shapes, file layouts, one entry per item | Arguments for why |
| Guides (`docs/guides/`) | How to do one task, with the rules to follow and the checks that apply | Complete field lists; link to the reference |
| Library (`docs/queries/`) | The shipped questions and the methods behind them | Instructions for writing assets |
| Evaluation (`docs/evaluation/`) | How the evaluation is built and read | Engine internals |

A design page explains why; a reference page lists fields. If a page does both, split it and link the halves.

## Design decisions

Design decisions are recorded as ADR-style rows in [design/decisions.md](../design/decisions.md): an ID, the decision, and its basis (a maintainer decision or a working default). When a decision changes, edit the row in place; the old version is in git. Other pages state the current practice and link to the row instead of repeating the history.

## New pitfalls

When you find a mistake that could recur, first ask whether it can become a check: a test, a compile-time or run-time check, a render rule or a release gate. If it can, make the check and add a row to [Pitfalls and what guards them](assets/pitfalls.md) that names it. If it cannot yet, add the row marked "no check yet" and a line in the matching [checklist](assets/checklist.md). If it needs judgment, say so and why. A pitfall without an answer to "can this become a check?" is not recorded.

## Front matter

Every page under `docs/` starts with these keys and no others:

```text
---
title: <page title>
status: current
source: "<what the page was written from: asset paths and doc ranges, separated by semicolons>"
---
```

`scripts/release/docs_lint.py` reads them. It reports a problem for:

- a missing front matter block, or a missing `title`, `status` or `source` key;
- a `status` that is not one of `current`, `needs-rewrite`, `needs-translation`;
- a page with status `current` that contains CJK characters;
- a line that matches a private pattern (a path on a machine, a host name, a gateway or endpoint, a personal identifier);
- a relative link to a `.md` page that is not in the tracked tree. Links inside code fences are not checked.

`current` means the page describes the code and shipped assets at this commit. `needs-rewrite` marks text kept from older material that has not been rewritten; `needs-translation` marks correct text that is not yet in English. The lint prints a summary of the page count, how many pages are `needs-rewrite` and how many contain CJK text. `docs/TESTING.md` is exempt from the lint.

## Before you submit

1. Commit the change; the lint reads the committed tree: `python scripts/release/docs_lint.py` (use `--rev <commit>` for another commit).
2. Run the release scan, which covers every tracked file: `python scripts/release/check.py --rev HEAD`. It runs only generic rules unless you pass a file of extra patterns with `--patterns FILE` (or `HICAGENT_RELEASE_PATTERNS`), and `--public` requires one; the project's own private patterns are kept outside this repository.
3. Build the site, so that links and the navigation resolve (mkdocs is not in the Conda environment: `python -m pip install -r requirements-docs.txt` into a virtual environment first): `mkdocs build --strict -d <empty directory>`. A new page has an entry in `nav` in `mkdocs.yml`.
4. Read the page once as a reader who has only the page: every term it uses is defined or linked, every number has a basis, and the page does not need the history to make sense.
