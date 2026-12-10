"""`hic demo`: a first real result on a small public dataset.

It downloads two Micro-C maps of mouse ES cells (Hsieh et al. 2022, Nat Genet 54:1919, GEO GSE178982; the mcool
files, chr1 and chr12 of mm10, that Open2C keeps on OSF for the cooltools tutorials): RAD21-degron cells untreated (UT)
and after auxin (IAA), which removes cohesin. It checks each file's MD5 against the published one, registers the pair
as the dataset `demo_rad21` (conditions UT and IAA), and runs one composite analysis (`hic query`),
compartment_comparison IAA against UT: how
A/B compartments change when cohesin is lost. The page it prints is the call's RESULT.md; `hic ui` shows it.

  hic demo           download (once), register, run the composite analysis; the images it needs are pulled on first use
  hic demo --ask     the same question through `hic ask` (your coding agent)
  hic demo --plan    only say how long it takes and what it downloads (the installer's last screen)

Files: ~/.hicagent/demo/ (about 400 MB). The registration goes to the first registry folder of the config."""
import argparse
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

from hicrun import config, data, fetch as transfers, runlog
from hicrun.setup import home, say

NAME = 'demo_rad21'
SOURCE = ('Hsieh, T.-H. S. et al. Enhancer-promoter interactions and transcription are largely maintained upon acute '
          'loss of CTCF, cohesin, WAPL or YY1. Nat Genet 54, 1919-1932 (2022); GEO GSE178982. mcool files of '
          'chr1 and chr12 (mm10, MAPQ 30) published by Open2C on OSF (project hjcxg) for cooltools.download_data')
FILES = {   # sample: (condition, file name, url, md5, bytes)
    'UT': ('UT', 'dRAD21_UT.mm10.mapq_30.mcool', 'https://osf.io/u75pd/download', '2ff91a7def1a9dd3e1f9b62d89d579a7',
           101567349),
    'IAA': ('IAA', 'dRAD21_IAA.mm10.mapq_30.mcool', 'https://osf.io/5xaut/download', '40087388c443aae19110fdf099738c06',
            296321892),
}


def images():
    """The images the demo's query runs in: custardpy-3.6.1 for every step of compartment_comparison, or its light
    substitute with prefer_light_images on (images.yaml lists all those steps)."""
    from hicrun import fetch
    return (fetch.substitute(None, 'custardpy-3.6.1')[0],)


ASSEMBLY, GC_BIN = 'mm10', 100000     # the GC table the query's compartment calls read on these maps
GENOME_GZ = 870_141_360               # mm10.fa.gz at UCSC, made into the mm10 tables once (genome.fa, 2.7 GB)

# measured on fresh homes: 5 min 41 s with the image present (16 cores); 8 min 21 s cold, the image, mm10 tables and
# maps downloaded on a fast link (40 cores); 12 min 36 s cold on a server other users were loading (12-08: downloads
# 4.5 min, the composite analysis 8 min), 21 s again; 16 min 16 s from the new portal (downloads 9 min: the maps
# from OSF 3.6 min, the genome from UCSC 5 min, both slower that time; the composite analysis 6 min); 9 min 34 s with
# the maps and the genome from the portal's copies (MIRRORS; downloads 3 min, the composite analysis 6 min on a
# server at load 30 of 40)
MINUTES = 'about 10'
QUESTION = 'Do the A/B compartments change when cohesin is removed (IAA) compared with untreated cells (UT)?'


def plan_text():
    """'hic demo: about N min; downloads X GB (...)': what the first run will fetch, for the installer's last screen."""
    from hicrun import catalog
    missing = [(name, size) for _, name, _, _, size in FILES.values() if not (folder() / name).is_file()]
    parts = [f'{sum(s for _, s in missing) / 1e9:.1f} GB of maps'] if missing else []
    try:
        registered = catalog.images()
    except OSError:
        registered = {}
    for name in images():
        rec = registered.get(name) or {}
        if rec and not _have(name):
            parts.append(f'the {name} image ({rec.get("size", 0) / 1e9:.1f} GB, once)')
    # the mm10 tables the compartment calls read: the genome from UCSC, and its GC table, computed in the GC image
    from hicrun import fetch as fetches
    refs = config.references() / ASSEMBLY
    if not (refs / f'gc.{GC_BIN}.parquet').is_file():
        if not (refs / 'genome.fa').is_file():
            parts.append(f'the {ASSEMBLY} genome ({GENOME_GZ / 1e9:.1f} GB, once)')
        rec = registered.get(fetches.GC_IMAGE) or {}
        if rec and not _have(fetches.GC_IMAGE):
            parts.append(f'the {fetches.GC_IMAGE} image for its GC table ({rec.get("size", 0) / 1e9:.1f} GB, once)')
    said = ', '.join(parts[:-1]) + (' and ' if len(parts) > 1 else '') + parts[-1] if parts else ''
    fetch = f'; downloads {said}' if parts else ''
    return f'hic demo: {MINUTES} min the first time{fetch}; under a minute after'


