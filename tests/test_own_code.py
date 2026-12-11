"""Headless Claude Code and Codex (hic ask, hic serve) run with full access, as the person's own agent on this machine:
their files, PATH, tools and network, no permission prompts (12-11: no allow rules, no restricted mode). A profile that
still sets the retired own_code is refused with one line. The tests build the command; they start no agent."""
from pathlib import Path

import yaml

from hicrun.serve import jobs, profiles
from hicrun.setup import ask


def test_one_rule_for_both_harnesses_and_the_retired_own_code_is_refused():
    for agent in ('claude', 'codex'):
        for engine in ('apptainer', 'docker', 'podman'):
            access = ask.decide(agent, engine)
            assert not access.blocker and access.note.startswith('full access')
        assert ask.decide(agent, '').refusal.startswith('No container engine is usable on this machine')
        gone = ask.decide(agent, 'apptainer', {'name': 'p', 'own_code': 'off'}).refusal
        assert gone.startswith('p: own_code is gone;') and 'Remove own_code from this profile' in gone
    argv = ask.agent_command('claude', '/bin/claude', Path('/s'), Path('/w'), 'm')
    assert '--dangerously-skip-permissions' in argv and argv[-2:] == ['--model', 'm'] and '--allowedTools' not in argv
    argv = ask.agent_command('codex', '/bin/codex', Path('/s'), Path('/w'), 'm')
    assert argv[:2] == ['/bin/codex', 'exec'] and argv[argv.index('--sandbox') + 1] == 'danger-full-access'
    assert 'approval_policy="never"' in argv and argv[-3:] == ['-m', 'm', '-'] and '--add-dir' not in argv


def test_a_profile_that_still_sets_own_code_is_listed_as_unavailable(tmp_path, monkeypatch):
    monkeypatch.setattr(profiles, 'path', lambda: tmp_path / 'profiles.yaml')
    (tmp_path / 'profiles.yaml').write_text(yaml.safe_dump({'profiles': [
        {'name': 'kept', 'harness': 'claude', 'own_code': 'off'}, {'name': 'plain', 'harness': 'claude'}]}))
    assert 'own_code' not in profiles.get('plain')
    assert [b.kind for b in jobs.blockers(profiles.get('kept'))] == ['profile']
