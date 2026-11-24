"""E3 (row 8): since E2 the engine computes the digest of a declared file, so the path alone is enough. No concept, operator
or measure text of the core set may ask the caller for a SHA-256 or a digest (the text told agents to hash their own files)."""
import re

import yaml

from tests.helpers.library_tree import REPO

CORE = REPO / 'sets/core'
DIRECTORIES = ('vocabulary/concepts', 'operators', 'measures')
# keys whose text records where a number or a file came from (a citation, a pinned image or script), not what the caller gives
PROVENANCE = {'reference', 'source', 'sources', 'image_sha256', 'sha256', 'script_sha256', 'script', 'dependencies', 'same',
              'differs', 'basis_source'}
WORDS = re.compile(r'sha-?256|digest|checksum', re.I)
ENGINE_DOES_IT = re.compile(r'engine (computes|verifies|hashes)|computes (its|the file.s) digest', re.I)


def _texts(value, key=''):
    if isinstance(value, dict):
        for k, v in value.items():
            if k not in PROVENANCE:
                yield from _texts(v, k)
    elif isinstance(value, list):
        for item in value:
            yield from _texts(item, key)
    elif isinstance(value, str):
        yield key, value


def asks_for_a_digest(text):
    return [s for s in re.split(r'(?<=[.;])\s+', text) if WORDS.search(s) and not ENGINE_DOES_IT.search(s)]


def test_the_check_reads_an_ask_and_leaves_the_engines_own_digest_alone():
    assert asks_for_a_digest('declares the compared condition and count_matrix with path and SHA-256.')
    assert asks_for_a_digest('the count_matrix file record (path and SHA-256)')
    assert not asks_for_a_digest("declares the count_matrix by its path (the engine computes the file's digest).")


def test_no_concept_operator_or_measure_text_asks_the_caller_for_a_digest():
    found = []
    for directory in DIRECTORIES:
        for path in sorted((CORE / directory).glob('*.yaml')):
            for key, text in _texts(yaml.safe_load(path.read_text())):
                found += [f'{path.relative_to(CORE)} {key}: {s[:120]}' for s in asks_for_a_digest(text)]
    assert not found, found
