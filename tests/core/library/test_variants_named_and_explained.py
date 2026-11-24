"""Every registered variant has a title and a meaning: find's first page lists each one by both (a variant without
`means` made every find call fail, 2026-11-21)."""
import yaml

from tests.helpers.library_tree import REPO


def test_every_variant_has_title_and_means():
    missing = []
    for path in sorted(REPO.glob('sets/*/variants/*.yaml')):
        spec = yaml.safe_load(path.read_text())
        if spec.get('kind') != 'variant':
            continue
        missing += [f'{path.relative_to(REPO)}: {key}' for key in ('title', 'means') if not spec.get(key)]
    assert not missing, missing
