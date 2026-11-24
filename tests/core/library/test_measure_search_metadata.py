"""M3 metadata lint: every implemented measure of the core set carries what the catalog search (listing.search) matches on: a
title and `user_says` (or `answers`), and the search finds the measure by its own title. Every measure that lacks them is printed."""
import pytest
import yaml

from hicagent.finding import listing_module
from tests.helpers.engine import toy_workspace
from tests.helpers.library_tree import REPO

CORE = REPO / 'sets' / 'core'


def implemented():
    out = {}
    for path in sorted((CORE / 'measures').glob('*.yaml')):
        entry = yaml.safe_load(path.read_text()) or {}
        if entry.get('kind', 'measure') == 'measure' and entry.get('status') != 'not_implemented':
            out[entry.get('measure', path.stem)] = entry
    return out


def test_every_implemented_measure_carries_the_fields_the_search_matches_on():
    lacking = {name: [field for field, ok in (('title', bool(m.get('title'))), ('user_says or answers', bool(m.get('user_says') or m.get('answers'))))
                      if not ok] for name, m in implemented().items()}
    lacking = {name: fields for name, fields in lacking.items() if fields}
    for name, fields in lacking.items():
        print(f'{name} lacks {", ".join(fields)}')
    assert not lacking


def test_the_search_finds_every_implemented_measure_by_its_own_title(tmp_path):
    ws = toy_workspace(tmp_path)
    lib = ws.library()
    module = listing_module(lib)
    missed = [name for name, m in implemented().items()
              if m.get('title') and name not in [found for found, _ in module.search(lib, ws.dataset, m['title'])]]
    for name in missed:
        print(f'the search does not find {name} by its title')
    assert not missed
