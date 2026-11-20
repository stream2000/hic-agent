"""scripts/release/check.py (C-TOOL-1): a release tree with a lab path or a personal email is refused with a non-zero
exit, and a clean tree passes. Names of machines, people and gateways are private patterns: they come from a pattern
file given with --patterns or HICAGENT_RELEASE_PATTERNS, and a Python string split into pieces is joined before the
rules run. The tests use synthetic words only; the planted strings are assembled from pieces so this file does not trip
the scan it tests. The check reads a git revision, so it needs git (the clean-env image has none)."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(shutil.which('git') is None, reason='the release check reads a git revision; no git here')

CHECK = Path(__file__).resolve().parents[3] / 'scripts/release/check.py'
ALLOW = CHECK.with_name('ALLOW.tsv')

def assemble(*pieces):
    # a call, not a `+` of literals: the check joins literals, so literals joined here would trip it on this file
    return ''.join(pieces)


PLANTED = {
    'lab path': assemble('data_root = "/wor', 'k3/someone/data"\n'),
    'personal email': assemble('contact: alice', '@', 'lab.test\n'),
}
PRIVATE_ROWS = assemble('category\tregex\tnote\nhost\t\\b(zebra', 'host|yak', 'host)\\b\tsynthetic machine names\n')


def git(repo, *args):
    subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@example.com', *args],
                   check=True, capture_output=True)


def release_tree(tmp_path, extra=None):
    repo = tmp_path / 'tree'
    repo.mkdir(parents=True)
    git(repo, 'init', '-q')
    (repo / 'LICENSE').write_text('Apache License\n')
    (repo / 'NOTICE').write_text('notice\n')
    (repo / 'pyproject.toml').write_text('[project]\nname = "x"\nlicense = "Apache-2.0"\n')
    (repo / 'module.py').write_text('VALUE = 1\n')
    for name, text in (extra or {}).items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    git(repo, 'add', '-A')
    git(repo, 'commit', '-q', '-m', 'tree')
    return repo


def check(repo, *args, rev='HEAD', **extra_env):
    # the caller's own pattern source (a lab developer exports it) must not leak into the tests
    env = {key: value for key, value in os.environ.items() if key != 'HICAGENT_RELEASE_PATTERNS'}
    env.update(extra_env)
    return subprocess.run([sys.executable, str(CHECK), '--repo', str(repo), '--rev', rev, *args],
                          capture_output=True, text=True, env=env)


def pattern_file(tmp_path):
    path = tmp_path / 'private-patterns.tsv'
    path.write_text(PRIVATE_ROWS)
    return path


def test_a_clean_tree_passes(tmp_path):
    done = check(release_tree(tmp_path))
    assert done.returncode == 0, done.stdout


def test_a_planted_private_string_blocks_the_release_and_is_not_printed(tmp_path):
    for kind, text in PLANTED.items():
        done = check(release_tree(tmp_path / kind.replace(' ', '-'), {'planted.txt': text}))
        assert done.returncode == 1, (kind, done.stdout)
        assert 'planted.txt' in done.stdout  # the file is named ...
        assert text.strip() not in done.stdout  # ... the matched text is not repeated


def test_without_a_pattern_file_only_generic_rules_run_and_it_says_so_once(tmp_path):
    done = check(release_tree(tmp_path, {'notes.txt': assemble('run it on zebra', 'host\n')}))
    assert done.returncode == 0, done.stdout
    assert done.stdout.count('no private pattern file given') == 1


def test_a_pattern_file_adds_a_rule(tmp_path):
    repo = release_tree(tmp_path, {'notes.txt': assemble('run it on zebra', 'host first\n')})
    patterns = pattern_file(tmp_path)
    done = check(repo, '--patterns', str(patterns))
    assert done.returncode == 1, done.stdout
    assert 'notes.txt' in done.stdout and 'no private pattern file given' not in done.stdout
    assert assemble('zebra', 'host') not in done.stdout
    # the same file through the environment variable
    assert check(repo, HICAGENT_RELEASE_PATTERNS=str(patterns)).returncode == 1
    # a tree without the word still passes with the file
    assert check(release_tree(tmp_path / 'clean'), '--patterns', str(patterns)).returncode == 0


def test_a_missing_pattern_file_is_one_plain_error(tmp_path):
    done = check(release_tree(tmp_path), '--patterns', str(tmp_path / 'absent.tsv'))
    assert done.returncode == 2
    assert done.stderr.count('pattern file not found') == 1 and 'Traceback' not in done.stderr


def test_a_split_literal_is_joined_before_the_rules_run(tmp_path):
    split = {
        'implicit.py': 'NAME = "zebra" "host"\n',
        'plus.py': 'NAME = "zeb" + "ra" + "host"\n',
        'joined.py': 'NAMES = "".join(("yak", "host"))\n',
        'multiline.py': 'NAME = (\n    "zebra"\n    "host"\n)\n',
    }
    repo = release_tree(tmp_path, split)
    patterns = pattern_file(tmp_path)
    done = check(repo, '--patterns', str(patterns))
    assert done.returncode == 1, done.stdout
    for name in split:
        assert any(row.startswith(f'host\t{name}\t') and row.endswith('\tjoined') for row in done.stdout.splitlines()), (name, done.stdout)
    # a name built from a variable is not folded, and unrelated joins are not hits
    clean = release_tree(tmp_path / 'clean', {'ok.py': 'A = "zebra"\nB = A + "x"\nC = "-".join(("a", "b"))\n'})
    assert check(clean, '--patterns', str(patterns)).returncode == 0


def test_the_check_scans_its_own_source_with_no_exemption(tmp_path):
    # Its source and this test's are committed into a throwaway tree like any other files and must pass the generic
    # rules. The private rules are lab-side, so the real names are checked by running the lab pattern file on the repo.
    own = {'scripts/release/check.py': CHECK.read_text(), 'scripts/release/ALLOW.tsv': ALLOW.read_text(),
           'test_release_check.py': Path(__file__).read_text()}
    done = check(release_tree(tmp_path, own))
    assert done.returncode == 0, done.stdout


def test_public_without_a_pattern_source_is_an_error(tmp_path):
    repo = release_tree(tmp_path)
    header_only = tmp_path / 'header-only.tsv'
    header_only.write_text('category\tregex\tnote\n')
    for args in ((), ('--patterns', str(header_only))):
        done = check(repo, '--public', *args)
        assert done.returncode == 2, (args, done.stdout)
        assert done.stderr.count('--public needs the private patterns') == 1 and 'Traceback' not in done.stderr
    # a real pattern source lets the run go on (the identity of this throwaway tree is not the public one: blockers, not an error)
    assert check(repo, '--public', '--patterns', str(pattern_file(tmp_path))).returncode == 1
    # without --public the note stays and the run passes
    assert 'no private pattern file given' in check(repo, '--patterns', str(header_only)).stdout


def test_a_bad_regex_in_the_pattern_file_is_one_plain_error_naming_the_line(tmp_path):
    bad = tmp_path / 'bad.tsv'
    bad.write_text('category\tregex\tnote\nhost\tfine\tok\nhost\t(unclosed\toops\n')
    done = check(release_tree(tmp_path), '--patterns', str(bad))
    assert done.returncode == 2 and 'bad.tsv:3' in done.stderr and 'Traceback' not in done.stderr
    assert 'unclosed' not in done.stderr  # the regex text is not echoed


def hidden_forms():
    word = assemble('zebra', 'host')
    codes = ','.join(str(ord(char)) for char in word)
    return {
        'class.py': 'NAME = "' + word[:5] + '[' + word[5] + ']' + word[6:] + '"\n',
        'class.txt': 'see ' + word[:3] + '[' + word[3] + ']' + word[4:] + ' for details\n',
        'escape.py': 'NAME = "' + word[:5] + '\\x' + format(ord(word[5]), '02x') + word[6:] + '"\n',
        'fstring.py': 'NAME = f"' + word[:5] + '" f"' + word[5:] + '{1}"\n',
        'chr.py': 'NAME = "".join(map(chr, (' + codes + ',)))\n',
        'chr_plus.py': 'NAME = ' + ' + '.join(f'chr({ord(char)})' for char in word) + '\n',
        'bytes.py': 'NAME = b"' + word[:5] + '" b"' + word[5:] + '"\n',
        'raw.py': 'NAME = r"' + word[:5] + '\\x' + format(ord(word[5]), '02x') + word[6:] + '"\n',
        'escape.yaml': 'name: "' + word[:5] + '\\u' + format(ord(word[5]), '04x') + word[6:] + '"\n',
    }


def test_hidden_forms_of_a_pattern_word_are_caught(tmp_path):
    forms = hidden_forms()
    done = check(release_tree(tmp_path, forms), '--patterns', str(pattern_file(tmp_path)))
    assert done.returncode == 1, done.stdout
    for name in forms:
        assert any(row.startswith(f'host\t{name}\t') for row in done.stdout.splitlines()), (name, done.stdout)


def test_an_escaped_cjk_literal_is_caught_as_cjk(tmp_path):
    escape = assemble('\\', 'u4e2d')   # written so that this file holds no escape the check would decode
    done = check(release_tree(tmp_path, {'escaped.py': f'TEXT = "{escape}"\n', 'escaped.json': f'{{"t": "{escape}"}}\n'}))
    assert done.returncode == 1, done.stdout
    for name in ('escaped.py', 'escaped.json'):
        assert any(row.startswith(f'cjk\t{name}\t') for row in done.stdout.splitlines()), (name, done.stdout)


OLD_CHECK = '08e69fde:scripts/release/check.py'
# lines of that file that spelled out private names, as split literals or with one-character classes
OLD_PRIVATE_LINES = {20, 23, 27, 28, 59, 60}


def test_the_old_check_with_its_private_lines_is_caught_by_the_lab_file(tmp_path):
    lab_file = os.environ.get('HICAGENT_RELEASE_PATTERNS')
    root = CHECK.parents[2]
    old = subprocess.run(['git', '-C', str(root), 'show', OLD_CHECK], capture_output=True, text=True)
    if not lab_file or not Path(lab_file).is_file() or old.returncode:
        pytest.skip('needs the lab pattern file in HICAGENT_RELEASE_PATTERNS and the pre-cleanup history')
    repo = release_tree(tmp_path, {'old_check.py': old.stdout})
    done = check(repo, '--patterns', lab_file)
    caught = {int(row.split('\t')[2]) for row in done.stdout.splitlines()
              if row.split('\t')[1:2] == ['old_check.py'] and row.split('\t')[2:3] and row.split('\t')[2].isdigit()}
    assert OLD_PRIVATE_LINES <= caught, f'{len(OLD_PRIVATE_LINES - caught)} of {len(OLD_PRIVATE_LINES)} private lines not caught'


def test_an_escape_that_is_not_a_code_point_is_left_as_text(tmp_path):
    big = assemble('\\', 'U00110000')
    done = check(release_tree(tmp_path, {'paths.txt': f'C:{big}sers and {big}\n'}))
    assert done.returncode == 0 and 'Traceback' not in done.stderr, (done.stdout, done.stderr)