def _have(image):
    """Whether the image is ready for the engine in use (a SIF file, or an image Docker or Podman holds)."""
    from hicrun import fetch as fetches
    return fetches.image_status(image)['present']


def folder():
    return home() / 'demo'


def fetch(out=say):
    """Download the files that are not there yet (or whose MD5 differs); returns {sample: path}."""
    folder().mkdir(parents=True, exist_ok=True)
    paths = {}
    for sample, (_, name, url, digest, size) in FILES.items():
        target = folder() / name
        if not (target.is_file() and target.stat().st_size == size and transfers.file_digest(target, 'md5') == digest):
            free = shutil.disk_usage(folder()).free
            if free < size * 1.2:
                raise SystemExit(f'hic demo: {folder()} has {free / 1e6:.0f} MB free; {name} needs {size / 1e6:.0f} MB')
            copy = transfers.MIRRORS.get(url, (None,))[0]
            out(f'  downloading {name} ({size / 1e6:.0f} MB) from {copy or url}'
                + (f' (or {url} if that fails) ...' if copy else ' ...'))
            t = time.time()
            transfers.download_mirrored(url, target, size=size, md5=digest, progress=False)   # FetchError: one line (cli)
            out(f'    {_took(t)}')
        else:
            out(f'  have {target} (MD5 checked)')
        paths[sample] = target
    return paths


def register(paths, out=say):
    """Write the demo registration or upgrade the unchanged registration from the previous format."""
    import yaml
    roots = config.registry_roots()
    if not roots:
        raise SystemExit('hic demo: no registry folder in the config: run `hic setup config`')
    target = roots[0] / f'{NAME}.yaml'
    # each file's layers and weights as `hic register` reads them: a query that chooses its layer (boundary_comparison)
    # finds none in a registration that names only the path
    from hicrun import register as reg
    facts = {s: {**reg.inspect_map(p)[1], 'path': str(p), 'url': FILES[s][2], 'md5': FILES[s][3]}
             for s, p in paths.items()}     # inspect_map gives size and sha256 too
    record = {
        'assembly': 'mm10', 'species': 'Mus musculus',
        'samples': {s: {'condition': FILES[s][0], 'replicate': 1, 'files': {'mcool': facts[s]}} for s in paths},
        'conditions': {'UT': {'aliases': ['untreated', 'control']}, 'IAA': {'aliases': ['auxin', 'RAD21 depleted']}},
        'defaults': {'reference_condition': 'UT'},
        'notes': ['Demo data of `hic demo`: chr1 and chr12 only, one map per condition.', f'Source: {SOURCE}.'],
    }
    text = '# Written by hic demo.\n' + yaml.safe_dump(record, sort_keys=False, width=110)
    existing = target.read_text() if target.is_file() and not target.is_symlink() else None
    if existing == text:
        out(f'  dataset {NAME} registered: {target}')
        return target
    legacy_samples = {}
    for sample, entry in record['samples'].items():
        source = facts[sample]
        previous = {key: source[key] for key in ('path', 'url', 'md5', 'sha256') if key in source}
        legacy_samples[sample] = {**entry, 'files': {'mcool': {**previous, 'size': FILES[sample][4]}}}
    legacy = '# Written by hic demo.\n' + yaml.safe_dump(dict(record, samples=legacy_samples), sort_keys=False, width=110)
    collision = f'hic demo: dataset {NAME!r} is already registered. Use a separate registry to run the demo.'
    if target.exists() or target.is_symlink() or NAME in data.datasets():
        if existing != legacy:
            raise SystemExit(collision)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.hic-demo-', dir=target.parent) as scratch:
        staged = Path(scratch) / target.name
        staged.write_text(text)
        if existing == legacy and not target.is_symlink() and target.is_file() and target.read_text() == legacy:
            staged.replace(target)
        else:
            try:
                os.link(staged, target)
            except FileExistsError:
                raise SystemExit(collision) from None
    out(f'  registered dataset {NAME}: {target}')
    return target


def _took(t):
    s = int(time.time() - t)
    return f'{s // 60}m{s % 60:02d}s'


