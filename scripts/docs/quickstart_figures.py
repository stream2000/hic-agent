#!/usr/bin/env python3
"""Make the pictures of docs/quickstart.md, docs/examples.md and docs/results.md from the sessions they show.

    python3 scripts/docs/quickstart_figures.py --walk WORK SESSION --examples WORK SESSION [--out docs/img/quickstart]
    python3 scripts/docs/quickstart_figures.py --ui-shots WORK SESSION [--images-out docs/images]

WORK is a work folder (the `hic` folder of a project) and SESSION a session id in it (`hic history` lists them).
For each session the script makes its public report (`hic report SESSION --public --out ...`), takes the figures the
report drew, and writes them to --out at web size (at most 1100 px wide, 8-bit palette PNG). Of the walk's session it
also takes a screenshot of its page in `hic ui` (the console's Overview, built with `hic ui --build`; headless Chrome,
1280 px, light theme; the session's folder on the server hidden): the title, summary card, answer and reviewer cards
(To keep in mind and Choices), with the three blocks marked (1 Answer, 2 Problems, 3 Choices). With --ui-shots it also
captures the Overview (`session-page.png`) and live Files view (`files-view.png`) into --images-out. A figure the report
did not draw is drawn from the session's jobs with the same code (see drawn_from_jobs). The pipeline QC table of
docs/examples.md is printed, to paste.

Nothing is drawn or written by hand: rerun it on the same sessions and the same pictures come out. Which figure of a
session goes to which file is the table FIGURES below (by the figure's name in the report, the first of that name).

Needs: `hic` on PATH (this checkout's bin/hic does), Pillow, node with playwright (PLAYWRIGHT: the module's folder,
default ~/.local/share/portal-shots/node_modules/playwright) and a Chrome or chrome-headless-shell (CHROME, or cached
under ~/.cache/ms-playwright).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
WIDTH = 1100

# (session, figure name in the report, file written)
FIGURES = [
    ('walk', 'decay_curve', 'walk-decay.png'),
    ('walk', 'loop_pileup', 'walk-loops.png'),
    ('examples', 'scc_heatmap', 'replicates-scc.png'),
    ('examples', 'region_tracks', 'region-tracks.png'),
    ('examples', 'loop_pileup', 'loop-pileup.png'),
]

SHOT_JS = r"""
const fs = require('fs');
const { chromium } = require(process.env.PLAYWRIGHT);
(async () => {
  const [url, out] = process.argv.slice(2);
  const execPath = process.env.CHROME || (fs.existsSync(chromium.executablePath()) ? '' : (process.env.CHROME_FALLBACK || ''));
  const browser = await chromium.launch(execPath ? { executablePath: execPath } : {});
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, colorScheme: 'light' });
  await page.goto(url, { waitUntil: 'load' });
  const boxes = await page.evaluate(() => {
    for (const e of document.querySelectorAll('.where, .summary .path')) e.style.display = 'none';   // the server path
    for (const e of document.querySelectorAll('.top .host')) {
      const parts = e.textContent.split(' · ');
      if (parts.length > 1) e.textContent = parts[parts.length - 1];
    }
    const box = e => { if (!e) return null; const r = e.getBoundingClientRect(); return [r.x, r.y + scrollY, r.width, r.height]; };
    const main = box(document.querySelector('main') || document.body);
    const crumb = box(document.querySelector('.crumb'));
    const h1 = box(document.querySelector('h1'));
    const ansCard = document.querySelector('section.card.answer');
    if (ansCard) {
      const keep = document.querySelector('section#keep');
      const choices = document.querySelector('section#choices');
      const children = (root, sel) => root ? [...root.querySelectorAll(sel)].map(e => ({ tag: e.tagName.toLowerCase(), box: box(e) })) : [];
      return {
        layout: 'new',
        main, crumb, h1,
        answer_panel: box(ansCard),
        answer_prose: box(ansCard.querySelector('.prose')),
        answer_blocks: children(ansCard, '.prose > *'),
        problems: box(keep),
        problem_items: children(keep, 'ul.keep > li'),
        choices: box(choices),
        choice_rows: children(choices, 'table.choice-table tbody tr'),
      };
    }
    // Legacy v0.10.x UI layout fallback
    const h2 = t => [...document.querySelectorAll('h2')].find(h => h.textContent.trim() === t);
    const answer = h2('Answer'), rests = h2('What it rests on');
    const panel = h => { let e = h.nextElementSibling; while (e && !['DIV', 'SECTION', 'ARTICLE'].includes(e.tagName)) e = e.nextElementSibling; return e; };
    const table = rests.closest('section').querySelector('table');
    const rows = kind => [...table.querySelectorAll('tbody tr')].filter(r => (r.cells[0]?.textContent || '').trim() === kind);
    const span = rs => { if (!rs.length) return null; const a = box(rs[0]), b = box(rs[rs.length - 1]); return [a[0], a[1], a[2], b[1] + b[3] - a[1]]; };
    return { layout: 'legacy', main, crumb, h1,
             answer_panel: box(panel(answer)), rests: box(rests), summary: box(table),
             problems: span(rows('Problem')), choices: span(rows('Choice')) };
  });
  await page.screenshot({ path: out, fullPage: true });
  console.log(JSON.stringify(boxes));
  await browser.close();
})();
"""

PLAIN_SHOT_JS = r"""
const fs = require('fs');
const { chromium } = require(process.env.PLAYWRIGHT);
(async () => {
  const [url, out, width, height, full] = process.argv.slice(2);
  const execPath = process.env.CHROME || (fs.existsSync(chromium.executablePath()) ? '' : (process.env.CHROME_FALLBACK || ''));
  const browser = await chromium.launch(execPath ? { executablePath: execPath } : {});
  const page = await browser.newPage({ viewport: { width: Number(width), height: Number(height) }, colorScheme: 'light' });
  await page.goto(url, { waitUntil: 'load' });
  await page.evaluate(() => {
    for (const e of document.querySelectorAll('.where, .summary .path')) e.style.display = 'none';
    for (const e of document.querySelectorAll('.top .host')) {
      const parts = e.textContent.split(' · ');
      if (parts.length > 1) e.textContent = parts[parts.length - 1];
    }
  });
  await page.screenshot({ path: out, fullPage: full === '1' });
  await browser.close();
})();
"""


def _playwright_env() -> dict[str, str]:
    env = dict(os.environ)
    env.setdefault('PLAYWRIGHT', str(Path.home() / '.local/share/portal-shots/node_modules/playwright'))
    if not env.get('CHROME') and not env.get('CHROME_FALLBACK'):
        cache = Path.home() / '.cache' / 'ms-playwright'
        if cache.is_dir():
            def _rev(p: Path) -> int:
                m = re.search(r'-(\d+)/', p.as_posix())
                return int(m.group(1)) if m else 0
            patterns = ('chromium_headless_shell-*/**/headless_shell',
                        'chromium_headless_shell-*/**/chrome-headless-shell',
                        'chromium-*/**/chrome')
            for pat in patterns:
                hits = sorted((p for p in cache.glob(pat) if p.is_file() and os.access(p, os.X_OK)),
                              key=_rev, reverse=True)
                if hits:
                    env['CHROME_FALLBACK'] = str(hits[0])
                    break
    return env


def session_overview_page(ui_dir: Path, sid: str) -> Path:
    """Locate the session's Overview HTML in a `hic ui --build` output (new sessions/<sid>/index.html, or legacy flat)."""
    sessions_dir = ui_dir / 'sessions'
    if sessions_dir.is_dir():
        exact = sessions_dir / sid / 'index.html'
        if exact.is_file():
            return exact
        matches = [p / 'index.html' for p in sorted(sessions_dir.iterdir())
                   if p.is_dir() and (p.name.startswith(sid) or p.name.endswith(sid)) and (p / 'index.html').is_file()]
        if matches:
            return matches[0]
    legacy = [p for p in sorted(ui_dir.glob(f'session-{sid}*.html')) if p.stem.count('-') == 3]
    if legacy:
        return legacy[0]
    raise SystemExit(f'no session overview page for {sid!r} in {ui_dir}')


