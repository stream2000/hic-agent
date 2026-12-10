"""Headless Claude Code runs code of its own in the Apptainer sandbox the evaluation uses (hicrun.sandbox), where
Apptainer runs the jobs; elsewhere it keeps hic's analysis and reading commands, and a hic serve profile can say
otherwise. The tests build the command; they run no container."""
import sys
from pathlib import Path

import pytest
import yaml

from hicrun import config, sandbox
from hicrun.serve import profiles
from hicrun.setup import ask


def test_one_rule_for_both_harnesses_and_each_launched_as_the_evaluation_launches_it(monkeypatch):
    monkeypatch.setattr(sandbox, 'available', lambda: True)
    for agent in ('claude', 'codex'):
        assert ask.decide(agent, 'apptainer').mode == 'sandbox'
        assert ask.decide(agent, 'docker').mode == 'off'                  # the jobs could not start inside
        assert ask.decide(agent, 'apptainer', {'own_code': 'host'}).mode == 'host'
        assert ask.decide(agent, '').refusal.startswith('No container engine is usable on this machine')
    off = ask.decide('claude', 'apptainer', {'own_code': 'off'})
    assert off.mode == 'off' and '(own_code: off in the profile)' in off.note and off.prompt == ask.NO_OWN_CODE
    monkeypatch.setattr(sandbox, 'available', lambda: False)
    assert ask.decide('claude', 'apptainer').note.startswith(f'own code off ({ask.NO_SANDBOX})')
    assert 'only in the Apptainer sandbox' in ask.decide('codex', 'apptainer').refusal      # never raised here
    assert 'hic ask --agent claude' in ask.decide('codex', 'apptainer', cli=True).refusal
    # Codex with own code off: the true reason, and the ways out, own_code: host offered with what it means
    from hicrun.setup import doctor
    monkeypatch.setattr(doctor, 'codex_sandbox_starts', lambda: False)         # no user namespaces (Ubuntu 24.04)
    off = ask.decide('codex', 'apptainer', {'own_code': 'off'}).refusal
    assert off.startswith('Codex cannot run its own sandbox on this machine (it needs user namespaces')
    assert 'Choose own code in the sandbox (the default) or Claude Code' in off and 'no sandbox)' in off
    monkeypatch.setattr(doctor, 'codex_sandbox_starts', lambda: True)
    assert 'Apptainer, which runs every hic analysis, cannot start inside it' in \
        ask.decide('codex', 'apptainer', {'own_code': 'off'}).refusal
    argv = ask.agent_command('claude', '/opt/agent/claude', Path('/s'), Path('/w'), 'm', 'sandbox')
    assert '--dangerously-skip-permissions' in argv and argv[-2:] == ['--model', 'm']
    assert '--allowedTools' in ask.agent_command('claude', 'claude', Path('/s'), Path('/w'), None, 'off')
    argv = ask.agent_command('codex', '/opt/agent/codex', Path('/s'), Path('/w'), 'm', 'sandbox')   # as eval/run.py
    assert argv[:2] == ['/opt/agent/codex', 'exec'] and argv[argv.index('--sandbox') + 1] == 'danger-full-access'
    assert 'approval_policy="never"' in argv and argv[-3:] == ['-m', 'm', '-'] and '--add-dir' not in argv


def test_codex_gets_its_login_config_and_model_catalog_from_the_profiles_codex_home(tmp_path, monkeypatch):
    """A profile's CODEX_HOME (a gateway's config.toml and the model catalog it names) is bound into the sandbox's
    home; the host path itself does not go in, and the profile's other keys do."""
    codex_home = tmp_path / 'codex-home'
    codex_home.mkdir()
    catalog = tmp_path / 'models.json'
    catalog.write_text('{}')
    (codex_home / 'config.toml').write_text(f'model_provider = "my-gateway"\nmodel_catalog_json = "{catalog}"\n')
    (tmp_path / 'home').mkdir()
    own, binds, secrets = sandbox.agent_binds('codex', tmp_path / 'home', binary=Path(sys.executable),
                                             env={'CODEX_HOME': str(codex_home)})
    assert (codex_home / 'config.toml', '/home/agent/.codex/config.toml', 'ro') in binds
    assert (catalog, str(catalog), 'ro') in binds and secrets == ['.codex/config.toml']


def test_a_profile_may_set_own_code(tmp_path, monkeypatch):
    monkeypatch.setattr(profiles, 'path', lambda: tmp_path / 'profiles.yaml')
    (tmp_path / 'profiles.yaml').write_text(yaml.safe_dump({'profiles': [
        {'name': 'mac', 'harness': 'claude', 'own_code': 'host'}, {'name': 'plain', 'harness': 'claude'}]}))
    assert profiles.get('mac')['own_code'] == 'host' and 'own_code' not in profiles.get('plain')
    (tmp_path / 'profiles.yaml').write_text(yaml.safe_dump({'profiles': [{'name': 'x', 'harness': 'claude',
                                                                          'own_code': 'yes'}]}))
    with pytest.raises(ValueError, match='own_code is one of sandbox, off, host'):
        profiles.load()


