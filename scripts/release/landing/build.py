#!/usr/bin/env python3
"""Build a static landing page and a reviewed public-data session with the HiCAgent viewer."""
import argparse
import os
import shlex
import shutil
import sys
import tempfile
from html import escape
from pathlib import Path
from urllib.parse import quote, urlsplit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / 'src'))

from hicrun import catalog, ui
from hicrun.export import redact
from hicrun.ui.history import History


def highlights(groups):
    """Feature at most one verified query per topic, in catalog order."""
    items = []
    for _, title, entries in groups:
        query = next(((name, description) for name, kind, description in entries if kind == 'query'), None)
        if query and query[0] not in {item[0] for item in items}:
            items.append((*query, title))
    return ''.join(
        f'<li><span class="meta">{escape(title)}</span><a href="example/{ui.asset_page(name)}">'
        f'{escape(description or name)}</a></li>' for name, description, title in items[:4]
    )


def landing(target, install_url, groups, figure, source_url, session_page):
    run = 'example/' + session_page
    command = escape(f'curl -fsSL {shlex.quote(install_url)} | bash')
    preview = ''
    if figure:
        url = 'example/files/' + quote(figure.name)
        preview = (f'<figure><a href="{run}"><img src="{url}" '
                   'alt="Compartment profiles from the public Micro-C demo"></a></figure>')
    source = f'<p class="meta"><a href="{escape(source_url)}">Public dataset and study</a></p>' if source_url else ''
    text = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="Run verified Hi-C and Micro-C analyses with HiCAgent.">