def report(work: Path, session: str, out: Path) -> Path:
    subprocess.run(['hic', 'report', session, '--public', '--work', str(work), '--out', str(out)], check=True,
                   stdout=subprocess.DEVNULL)
    return out


# the Quick start cards show the part of a picture that answers the card's question, readable at card size: a crop
# of the web picture, as (left, top, right, bottom) fractions of it
CARDS = [
    ('replicates-scc.png', 'card-replicates.png', (0, 0, 1, 1)),
    ('region-tracks.png', 'card-region.png', (0, 0.03, 0.9, 0.37)),          # the Control and Rad21KD maps
    ('loop-pileup.png', 'card-loops.png', (0, 0.1, 0.25, 1)),                  # Control and Rad21KD piled up
]


def card_png(src: Path, dst: Path, box) -> None:
    im = Image.open(src).convert('RGB')
    w, h = im.size
    im = im.crop((int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h)))
    im.convert('P', palette=Image.ADAPTIVE, colors=256).save(dst, optimize=True)


def web_png(src: Path, dst: Path, width: int = WIDTH) -> None:
    im = Image.open(src).convert('RGB')
    if im.width > 3 * im.height:      # a row of many panels keeps more pixels, for the reader who zooms in
        width = int(width * 1.5)
    if im.width > width:
        im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
    im.quantize(colors=256, method=Image.MEDIANCUT, dither=Image.NONE).save(dst, optimize=True)


