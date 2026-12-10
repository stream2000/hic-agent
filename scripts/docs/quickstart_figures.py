#!/usr/bin/env python3
"""Make the pictures of docs/quickstart.md and docs/examples.md from the sessions they show.

    python3 scripts/docs/quickstart_figures.py --walk WORK SESSION --examples WORK SESSION [--out docs/img/quickstart]

WORK is a work folder (the `hic` folder of a project) and SESSION a session id in it (`hic history` lists them).
For each session the script makes its public report (`hic report SESSION --public --out ...`), takes the figures the
report drew, and writes them to --out at web size (at most 1100 px wide, 8-bit palette PNG). Of the walk's session it
also takes a screenshot of its page in `hic ui` (the console's Overview, built with `hic ui --build`; headless Chrome,
1280 px, light theme; the session's folder on the server hidden): the question, the answer and what the answer rests on
(its short table), the three blocks marked: the answer, the table's problem rows and its choice rows. A figure the report did not draw is drawn from the session's jobs with the
same code (see drawn_from_jobs). The pipeline QC table of docs/examples.md is printed, to paste.

Nothing is drawn or written by hand: rerun it on the same sessions and the same pictures come out. Which figure of a
session goes to which file is the table FIGURES below (by the figure's name in the report, the first of that name).

Needs: `hic` on PATH (this checkout's bin/hic does), Pillow, node with playwright (PLAYWRIGHT: the module's folder,
default ~/.local/share/portal-shots/node_modules/playwright) and a Chrome or chrome-headless-shell (CHROME).
"""
from __future__ import annotations