def test_the_prompt_says_what_own_code_may_do(tmp_path):
    off = ask.prompt_text('Q?', ['d'], [], tmp_path, tmp_path, ask.NO_OWN_CODE)
    boxed = ask.prompt_text('Q?', ['d'], [], tmp_path, tmp_path, ask.SANDBOX_CODE)
    assert 'scripts of your own are refused' in off and 'sandbox' not in off
    assert 'runs too' in boxed and 'apptainer exec' in boxed and 'are refused' not in boxed


def test_the_sandbox_sees_the_work_folder_the_registered_files_and_hic(tmp_path, monkeypatch):
    work, images, refs, registry = (tmp_path / n for n in ('work', 'images', 'refs', 'registry'))
    for place in (work / 'sessions' / 's1', images, refs, registry):
        place.mkdir(parents=True)
    maps = tmp_path / 'maps'
    maps.mkdir()
    (maps / 'a.mcool').write_text('x')
    other_disk = tmp_path / 'disk2'
    other_disk.mkdir()
    (other_disk / 'b.mcool').write_text('x')
    (work / 'b.mcool').symlink_to(other_disk / 'b.mcool')      # a map linked into the work folder from another disk
    (registry / 'd.yaml').write_text(yaml.safe_dump({'samples': {'a': {'files': {'mcool': {'path': str(maps / 'a.mcool')}},
                                                                      'condition': 'a'},
                                                                'b': {'files': {'mcool': {'path': str(work / 'b.mcool')}},
                                                                      'condition': 'b'}},
                                                     'notes': ['not/a/file']}))
    secret = tmp_path / 'elsewhere.tsv'
    secret.write_text('x')
    for key, value in (('HICRUN_IMAGES', images), ('HICRUN_REFERENCES', refs), ('HICRUN_REGISTRY', registry),
                       ('HICRUN_CONFIG', tmp_path / 'config.yaml'), ('HICRUN_DATA', tmp_path / 'downloads')):
        monkeypatch.setenv(key, str(value))
    (tmp_path / 'config.yaml').write_text('cores: 4\n')
    config.config.cache_clear()
    monkeypatch.setattr(sandbox, 'agent_binary', lambda agent: Path(sys.executable))
    (tmp_path / 'tmp').mkdir()
    monkeypatch.setattr('tempfile.gettempdir', lambda: str(tmp_path / 'tmp'))
    env = {'HICRUN_SESSION_ID': 's1', 'HICRUN_MODE': 'interactive', 'ANTHROPIC_BASE_URL': 'http://127.0.0.1:1',
           'BASH_DEFAULT_TIMEOUT_MS': '7200000', 'HOME': '/home/someone', 'PATH': '/nope', 'SECRET_TOKEN': 'x',
           'CLAUDE_CODE_SESSION_ID': 'launcher', 'CLAUDE_CONFIG_DIR': '/home/someone/.claude-2', 'PROFILE_KEY': 'k'}
    sheet = tmp_path / 'sheets' / 'samplelist.txt'
    sheet.parent.mkdir()
    sheet.write_text('pairs\n')
    argv, host, box = ask.sandbox_command(work / 'sessions' / 's1', work, env, keep=['PROFILE_KEY'], side=[str(sheet)])
    config.config.cache_clear()
    binds = [a for i, a in enumerate(argv) if i and argv[i - 1] == '-B']
    assert f'{work}:{work}:rw' in binds and f'{maps / "a.mcool"}:{maps / "a.mcool"}:ro' in binds
    # written on first need (an image, a reference, a registration, a download): read-write
    for place in (registry, images, refs, tmp_path / 'downloads'):
        assert f'{place}:{place}:rw' in binds, place
    assert f'{other_disk / "b.mcool"}:{other_disk / "b.mcool"}:ro' in binds      # the linked map's own file
    assert f'{sheet}:{sheet}:ro' in binds                            # a side file given with the question
    assert box.parent == tmp_path / 'tmp' and box.name.startswith('hic-sandbox-') and box.name != 'hic-sandbox-s1'
    assert box.stat().st_mode & 0o777 == 0o700                        # private, and not guessable
    assert not any(str(secret) in b for b in binds)                  # a file no registration names stays out
    assert '--contain' in argv and '--containall' not in argv         # host process ids: hicrun.detach stops the calls
    assert argv[argv.index('--pwd') + 1] == str(work / 'sessions' / 's1')
    inner = dict(a.split('=', 1) for a in argv[argv.index('-i') + 1:])
    assert inner['HICRUN_WORK'] == str(work) and inner['HICRUN_SESSION_ID'] == 's1' and inner['HOME'] == '/home/agent'
    assert inner['ANTHROPIC_BASE_URL'] == 'http://127.0.0.1:1' and 'SECRET_TOKEN' not in inner
    assert inner['PROFILE_KEY'] == 'k' and not any(k.startswith('CLAUDE_') for k in inner)   # the login is bound
    assert inner['HICRUN_DATA'] == str(tmp_path / 'downloads')
    assert inner['HICRUN_CONFIG'] == f'{ask.CONFIG_INSIDE}/config.yaml'
    written = yaml.safe_load((box / 'rootfs' / ask.CONFIG_INSIDE.lstrip('/') / 'config.yaml').read_text())
    assert written['cores'] == 4 and host['APPTAINER_TMPDIR'] == str(box / 'tmp') and 'SECRET_TOKEN' not in host
    assert (box / 'rootfs' / 'etc' / 'passwd').read_text().count('agent') == 2
