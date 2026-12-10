"""The agent profiles of `hic serve`: which headless agent runs a question, under which model.

A profile is `{name, harness, model, env, note}`. The harness is the coding agent's command (claude, codex, agy); the
model is its own model name; env is handed to the agent when it starts and is never written to a session record, the
page or the prompt, so a profile can point Claude Code at a local model (ANTHROPIC_BASE_URL) and keep the key in a
file: a value written as `file:/path` is read from that file when the agent starts.

The profiles are listed in `profiles.yaml` beside the config file (the folder of settings.db):

  profiles:
    - name: Claude Code · Opus
      harness: claude
      model: claude-opus-5-5
    - name: Claude Code · local Qwen
      harness: claude
      model: qwen4-local
      note: local model on this server
      env:
        ANTHROPIC_BASE_URL: http://127.0.0.1:8001
        ANTHROPIC_AUTH_TOKEN: file:~/.hicagent/secrets/qwen

How a Claude Code or Codex profile runs code of its own, `own_code:` (hicrun.setup.ask.decide): `sandbox`, the
default, in an Apptainer sandbox where Apptainer runs the jobs (the agent the evaluation measures), else off; `off`,
Claude Code with hic's analysis and reading commands only, Codex in its own workspace sandbox (Docker or Podman);
`host`, permissions skipped (Codex: full access) with no sandbox, at the operator's risk. agy keeps its own sandbox.

With no such file, each of Claude Code and Codex that is on PATH and logged in is a profile of its default model. agy is
a profile only when the file names it (its headless mode is experimental)."""
from pathlib import Path

import yaml

from hicrun import settings
from hicrun.setup import agents as agent_setup
from hicrun.setup.ask import OWN_CODE

HARNESSES = ('claude', 'codex', 'agy')
LABEL = {'claude': 'Claude Code', 'codex': 'Codex', 'agy': 'Agy'}


def path():
    return settings.db_path().parent / 'profiles.yaml'


def _clean(entry):
    if not isinstance(entry, dict) or not entry.get('name') or entry.get('harness') not in HARNESSES:
        raise ValueError(f'a profile needs a name and a harness of {", ".join(HARNESSES)}: {entry!r}')
    own = entry.get('own_code')
    if own is not None and own not in OWN_CODE:
        raise ValueError(f'{entry["name"]}: own_code is one of {", ".join(OWN_CODE)}, not {own!r}')
    return {'name': str(entry['name']), 'harness': entry['harness'], 'model': str(entry.get('model') or ''),
            'env': {str(k): str(v) for k, v in (entry.get('env') or {}).items()}, 'note': str(entry.get('note') or ''),
            **({'own_code': own} if own else {})}


def load():
    """The profiles, from profiles.yaml, else one per logged-in agent on PATH."""
    file = path()
    if file.is_file():
        data = yaml.safe_load(file.read_text()) or {}
        found = [_clean(e) for e in data.get('profiles') or []]
        names = [p['name'] for p in found]
        if len(names) != len(set(names)):
            raise ValueError(f'{file}: profile names must differ')
        return found
    out = []
    for agent in agent_setup.detect():
        if agent['name'] in ('claude', 'codex') and agent['logged_in']:
            out.append({'name': LABEL[agent['name']], 'harness': agent['name'], 'model': '', 'env': {},
                        'note': 'the agent\'s default model'})
    return out


def get(name=None):
    """The profile called `name` (the first when none is named)."""
    found = load()
    if not found:
        raise ValueError('no agent profile: log in to Claude Code or Codex, or list profiles in ' + str(path()))
    if not name:
        return found[0]
    for profile in found:
        if profile['name'] == name:
            return profile
    raise ValueError(f'no profile {name!r}; profiles: {", ".join(p["name"] for p in found)}')


def public(profile):
    """The profile as a page or a tool may show it: no env."""
    return {k: profile[k] for k in ('name', 'harness', 'model', 'note')}


def resolved_env(profile):
    """The profile's env with `file:` values read; for the agent's process only."""
    out = {}
    for key, value in profile.get('env', {}).items():
        if value.startswith('file:'):
            value = Path(value[5:]).expanduser().read_text().strip()
        out[key] = value
    return out