<title>HiCAgent · Reproducible Hi-C analysis</title>
<link rel="stylesheet" href="styles.css">
<script src="copy.js" defer></script>
</head>
<body>
<header class="top"><nav aria-label="Main"><a class="brand" href="index.html">HiCAgent</a>
<a href="example/catalog.html">Catalog</a><a href="{run}">Example run</a></nav></header>
<main>
<header class="intro">
<h1>Ask questions about<br class="desktop"> your Hi-C data</h1>
<p>HiCAgent runs verified analyses on Hi-C and Micro-C contact maps and shows you the results, methods and assumptions.</p>
<p>Use it from Claude Code, Codex or your terminal, then inspect or share the recorded run.</p>
</header>
<section class="install panel" aria-labelledby="install-heading">
<div class="heading"><h2 id="install-heading">Install HiCAgent</h2><a href="install.sh">Read the script</a></div>
<div class="command"><code id="install-command">{command}</code><button type="button" id="copy" hidden>Copy</button></div>
<span id="copy-status" class="sr-only" role="status"></span>
</section>
<section aria-labelledby="next-heading">
<h2 id="next-heading">Get your first result</h2>
<ol class="steps">
<li class="panel"><code>hic doctor</code><p>Check your setup.</p></li>
<li class="panel"><code>hic demo</code><p>Run a public example: 8 to 9 minutes the first time on a fast link (it downloads 3.7 GB: two maps, the mm10 tables and two images), about 1 minute after.</p></li>
<li class="panel"><code>hic ask</code><p>Ask about your data here or in Claude Code or Codex.</p></li>
</ol>
</section>
<section class="panel ask" aria-labelledby="ask-heading">
<h2 id="ask-heading">Ask about your own files</h2>
<p>In Claude Code or Codex, opened in the folder that holds your maps, just ask; the agent finds and runs the analysis with <code>hic</code>:</p>
<div class="command"><code>Do TAD boundaries weaken after auxin? Compare untreated.mcool with auxin.mcool.</code></div>
<p>Or from your terminal, with the agent working headless:</p>
<div class="command"><code>hic ask "Do TAD boundaries weaken after auxin?" --data untreated=untreated.mcool auxin=auxin.mcool</code></div>
<p class="meta">A long analysis keeps running while the agent waits with <code>hic wait</code>; later, <code>hic history</code> and <code>hic ui</code> bring every result back, and <code>hic methods</code> drafts its methods section.</p>
</section>
<section aria-labelledby="catalog-heading">
<div class="heading"><h2 id="catalog-heading">What you can ask</h2>
<a href="example/catalog.html">Browse the full catalog →</a></div>
<ul class="topics">{highlights(groups)}</ul>
</section>
<section class="panel example" aria-labelledby="example-heading">
<div><h2 id="example-heading">A real Micro-C run</h2>
<p>Compare A/B compartments before and after cohesin depletion in mouse embryonic stem cells.</p>
<a class="cta" href="{run}">See a run →</a>
{source}</div>
{preview}
</section>
<section class="details">
<div><h2>Export and replay</h2><p><code>hic export</code> bundles the results, recorded parameters, software versions and checksums. The included script reruns the analysis and verifies its outputs without an agent.</p></div>
<div><h2>Requirements</h2><p>Use Linux x86_64 with an ordinary user account and Apptainer, Docker or Podman (Apptainer and Docker have run the analyses end to end; Podman has not been run end to end yet). With none of them, <code>hic doctor</code> prints the one command that installs Apptainer in your home directory. The demo needs about 6 GB free in your home (measured 5.3 GB: images 2.3, mm10 tables 2.6, maps 0.4); each further kind of analysis adds its image, up to 1.5 GB (loop calls: 27.6 GB). New installs run most measures in a light substitute image, <code>custardpy-slim-3.6.1</code>, registered as giving the same outputs; the evaluated configuration is <code>custardpy-3.6.1</code>, which <code>prefer_light_images: false</code> in <code>~/.hicagent/config.yaml</code> selects.</p></div>
</section>
<footer><a href="hic-agent.tar.gz">Source (runtime and analysis assets)</a>
<a href="install.sh">Installer</a></footer>
</main>
</body>
</html>
"""
    (target / 'index.html').write_text(text, encoding='utf-8')
    (target / 'styles.css').write_text(ui.CSS + (HERE / 'landing.css').read_text(), encoding='utf-8')
    shutil.copyfile(HERE / 'copy.js', target / 'copy.js')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--work', type=Path, required=True, help='work folder containing the completed public session')
    parser.add_argument('--session', required=True, help='ID of the reviewed public-data session')
    parser.add_argument('--registry', type=Path, required=True, help='registry YAML for the public dataset')
    parser.add_argument('--installer', type=Path, default=ROOT / 'install.sh')
    parser.add_argument('--install-url', required=True, help='public HTTPS URL of the adjacent install.sh')
    parser.add_argument('--source-url', help='public URL of the example data or its study')
    args = parser.parse_args()
    if urlsplit(args.install_url).scheme != 'https' or urlsplit(args.install_url).path.split('/')[-1] != 'install.sh':
        parser.error('--install-url must point to install.sh over HTTPS')
    if args.source_url and urlsplit(args.source_url).scheme != 'https':
        parser.error('--source-url must use HTTPS')
    work = History(args.work)
    session = next((session for session in work.sessions if session['id'] == args.session), None)
    if not session or session.get('status') != 'done' or not session['items']:
        parser.error('the selected session must be complete and contain recorded calls')
    if args.registry.stem not in session.get('data', []):
        parser.error('the registry entry must be named in the selected session')
    session['spec'] = {k: v for k, v in (session.get('spec') or {}).items() if k != 'submitted_by'}   # no user name
    target = args.output.resolve()
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        parser.error('output must be a new or empty directory')
    target.parent.mkdir(parents=True, exist_ok=True)
    groups = catalog.list_groups()
    with tempfile.TemporaryDirectory(prefix='.hic-landing-', dir=target.parent) as scratch:
        stage = Path(scratch) / 'site'
        example = stage / 'example'
        example.mkdir(parents=True)
        ui.build(work, example, [session], session['items'], {args.registry.stem: args.registry},
                 transform=redact, export_instructions=False, catalog_groups=groups)
        figure = next(iter(sorted((example / 'files').glob('*-profiles.png'))), None)
        landing(stage, args.install_url, groups, figure, args.source_url, ui._session_page(session))
        shutil.copyfile(args.installer, stage / 'install.sh')
        os.replace(stage, target)
    print(target / 'index.html')


if __name__ == '__main__':
    main()