import argparse
import json
import os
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
const { chromium } = require(process.env.PLAYWRIGHT);
(async () => {
  const [url, out] = process.argv.slice(2);
  const browser = await chromium.launch(process.env.CHROME ? { executablePath: process.env.CHROME } : {});
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, colorScheme: 'light' });
  await page.goto(url, { waitUntil: 'load' });
  const boxes = await page.evaluate(() => {
    for (const e of document.querySelectorAll('.where, .summary .path')) e.style.display = 'none';   // the server path
    const box = e => { const r = e.getBoundingClientRect(); return [r.x, r.y + scrollY, r.width, r.height]; };
    const h2 = t => [...document.querySelectorAll('h2')].find(h => h.textContent.trim() === t);
    const answer = h2('Answer'), rests = h2('What it rests on');
    const panel = h => { let e = h.nextElementSibling; while (e && !['DIV', 'SECTION', 'ARTICLE'].includes(e.tagName)) e = e.nextElementSibling; return e; };
    const table = rests.closest('section').querySelector('table');
    const rows = kind => [...table.querySelectorAll('tbody tr')].filter(r => (r.cells[0]?.textContent || '').trim() === kind);
    const span = rs => { if (!rs.length) return null; const a = box(rs[0]), b = box(rs[rs.length - 1]); return [a[0], a[1], a[2], b[1] + b[3] - a[1]]; };
    return { main: box(document.querySelector('main') || document.body), h1: box(document.querySelector('h1')),
             answer_panel: box(panel(answer)), rests: box(rests), summary: box(table),
             problems: span(rows('Problem')), choices: span(rows('Choice')) };
  });
  await page.screenshot({ path: out, fullPage: true });
  console.log(JSON.stringify(boxes));
  await browser.close();
})();
"""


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


def marked_screenshot(report_html: Path, dst: Path) -> None:
    """The question, the answer and what it rests on, with the three blocks marked."""
    playwright = os.environ.get('PLAYWRIGHT', str(Path.home() / '.local/share/portal-shots/node_modules/playwright'))
    with tempfile.TemporaryDirectory() as tmp:
        js, png = Path(tmp) / 'shot.js', Path(tmp) / 'page.png'
        js.write_text(SHOT_JS)
        done = subprocess.run(['node', str(js), report_html.resolve().as_uri(), str(png)],
                              capture_output=True, text=True, env={**os.environ, 'PLAYWRIGHT': playwright})
        if done.returncode:
            raise SystemExit(f'screenshot of {report_html} failed: {done.stderr.strip()[-600:]}')
        boxes = {k: v and [round(n) for n in v] for k, v in json.loads(done.stdout.strip().splitlines()[-1]).items()}
        page = Image.open(png).convert('RGB')
    x0, x1 = boxes['main'][0], min(boxes['main'][0] + boxes['main'][2], 1280)
    # two pieces of the page, top to bottom, each (top, bottom, [(label, box to mark)]): the question and the answer
    # (cut when long); what the answer rests on, its problem rows and its choice rows marked. A dashed line marks the cut.
    h1, ans, rests, summ = boxes['h1'], boxes['answer_panel'], boxes['rests'], boxes['summary']
    pieces = [(h1[1] - 40, min(ans[1] + ans[3] + 10, ans[1] + 250), [('1  Answer', ans)]),
              (rests[1] - 16, summ[1] + summ[3] + 8,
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
            draw.rounded_rectangle([bx - 6, by - 4, bx + bw + 6, by + bh + 2], radius=8, outline=colour, width=4)
            tw = draw.textlength(label, font=label_font)
            # beside the box when there is room (a narrow block, the answer), else in its top-right corner
            lx, ly = (bx + bw + 16, by) if bx + bw + 16 + tw + 24 <= x1 - x0 else (bx + bw - tw - 26, by + 6)
            draw.rounded_rectangle([lx, ly, lx + tw + 20, ly + 34], radius=6, fill=colour)
            draw.text((lx + 10, ly + 4), label, font=label_font, fill='white')
        y += bottom - top
        if i < len(pieces) - 1:
            for dx in range(0, x1 - x0, 14):
                draw.line([(dx, y + gap // 2), (dx + 7, y + gap // 2)], fill=(150, 150, 150), width=2)
            y += gap
    out = out.resize((WIDTH, round(out.height * WIDTH / out.width)), Image.LANCZOS)
    out.quantize(colors=256, method=Image.MEDIANCUT, dither=Image.NONE).save(dst, optimize=True)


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
    found = [s for s in history.sessions if s['id'].startswith(session)]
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
    entries = json.loads((figures_dir / 'figures.json').read_text())
    for e in entries:
        if e['name'] == name:
            return figures_dir / e['file']
    return None


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('--walk', nargs=2, metavar=('WORK', 'SESSION'), required=True)
    p.add_argument('--examples', nargs=2, metavar=('WORK', 'SESSION'), required=True)
    p.add_argument('--out', default=str(ROOT / 'docs' / 'img' / 'quickstart'))
    p.add_argument('--keep', metavar='DIR', help='also keep the two public reports here')
    args = p.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        sessions = {'walk': args.walk, 'examples': args.examples}
        reports = {key: report(Path(work), sid, Path(tmp) / key) for key, (work, sid) in sessions.items()}
        missing = []
        for key, name, file in FIGURES:
            src = first_of(reports[key] / 'figures', name)
            if src is not None:
                web_png(src, out / file)
            elif drawn_from_jobs(Path(sessions[key][0]).resolve(), sessions[key][1], name, out / file):
                print(f'{file}: not in the report of {key}; drawn from the session\'s jobs that have its tables')
            else:
                missing.append(f'{key}: {name}')
        for src, card, box in CARDS:
            if (out / src).is_file():
                card_png(out / src, out / card, box)
        work, sid = Path(args.walk[0]), args.walk[1]
        subprocess.run(['hic', 'ui', '--work', str(work), '--build', str(Path(tmp) / 'ui')], check=True,
                       stdout=subprocess.DEVNULL)
        page = next(p for p in sorted((Path(tmp) / 'ui').glob(f'session-{sid}*.html')) if p.stem.count('-') == 3)
        marked_screenshot(page, out / 'walk-result-page.png')
        if args.keep:
            for key, folder in reports.items():
                target = Path(args.keep) / key
                shutil.rmtree(target, ignore_errors=True)
                shutil.copytree(folder, target)
    table = qc_table(Path(args.examples[0]))
    if table:
        print('The pipeline QC table of docs/examples.md:\n' + table + '\n')
    for f in sorted(out.glob('*.png')):
        print(f'{f.relative_to(ROOT) if f.is_relative_to(ROOT) else f}: {Image.open(f).size[0]}x{Image.open(f).size[1]}, '
              f'{f.stat().st_size // 1024} KB')
    if missing:
        print('not in the reports: ' + ', '.join(missing), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