def font(size: int):
    for name in ('DejaVuSans-Bold.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _run_shot_js(script: str, args: list[str], label: str) -> str:
    env = _playwright_env()
    with tempfile.TemporaryDirectory() as tmp:
        js = Path(tmp) / 'shot.js'
        js.write_text(script)
        done = subprocess.run(['node', str(js), *args], capture_output=True, text=True, env=env)
        if done.returncode:
            raise SystemExit(f'screenshot of {label} failed: {done.stderr.strip()[-600:]}')
        return done.stdout


def _snap_bottom(card: list[int], items: list[dict], cap: int, limit_y: int, *, avoid_tags: set[str] = frozenset()) -> int:
    """Choose a clean crop bottom for `card`: full card if it fits within `cap`, else snapped to the bottom of the last
    complete child item that fits so cuts do not slice a line of text or figure in half."""
    full = min(limit_y, card[1] + card[3] + 12)
    target = min(full, card[1] + cap)
    if full <= card[1] + cap or not items:
        return target
    best = None
    for item in items:
        b = item['box']
        if not b:
            continue
        end = round(b[1] + b[3])
        if item.get('tag') in avoid_tags and best is not None:
            break
        if end + 12 <= target:
            best = end + 12
        else:
            break
    return min(limit_y, best) if best is not None else target


def marked_screenshot(report_html: Path, dst: Path) -> None:
    """The question, the answer and what it rests on, with the three blocks marked."""
    with tempfile.TemporaryDirectory() as tmp:
        png = Path(tmp) / 'page.png'
        stdout = _run_shot_js(SHOT_JS, [report_html.resolve().as_uri(), str(png)], str(report_html))
        raw = json.loads(stdout.strip().splitlines()[-1])
        layout = raw.pop('layout', 'legacy')
        lists = {k: raw.pop(k, []) for k in ('answer_blocks', 'problem_items', 'choice_rows')}
        boxes = {k: v and [round(n) for n in v] for k, v in raw.items()}
        page = Image.open(png).convert('RGB')
    x0, x1 = boxes['main'][0], min(boxes['main'][0] + boxes['main'][2], 1280)
    ans = boxes['answer_panel']
    if layout == 'new':
        top1 = max(0, (boxes['crumb'][1] if boxes.get('crumb') else boxes['h1'][1]) - 18)
        prose = boxes.get('answer_prose')
        ans_cap = ((prose[1] - ans[1]) if prose else 0) + 320
        bottom1 = _snap_bottom(ans, lists['answer_blocks'], ans_cap, page.height, avoid_tags={'figure'})
        pieces: list[tuple[int, int, list[tuple[str, list[int]]]]] = [(top1, bottom1, [('1  Answer', ans)])]
        prob, ch = boxes.get('problems'), boxes.get('choices')
        if prob and ch:
            ch_bottom = _snap_bottom(ch, lists['choice_rows'], 440, page.height)
            if ch_bottom - (prob[1] - 14) <= 960:
                pieces.append((max(0, prob[1] - 14), ch_bottom, [('2  Problems', prob), ('3  Choices', ch)]))
            else:
                prob_bottom = _snap_bottom(prob, lists['problem_items'], 460, page.height)
                pieces.append((max(0, prob[1] - 14), prob_bottom, [('2  Problems', prob)]))
                pieces.append((max(0, ch[1] - 14), ch_bottom, [('3  Choices', ch)]))
        elif prob:
            pieces.append((max(0, prob[1] - 14), _snap_bottom(prob, lists['problem_items'], 460, page.height),
                           [('2  Problems', prob)]))
        elif ch:
            pieces.append((max(0, ch[1] - 14), _snap_bottom(ch, lists['choice_rows'], 460, page.height),
                           [('3  Choices', ch)]))
        # Merge adjacent pieces when no cut is needed (e.g., a short answer directly above #keep)
        if len(pieces) >= 2 and pieces[1][0] <= pieces[0][1]:
            pieces[0] = (pieces[0][0], pieces[1][1], pieces[0][2] + pieces[1][2])
            pieces.pop(1)
    else:
        h1, rests, summ = boxes['h1'], boxes['rests'], boxes['summary']
        pieces = [(max(0, h1[1] - 40), min(page.height, ans[1] + ans[3] + 10, ans[1] + 250), [('1  Answer', ans)]),
                  (max(0, rests[1] - 16), min(page.height, summ[1] + summ[3] + 8),
                   [(label, boxes[key]) for label, key in (('2  Problems', 'problems'), ('3  Choices', 'choices'))
                    if boxes[key]])]
    gap = 28
    height = sum(bottom - top for top, bottom, _ in pieces) + gap * (len(pieces) - 1)
    out = Image.new('RGB', (x1 - x0, height), 'white')
    draw = ImageDraw.Draw(out)
    colour = (196, 62, 28)
    label_font = font(22)
    y = 0
    for i, (top, bottom, marks) in enumerate(pieces):
        out.paste(page.crop((x0, top, x1, bottom)), (0, y))
        for label, b in marks:
            bx, by, bw = b[0] - x0, b[1] - top + y, b[2]
            bh = min(b[3], bottom - b[1] - 6)
            pad = 2 if layout == 'new' else 6
            rad = 10 if layout == 'new' else 8
            draw.rounded_rectangle([bx - pad, by - pad, bx + bw + pad, by + bh + 2], radius=rad, outline=colour, width=4)
            tw = draw.textlength(label, font=label_font)
            # beside the box when there is room (a narrow block, the answer), else in its top-right corner
            lx, ly = (bx + bw + 16, by) if bx + bw + 16 + tw + 24 <= x1 - x0 else (bx + bw - tw - 28, by + 10)
            draw.rounded_rectangle([lx, ly, lx + tw + 20, ly + 34], radius=6, fill=colour)
            draw.text((lx + 10, ly + 4), label, font=label_font, fill='white')
        y += bottom - top
        if i < len(pieces) - 1:
            for dx in range(0, x1 - x0, 14):
                draw.line([(dx, y + gap // 2), (dx + 7, y + gap // 2)], fill=(150, 150, 150), width=2)
            y += gap
    out = out.resize((WIDTH, round(out.height * WIDTH / out.width)), Image.LANCZOS)
    out.quantize(colors=256, method=Image.MEDIANCUT, dither=Image.NONE).save(dst, optimize=True)


def session_page_screenshot(overview_html: Path, dst: Path, *, max_height: int = 1600) -> None:
    """Capture docs/images/session-page.png from a built session Overview page (1280 px viewport, resized to 1100 px)."""
    with tempfile.TemporaryDirectory() as tmp:
        png = Path(tmp) / 'session-page.png'
        _run_shot_js(PLAIN_SHOT_JS, [overview_html.resolve().as_uri(), str(png), '1280', '900', '1'],
                     str(overview_html))
        im = Image.open(png).convert('RGB')
        if im.height > max_height:
            im = im.crop((0, 0, im.width, max_height))
        if im.width > WIDTH:
            im = im.resize((WIDTH, round(im.height * WIDTH / im.width)), Image.LANCZOS)
        im.quantize(colors=256, method=Image.MEDIANCUT, dither=Image.NONE).save(dst, optimize=True)


def files_view_screenshot(work: Path, sid: str, dst: Path) -> None:
    """Capture docs/images/files-view.png from the live Files view HTML (1280x800 viewport, light theme)."""
    sys.path.insert(0, str(ROOT / 'src'))
    from hicrun.ui import Pages, files as ui_files
    from hicrun.ui.history import History
    history = History(work.resolve())
    found = [s for s in history.sessions if s['id'] == sid] or [
        s for s in history.sessions if s['id'].startswith(sid) or s['id'].endswith(sid)]
    if not found:
        raise SystemExit(f'no session {sid!r} in {work}')
    pages = Pages(history, None, settings_token='preview', live=True, public=True)
    pages.overview(found[0], found[0]['items'], False)        # populate pages.titles from the answer heading
    html_text = ui_files.page(pages, {'session': found[0]['id']})
    with tempfile.TemporaryDirectory() as tmp:
        html_file, png = Path(tmp) / 'files-view.html', Path(tmp) / 'files-view.png'
        html_file.write_text(html_text, encoding='utf-8')
        _run_shot_js(PLAIN_SHOT_JS, [html_file.resolve().as_uri(), str(png), '1280', '800', '0'],
                     f'files view of {found[0]["id"]}')
        im = Image.open(png).convert('RGB')
        im.quantize(colors=256, method=Image.MEDIANCUT, dither=Image.NONE).save(dst, optimize=True)


def qc_table(work: Path) -> str:
    """The pipeline QC of the examples session as the Markdown table docs/examples.md shows: the last library_batches
    call of the work folder (its values.tsv, one row per sample)."""
    import csv
    calls = sorted((work / 'library_batches').glob('*/values.tsv'), key=lambda p: p.stat().st_mtime)
    if not calls:
        return ''
    rows = list(csv.DictReader(calls[-1].open(), delimiter='\t'))
    lines = ['| Sample | Batch | Valid pairs | Duplicates | Cis |', '|---|---|---:|---:|---:|']
    for r in rows:
        lines.append(f"| {r['sample']} | {r.get('batch') or ''} | {int(r['valid_pairs']) / 1e6:.0f} M | "
                     f"{float(r['dup_fraction']):.1%} | {float(r['cis_fraction']):.1%} |")
    return '\n'.join(lines)


def drawn_from_jobs(work: Path, session: str, name: str, dst: Path) -> bool:
    """Draw figure `name` from the session's jobs that left its tables, for a figure the report did not draw (the
    report drops a figure when a job of a failed call shares the parameters of a finished one). Same drawing code."""
    sys.path.insert(0, str(ROOT / 'src'))
    from hicrun import figures
    from hicrun.ui.history import History
    history = History(work)
    found = [s for s in history.sessions if s['id'].startswith(session) or s['id'].endswith(session)]
    if not found:
        return False
    figure = figures.catalog().get(name)
    by_measure = figures.jobs_of(history, found[0]['items'], work)
    for measure in figures.measures_of(figure):
        files = figures.reads_of(figure, measure)
        jobs = [j for j in by_measure.get(measure, []) if all((j.out / f).is_file() for f in files)]
        if jobs:
            tracks = figures.track_jobs(figure, lambda m: by_measure.get(m, []))
            with tempfile.TemporaryDirectory() as tmp:
                entry = figures.render(figure, jobs, Path(tmp) / f'{name}.png', tracks=tracks)
                web_png(Path(tmp) / f'{name}.png', dst)
            return bool(entry)
    return False


def first_of(figures_dir: Path, name: str) -> Path | None:
    manifest = figures_dir / 'figures.json'
    if not manifest.is_file():
        return None
    entries = json.loads(manifest.read_text())
    for e in entries:
        if e['name'] == name:
            return figures_dir / e['file']
    return None


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('--walk', nargs=2, metavar=('WORK', 'SESSION'))
    p.add_argument('--examples', nargs=2, metavar=('WORK', 'SESSION'))
    p.add_argument('--out', default=str(ROOT / 'docs' / 'img' / 'quickstart'))
    p.add_argument('--keep', metavar='DIR', help='also keep the public report(s) here')
    p.add_argument('--ui-shots', nargs=2, metavar=('WORK', 'SESSION'),
                   help='also capture session-page.png and files-view.png into --images-out')
    p.add_argument('--images-out', default=str(ROOT / 'docs' / 'images'),
                   help='output folder for --ui-shots (default: docs/images)')
    args = p.parse_args(argv)
    if not (args.walk or args.examples or args.ui_shots):
        p.error('give at least one of --walk, --examples, or --ui-shots')
    written: list[Path] = []
    missing: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        built_ui: dict[Path, Path] = {}

        def ui_build(work: Path) -> Path:
            resolved = work.resolve()
            if resolved not in built_ui:
                dest = tmp_path / f'ui-{len(built_ui)}'
                subprocess.run([str(ROOT / 'bin' / 'hic'), 'ui', '--work', str(resolved), '--build', str(dest),
                                '--public'], check=True, stdout=subprocess.DEVNULL)
                built_ui[resolved] = dest
            return built_ui[resolved]

        sessions = {k: v for k, v in (('walk', args.walk), ('examples', args.examples)) if v}
        if sessions:
            out = Path(args.out)
            out.mkdir(parents=True, exist_ok=True)
            reports = {key: report(Path(work), sid, tmp_path / key) for key, (work, sid) in sessions.items()}
            for key, name, file in FIGURES:
                if key not in sessions:
                    continue
                src = first_of(reports[key] / 'figures', name)
                if src is not None:
                    web_png(src, out / file)
                    written.append(out / file)
                elif drawn_from_jobs(Path(sessions[key][0]).resolve(), sessions[key][1], name, out / file):
                    print(f'{file}: not in the report of {key}; drawn from the session\'s jobs that have its tables')
                    written.append(out / file)
                else:
                    missing.append(f'{key}: {name}')
            for src, card, box in CARDS:
                if (out / src).is_file() and 'examples' in sessions:
                    card_png(out / src, out / card, box)
                    written.append(out / card)
            if args.walk:
                work, sid = Path(args.walk[0]), args.walk[1]
                page = session_overview_page(ui_build(work), sid)
                marked_screenshot(page, out / 'walk-result-page.png')
                written.append(out / 'walk-result-page.png')
            if args.keep:
                for key, folder in reports.items():
                    target = Path(args.keep) / key
                    shutil.rmtree(target, ignore_errors=True)
                    shutil.copytree(folder, target)

        if args.ui_shots:
            work, sid = Path(args.ui_shots[0]), args.ui_shots[1]
            img_out = Path(args.images_out)
            img_out.mkdir(parents=True, exist_ok=True)
            page = session_overview_page(ui_build(work), sid)
            session_page_screenshot(page, img_out / 'session-page.png')
            files_view_screenshot(work, sid, img_out / 'files-view.png')
            written += [img_out / 'session-page.png', img_out / 'files-view.png']

    if args.examples:
        table = qc_table(Path(args.examples[0]))
        if table:
            print('The pipeline QC table of docs/examples.md:\n' + table + '\n')
    for f in sorted(dict.fromkeys(written)):
        print(f'{f.relative_to(ROOT) if f.is_relative_to(ROOT) else f}: {Image.open(f).size[0]}x{Image.open(f).size[1]}, '
              f'{f.stat().st_size // 1024} KB')
    if missing:
        print('not in the reports: ' + ', '.join(missing), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