def main(argv=None):
    p = argparse.ArgumentParser(prog='hic demo', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--ask', action='store_true', help='ask the question through `hic ask` instead')
    p.add_argument('--plan', action='store_true', help='only say how long it takes and what it downloads')
    args = p.parse_args(argv)
    if args.plan:
        say(plan_text())
        return 0
    t0 = time.time()
    say(f'hic demo: {QUESTION}')
    paths = fetch()
    say(f'  [{_took(t0)}] data ready')
    register(paths)
    if args.ask:
        from hicrun.setup import ask
        return 0 if ask.ask(QUESTION, data_items=[NAME])['status'] == 'done' else 1
    import hicrun as hic
    say(f'  running: hic query compartment_comparison {NAME} reference=UT condition=IAA')
    say('  (the first run pulls the images it needs and makes the mm10 tables; a rerun reuses every job)\n')
    t1 = time.time()
    session = Session()
    try:
        with runlog.in_session(session.id):
            result = hic.query('compartment_comparison', NAME, reference='UT', condition='IAA')
    except KeyboardInterrupt:
        session.end('stopped', '')
        raise
    except BaseException as exc:
        session.end('failed', '', error=str(exc) or type(exc).__name__)
        raise
    said = conclusion(result)
    session.end('done', f'{said}\n\nThe page: {result.result_path}\n')
    say(f'  [{_took(t0)}] done ({_took(t1)} for the composite analysis)')
    took = int(time.time() - t0)
    print(f'\nIn short: {said}')
    print(f'hic demo: done in {took // 60} min {took % 60} s. The page above is {result.result_path}')
    print('See it in `hic ui`; ask your agent: `hic demo --ask` (or `hic ask "..." --data <your .mcool files>`)')
    return 0


def _first(readings, start):
    """The first number of the value of the first reading whose label starts with `start`, or None."""
    import re
    for r in readings:
        if r.get('label', '').startswith(start):
            m = re.match(r'\s*([-+]?[\d.,]+%?)', str(r.get('value', '')))
            return m.group(1) if m else None
    return None


def conclusion(result):
    """One plain line from the query's readings: how many bins switch compartment, and whether A and B segregate more
    or less (saddle strength on each map's own classes), with the design's caveat when each condition is one map."""
    switched = _first(result.readings, 'switched, all bins')
    saddle = _first(result.readings, 'saddle strength, own E1 classes')
    parts = []
    if switched:
        parts.append(f'{switched} of bins switch between A and B')
    if saddle:
        sign = float(saddle.replace(',', '').rstrip('%'))
        parts.append(f'A and B segregate {"more" if sign > 0 else "less"} (saddle strength {saddle} log2)')
    if not parts:
        return f'the composite analysis ended with {result.status}; read the page'
    line = f'after cohesin loss (IAA) {" and ".join(parts)}'
    if any(g.get('kind') == 'design' for g in result.gates):
        line += '; one map per condition, so this is a difference between these two maps, not yet between conditions'
    # a default the data put in question (the Choices line's "(default, the data decide)"): the sentence carries it as
    # the page does, so the summary does not rest on a reading the page says to redo first
    for choice in getattr(result, 'choices', None) or []:
        if choice.get('how') == 'data' and choice.get('fact'):
            line += f'; read at {choice["param"]}={choice["value"]!r}, though {choice["fact"]}'
    return line[0].upper() + line[1:] + '.'


class Session:
    """The demo as a session of the work folder (<work>/sessions/<id>/session.json, as `hic ask` writes it), so
    `hic ui` and `hic history` show it with its question."""

    def __init__(self):
        from hicrun.setup import ask
        self.ask, self.work = ask, config.work().expanduser().resolve()
        self.id = ask.new_id()
        self.folder = self.work / 'sessions' / self.id
        self.folder.mkdir(parents=True)
        self.record = {'id': self.id, 'question': QUESTION, 'agent': 'hic demo', 'model': '', 'started': ask.now(),
                       'pid': os.getpid(), 'host': os.uname().nodename,
                       'ended': None, 'status': 'running', 'data': [NAME], 'answer': 'answer.md', 'transcript': '',
                       'call_attribution': 'session_id', 'calls': [],
                       'command': ['hic', 'query', 'compartment_comparison', NAME, 'reference=UT', 'condition=IAA']}
        ask.write_session(self.folder, self.record)

    def end(self, status, answer, error=None):
        if answer:
            (self.folder / 'answer.md').write_text(answer)
        self.record.update(ended=self.ask.now(), status=status,
                           calls=self.ask.session_folders(self.work, self.id), **({'error': error} if error else {}))
        self.ask.write_session(self.folder, self.record)
        from hicrun import session_folder
        session_folder.finish(self.work, self.id)


if __name__ == '__main__':
    sys.exit(main())
