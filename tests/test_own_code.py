"""Headless Claude Code and Codex (hic ask, hic serve) run as the person's own agent on this machine: their files,
PATH, tools and network, no permission prompts (12-11). A hic serve profile can say own_code: off. The tests build the
command; they start no agent."""
from pathlib import Path

import pytest
import yaml

from hicrun.serve import profiles
from hicrun.setup import ask


def test_one_rule_for_both_harnesses(monkeypatch):
    for agent in ('claude', 'codex'):
        for engine in ('apptainer', 'docker', 'podman'):
            assert ask.decide(agent, engine).mode == 'host'
        assert ask.decide(agent, '').refusal.startswith('No container engine is usable on this machine')
    off = ask.decide('claude', 'apptainer', {'own_code': 'off'})
    assert off.mode == 'off' and '(own_code: off in the profile)' in off.note and off.prompt == ask.NO_OWN_CODE
    # Codex with own code off: the true reason, and the way out
    from hicrun.setup import doctor
    monkeypatch.setattr(doctor, 'codex_sandbox_starts', lambda: False)         # no user namespaces (Ubuntu 24.04)
    off = ask.decide('codex', 'apptainer', {'own_code': 'off'}).refusal
    assert off.startswith('Codex cannot run its own sandbox on this machine (it needs user namespaces')
    assert 'Choose own code on (the default) or Claude Code' in off
    assert 'hic ask --agent claude' in ask.decide('codex', 'apptainer', {'own_code': 'off'}, cli=True).refusal
    monkeypatch.setattr(doctor, 'codex_sandbox_starts', lambda: True)
    assert 'Apptainer, which runs every hic analysis, cannot start inside it' in \
        ask.decide('codex', 'apptainer', {'own_code': 'off'}).refusal
    assert ask.decide('codex', 'docker', {'own_code': 'off'}).refusal == ''
    argv = ask.agent_command('claude', '/bin/claude', Path('/s'), Path('/w'), 'm', 'host')
    assert '--dangerously-skip-permissions' in argv and argv[-2:] == ['--model', 'm']
    assert '--allowedTools' in ask.agent_command('claude', 'claude', Path('/s'), Path('/w'), None, 'off')
    argv = ask.agent_command('codex', '/bin/codex', Path('/s'), Path('/w'), 'm', 'host')
    assert argv[:2] == ['/bin/codex', 'exec'] and argv[argv.index('--sandbox') + 1] == 'danger-full-access'
    assert 'approval_policy="never"' in argv and argv[-3:] == ['-m', 'm', '-'] and '--add-dir' not in argv


def test_a_profile_may_set_own_code(tmp_path, monkeypatch):
    monkeypatch.setattr(profiles, 'path', lambda: tmp_path / 'profiles.yaml')
    (tmp_path / 'profiles.yaml').write_text(yaml.safe_dump({'profiles': [
        {'name': 'kept', 'harness': 'claude', 'own_code': 'off'}, {'name': 'plain', 'harness': 'claude'}]}))
    assert profiles.get('kept')['own_code'] == 'off' and 'own_code' not in profiles.get('plain')
    (tmp_path / 'profiles.yaml').write_text(yaml.safe_dump({'profiles': [{'name': 'x', 'harness': 'claude',
                                                                          'own_code': 'sandbox'}]}))
    with pytest.raises(ValueError, match='own_code is one of host, off'):
        profiles.load()


def test_the_prompt_says_nothing_of_permissions_unless_own_code_is_off(tmp_path):
    off = ask.prompt_text('Q?', ['d'], [], tmp_path, tmp_path, ask.NO_OWN_CODE)
    own = ask.prompt_text('Q?', ['d'], [], tmp_path, tmp_path, ask.decide('claude', 'apptainer').prompt)
    assert 'scripts of your own are refused' in off and 'sandbox' not in off
    assert 'are refused' not in own and 'sandbox' not in own and 'numpy' not in own
