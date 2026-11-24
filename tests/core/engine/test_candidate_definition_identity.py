"""A workspace candidate pins what a registered upstream measure uses, read from two copies of the shipped set.

The end-to-end refusal (a defining run, then replays) is tests/e2e/test_candidate_pins.py; this one needs no run."""
import shutil

from hicagent.candidate_measures import _changed, _changed_dependencies, definition_identity
from hicagent.library.load import load
from hicagent.library.sets import assemble_sources
from tests.helpers.library import reached_helper
from tests.helpers.library_tree import REPO, SYNTH_SET

MEASURE, ASSEMBLY = 'reference_pc1', 'synth1'
SYNTH1_ARMS = 'd4563f2697d6016ecbaf02faf6e40f6dd8dd647b4048d55ab4ea94da36391911'
MM9_FASTA = '6429e78271f8a9d842cf42e6f831ac11e9d3ad2bf5ca550cc20931b38bc8b843'


def _copy(tmp_path, name, edits):
    """The library of core + lab + synth from private copies, with edits under core/… or synth/…."""
    root = tmp_path / name
    shutil.copytree(REPO, root / 'repo', ignore=shutil.ignore_patterns('deferred', '__pycache__', '.git'))
    shutil.copytree(SYNTH_SET, root / 'synth', ignore=shutil.ignore_patterns('__pycache__'))
    for relative, change in edits:
        where, _, rest = relative.partition('/')
        path = (root / 'repo/sets/core' if where == 'core' else root / 'synth') / rest
        path.write_text(change(path.read_text()))
    return load(assemble_sources(root / 'repo', ['lab', str(root / 'synth')], root / 'tree'))


def _append(text):
    return lambda old: old + text


def _identity(library):
    return definition_identity(library, MEASURE, assemblies=[ASSEMBLY])


def _doc(identity):
    return {'format': 3, 'name': 'positive_share', 'asset_imports': {}, 'check_versions': {},
            'upstream': {'axis': {'measure': MEASURE, 'identity': identity}}}


def test_the_pin_follows_the_parts_a_registered_measure_uses_and_nothing_else(tmp_path):
    base = _identity(_copy(tmp_path, 'base', []))
    assert {'operator compartment_call', 'check pc1_orientation', 'fragment reference-track',
            f'reference {ASSEMBLY}'} <= base.keys()

    unrelated = _copy(tmp_path, 'unrelated', [
        ('core/operators/decay_ratio.py', _append('\n# an unrelated operator edit\n')),
        ('core/fragments/loop-calls/fragment.yaml', _append('\nnote: an unrelated fragment edit\n')),
        ('core/measures/decay_slope.yaml', _append('\n# an unrelated measure edit\n')),
        ('core/references/assemblies/mm9.yaml', lambda s: s.replace(MM9_FASTA, 'f' * 64)),   # another assembly's entry
    ])
    assert _identity(unrelated) == base
    assert _changed_dependencies(unrelated, _doc(base)) is None

    reference = _copy(tmp_path, 'reference', [('synth/references/assemblies/synth1.yaml', lambda s: s.replace(SYNTH1_ARMS, 'e' * 64))])
    assert _changed(base, _identity(reference)) == f'reference {ASSEMBLY}'
    refused = _changed_dependencies(reference, _doc(base))
    assert refused is not None and f'reference {ASSEMBLY}' in refused

    helper, helper_edit = reached_helper(REPO / 'sets/core/operators', 'compartment_call.py')
    used = _copy(tmp_path, 'used', [
        ('core/checks/pc1_orientation/check.py', _append('\n# a used check edit\n')),
        ('core/fragments/reference-track/fragment.yaml', _append('\nnote: a used fragment edit\n')),
        # the code of an operator is what its closure reaches, not the bytes of a file: only a helper it reaches moves it
        (f'core/operators/{helper}', helper_edit),
    ])
    changed = {part for part, digest in _identity(used).items() if base.get(part) != digest}
    assert {'check pc1_orientation', 'fragment reference-track', 'operator compartment_call'} <= changed
    assert f'reference {ASSEMBLY}' not in changed
