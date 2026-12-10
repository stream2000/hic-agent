"""The settings a laboratory changes (hicrun.settings: hic settings, the Settings page of hic ui, hic doctor) and the
read-only MCP tools (hicrun.mcp). Synthetic fixtures only: a settings database under tmp_path, the faked measure of
test_given_sets, a faked export, and the MCP server spoken to through a subprocess."""
import json
import os
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from hicrun import api, catalog, config, export, ledger, run, settings, ui
from hicrun.ui.history import History

from test_given_sets import _two_maps

SRC = Path(__file__).resolve().parents[1] / 'src'


@pytest.fixture
def lab_config(tmp_path, monkeypatch):
    """A config file of its own (HICRUN_CONFIG), so the settings database is <tmp_path>/lab/settings.db."""
    folder = tmp_path / 'lab'
    folder.mkdir()
    path = folder / 'config.yaml'
    path.write_text('wait_max: 3m\ncores: 4\n')
    monkeypatch.setenv('HICRUN_CONFIG', str(path))
    for name in ('HICRUN_WAIT_MAX', 'HICRUN_CORES', 'HICRUN_UI_PORT'):
        monkeypatch.delenv(name, raising=False)
    config.config.cache_clear()
    yield path
    config.config.cache_clear()


def _source(key):
    return next(r for r in settings.runtime_rows() if r['key'] == key)


def test_order_environment_database_file_default(lab_config, monkeypatch):
    assert settings.db_path() == lab_config.parent / 'settings.db'
    assert settings.get('wait_every') == '1m' and _source('wait_every')['source'] == 'default'
    assert settings.get('wait_max') == '3m' and _source('wait_max')['source'] == 'config file'
    settings.change('wait_max', '5m', 'agents here have a 6-minute shell limit')
    assert settings.get('wait_max') == '5m' and _source('wait_max')['source'] == 'settings database'
    monkeypatch.setenv('HICRUN_WAIT_MAX', '7m')
    assert settings.get('wait_max') == '7m' and _source('wait_max')['source'] == 'environment'
    monkeypatch.delenv('HICRUN_WAIT_MAX')
    settings.change('wait_max', None, 'back to the file')
    assert settings.get('wait_max') == '3m'
    # a setting the rest of hicrun reads through config.config(): the database lies over the file, under the env
    assert config.cores() == 4
    settings.change('cores', '2', 'shared machine')
    assert config.cores() == 2
    monkeypatch.setenv('HICRUN_CORES', '6')
    config.config.cache_clear()
    assert config.cores() == 6
    # the folders stay in the config file
    with pytest.raises(settings.SettingError, match='config file'):
        settings.change('work', '/x', 'no')
    with pytest.raises(settings.SettingError, match='duration'):
        settings.change('wait_every', 'soon', 'no')
    assert 'settings database' in settings.sources_text() and 'cores' in settings.sources_text()


def test_every_change_keeps_who_when_old_new_and_a_reason(lab_config):
    with pytest.raises(settings.SettingError, match='reason'):
        settings.change('ui_port', '9000', '  ')
    settings.change('ui_port', '9000', 'port taken')
    settings.change('ui_port', '9001', 'still taken')
    with pytest.raises(settings.SettingError, match='nothing to change'):
        settings.change('ui_port', '9001', 'again')
    settings.change('ui_port', None, 'freed')
    rows = settings.history('ui_port')
    assert [(r['old'], r['new'], r['reason']) for r in rows] == [(9001, None, 'freed'), (9000, 9001, 'still taken'),
                                                                 (None, 9000, 'port taken')]
    assert all(r['by'] and r['at'][:4].isdigit() and r['at'][-6] in '+-' for r in rows)
    text = settings.history_text()
    assert 'still taken' in text and '(unset)' in text


def _lab_measure(tmp_path, monkeypatch):
    parameters = {'resolution': {'default': 5000, 'type': 'int', 'level': 'question', 'source': 's'},
                  'flank': {'default': 3, 'type': 'int', 'level': 'convention', 'source': 'Author 2020',
                            'choices': [3, 5, 7]},
                  'bins': {'default': 10, 'type': 'int', 'level': 'locked', 'source': 'what is measured'}}
    return _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 100}, parameters=parameters)


def test_a_laboratory_default_reaches_the_job_key_ledger_run_log_and_result_page(tmp_path, monkeypatch, lab_config):
    ds, seen = _lab_measure(tmp_path, monkeypatch)
    with pytest.raises(settings.SettingError, match='locked'):
        settings.change('calls.bins', '20', 'no')
    with pytest.raises(settings.SettingError, match='chosen for each question'):
        settings.change('calls.resolution', '10000', 'no')
    with pytest.raises(settings.SettingError, match='not one of'):
        settings.change('calls.flank', '4', 'no')
    with pytest.raises(settings.SettingError, match="definition's default"):
        settings.change('calls.flank', '3', 'no')
    settings.change('calls.flank', '5', 'our capture design')

    result = api.measure('calls', ds, samples=['a', 'b'])
    jobs = [j for j in seen if j['measure'] == 'calls']
    assert jobs and all(j['params']['flank'] == 5 for j in jobs)          # the job key hashes params
    lab = result.changed['flank']['lab_default']
    assert result.changed['flank']['value'] == 5 and lab['reason'] == 'our capture design' and lab['by']
    [row] = ledger.read('measure')
    assert row['params']['flank'] == 5 and row['changed']['flank']['lab_default']['reason'] == 'our capture design'
    assert 'flank = 5 (laboratory default, set by' in result.text and 'definition default 3' in result.text
    choice = next(c for c in result.choices if c['param'] == 'flank')
    assert choice['how'] == 'lab' and choice['decision'] == 'a laboratory default (hic settings history calls.flank)'
    runlog_text = (config.work() / 'RUNLOG.md').read_text()
    assert '\n   flank = 5 (laboratory default' in runlog_text
    from hicrun import runlog as rl
    assert [e['number'] for e in rl.entries()] == [1]          # the extra line is not a call
    # what an agent reads before the call says so too
    from hicrun.describe import _param_lines
    assert any('laboratory default here: 5' in line
               for line in _param_lines(catalog.get('calls')[1]['parameters'], ['flank'], asset='calls'))

    # a value given on the call wins; it is the caller's change, not the laboratory's
    seen.clear()
    given = api.measure('calls', ds, samples=['a', 'b'], flank=7)
    assert all(j['params']['flank'] == 7 for j in seen if j['measure'] == 'calls')
    assert 'lab_default' not in given.changed['flank']

    # the value is part of the job key
    recipe = tmp_path / 'r.py'
    recipe.write_text('pass\n')
    monkeypatch.setattr(catalog, 'images', lambda: {'img': {'sha256': 'x'}})
    monkeypatch.setattr(run.fetch, 'key_image', lambda name: 'x')
    key = lambda flank: run.job_key(recipe, 'img', {}, {'flank': flank, 'resolution': 5000}, {})[0]
    assert key(5) != key(3)

    # a stored default the definition no longer accepts is not applied, and the page says why
    record = catalog.get('calls')[1]
    record['parameters']['flank']['level'] = 'locked'
    assert settings.lab_defaults(record) == {}
    [row] = [r for r in settings.parameter_rows('calls') if r['lab']]
    assert 'locked' in row['lab']['not_applied']


def test_runtime_preparation_measures_take_no_laboratory_default(lab_config, monkeypatch):
    record = {'name': 'map_depth', 'parameters': {'x': {'default': 1, 'level': 'convention'}}}
    monkeypatch.setattr(catalog, 'get', lambda name: ('measure', record))
    with pytest.raises(settings.SettingError, match='prepare maps'):
        settings.change('map_depth.x', '2', 'no')


def test_export_replays_the_value_the_job_ran_with(tmp_path, monkeypatch, lab_config):
    work, assets = tmp_path / 'work', tmp_path / 'assets'
    recipe = assets / 'recipes' / 'example.py'
    recipe.parent.mkdir(parents=True)
    recipe.write_text('pass\n')
    image = tmp_path / 'example.sif'
    image.write_bytes(b'image')
    monkeypatch.setenv('HICRUN_ASSETS', str(assets))
    monkeypatch.setenv('HICRUN_WORK', str(work))
    monkeypatch.setattr(config, 'work', lambda: work)
    config.config.cache_clear()
    scope = {'core_commit': 'a' * 40, 'assets_commit': 'b' * 40, 'assets_digest': config.assets_digest(assets),
             'hicrun_version': '0.9.0'}
    monkeypatch.setattr(export.provenance, 'snapshot', lambda: scope)
    monkeypatch.setattr(export.catalog, 'images', lambda: {'example': {'sha256': export.sha256(image)}})
    monkeypatch.setattr(run, 'image_of', lambda _: (image, {}))
    job = work / 'jobs' / 'example' / '1'
    (job / 'out').mkdir(parents=True)
    (job / 'out' / 'n.tsv').write_text('n\n1\n')
    export.dump(job / 'job.json', {'inputs': {}, 'params': {'flank': 5}, 'references': {}, 'files': []})
    export.dump(job / 'result.json', {'tables': {'n': str(job / 'out' / 'n.tsv')}})
    call = work / 'measures' / 'example-1'
    call.mkdir(parents=True)
    (call / 'RESULT.md').write_text('# example\n')
    changed = {'flank': {'default': 3, 'value': 5, 'lab_default': {'reason': 'our design', 'by': 'u', 'at': '2026'}}}
    rows = [{'id': 'j1', 'kind': 'job', 'measure': 'example', 'label': 's', 'image': 'example',
             'image_sha256': export.sha256(image), 'recipe': 'example.py', 'recipe_sha256': export.sha256(recipe),
             'folder': str(job), 'outputs': {'n': export.sha256(job / 'out' / 'n.tsv')}, 'time': '2026-12-08T10:00:00+0900'},
            {'id': 'm1', 'kind': 'measure', 'measure': 'example', 'folder': str(call), 'params': {'flank': 5},
             'changed': changed, 'jobs': ['j1'], 'caller': 'direct', 'provenance': scope,
             'time': '2026-12-08T10:00:00+0900'}]
    (work / 'ledger.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    (work / 'RUNLOG.md').write_text(f'# Run log\n\n1. 01:00:00 measure example: ok — {call}/RESULT.md\n'
                                    '   flank = 5 (laboratory default, set by u on 2026: our design; definition default 3)\n')
    bundle = tmp_path / 'bundle'
    export.create(str(work), bundle)
    assert export.loads(bundle / 'calls.json')[0]['changed']['flank']['lab_default']['reason'] == 'our design'
    assert json.loads((bundle / 'replay.json').read_text())['jobs'][0]['arguments']['params'] == {'flank': 5}
    # where the bundle is replayed, another laboratory default does not change what the job is given
    monkeypatch.setattr(catalog, 'get', lambda name: ('measure', {'name': 'example', 'parameters': {
        'flank': {'default': 3, 'level': 'convention', 'type': 'int'}}}))
    settings.change('example.flank', '7', 'another lab')
    got = {}
    fresh = tmp_path / 'fresh'
    export.prepare(bundle, fresh, bundle / 'inputs')

    def fake_job(measure, label, recipe_name, *, inputs, params, **kwargs):
        got.update(params)
        (fresh / 'n.tsv').write_text('n\n1\n')
        return SimpleNamespace(error=None, tables={'n': str(fresh / 'n.tsv')}, files={})
    monkeypatch.setattr(run, 'run_job', fake_job)
    export.replay_job(bundle, fresh, 1)
    assert got == {'flank': 5}


def test_settings_page_shows_sources_parameters_and_history_and_takes_a_change(tmp_path, monkeypatch, lab_config):
    ds, _ = _lab_measure(tmp_path, monkeypatch)
    monkeypatch.setattr(catalog, 'measures', lambda: {'calls': catalog.get('calls')[1]})
    monkeypatch.setattr(catalog, 'queries', lambda: {})
    monkeypatch.setattr(catalog, 'methods', lambda: {})
    monkeypatch.setattr(catalog, 'keywords', lambda: {})
    settings.change('calls.flank', '5', 'our capture design')
    site = tmp_path / 'site'
    site.mkdir()
    ui.build(History(tmp_path / 'w'), site, settings_token='tok', catalog_groups=[])
    page = (site / 'settings.html').read_text()
    assert 'href="settings.html"' in page and 'config file' in page and 'wait_max' in page
    assert 'name="token" value="tok"' in page and 'our capture design' in page
    asset = (site / 'settings-asset-calls.html').read_text()
    assert 'Laboratory default' in asset and 'Author 2020' in asset           # the describe --detail text
    assert 'bins' in asset and 'locked' in asset and 'action="/settings"' in asset
    assert asset.count('<form') == 1                                            # only the convention parameter
    assert 'our capture design' in (site / 'settings-history.html').read_text()
    plain = tmp_path / 'plain'
    plain.mkdir()
    ui.build(History(tmp_path / 'w'), plain, catalog_groups=[])                 # hic ui --build, exports: none
    assert not (plain / 'settings.html').exists() and 'Settings' not in (plain / 'index.html').read_text()


def test_the_server_takes_a_change_only_with_its_token_from_this_machine(tmp_path, monkeypatch, lab_config):
    monkeypatch.setattr(ui, 'build', lambda *a, **k: None)
    tokens = []
    real = ui.secrets.token_urlsafe
    monkeypatch.setattr(ui.secrets, 'token_urlsafe', lambda n: tokens.append(real(n)) or tokens[-1])
    server = {}
    real_server = ui.HTTPServer

    class Server(real_server):
        def __init__(self, address, handler):
            super().__init__(('127.0.0.1', 0), handler)
            server['it'] = self
    monkeypatch.setattr(ui, 'HTTPServer', Server)
    thread = threading.Thread(target=ui.serve, args=(tmp_path / 'w', 0), daemon=True)
    thread.start()
    while 'it' not in server:
        pass
    port = server['it'].server_port

    def post(fields, headers=None):
        request = urllib.request.Request(f'http://127.0.0.1:{port}/settings', urllib.parse.urlencode(fields).encode(),
                                         headers=headers or {})
        try:
            with urllib.request.build_opener(NoRedirect).open(request) as answer:
                return answer.status, answer.read().decode()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode()

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    good = {'token': tokens[0], 'key': 'ui_port', 'value': '9100', 'reason': 'taken', 'action': 'set',
            'back': 'settings.html#ui_port'}
    assert post({**good, 'token': 'wrong'})[0] == 403
    assert post(good, {'Origin': 'http://evil.example'})[0] == 403
    status, body = post({**good, 'reason': ''})
    assert status == 400 and 'reason' in body
    assert post(good)[0] == 303 and settings.get('ui_port') == 9100
    assert settings.history('ui_port')[0]['reason'] == 'taken'
    server['it'].shutdown()


# ------------------------------------------------------------------------------------------------------------ MCP

def _mcp(messages, env):
    lines = ''.join(json.dumps(m) + '\n' for m in messages)
    answer = ('import json, sys\nfrom hicrun import mcp\nfor line in sys.stdin:\n'
              '    reply = mcp.handle(json.loads(line))\n    if reply:\n        print(json.dumps(reply))\n')
    got = subprocess.run([sys.executable, '-c', answer], input=lines, capture_output=True, text=True, env=env,
                         timeout=120)
    assert got.returncode == 0, got.stderr
    return {r['id']: r for r in map(json.loads, got.stdout.splitlines())}


def test_mcp_handshake_and_every_tool_through_a_subprocess(tmp_path):
    assets = tmp_path / 'assets'
    (assets / 'measures').mkdir(parents=True)
    (assets / 'queries').mkdir()
    (assets / 'keywords.yaml').write_text('loops: Loops\n')
    (assets / 'measures' / 'loop_count.yaml').write_text(yaml.safe_dump({
        'name': 'loop_count', 'title': 'Loops per map', 'keywords': ['loops'], 'question': 'How many loops?',
        'not_for': 'Loop strength.', 'says': 'Counts loops.', 'recipe': 'x.py', 'per': 'sample',
        'parameters': {'flank': {'default': 3, 'type': 'int', 'level': 'convention', 'source': 'Author 2020'}}}))
    registry = tmp_path / 'registry'
    registry.mkdir()
    (tmp_path / 'a.mcool').write_text('x')
    (registry / 'demo.yaml').write_text(yaml.safe_dump({'schema_version': 1, 'assembly': 'hg38', 'samples': {
        'a': {'condition': 'wt', 'files': {'mcool': {'path': str(tmp_path / 'a.mcool'), 'resolutions': {5000: {}}}}}}}))
    work = tmp_path / 'work'
    call = work / 'measures' / 'loop_count-1'
    call.mkdir(parents=True)
    (call / 'RESULT.md').write_text('# Loops per map (loop_count): ok\nthe result page\n')
    (call / 'CARD.md').write_text('# card\n')
    (work / 'RUNLOG.md').write_text(f'# Run log\n\n1. 01:00:00 measure loop_count: ok — {call}/RESULT.md\n')
    (work / 'PROBLEMS.md').write_text('# Problems\nnone\n')
    config_file = tmp_path / 'cfg' / 'config.yaml'
    config_file.parent.mkdir()
    config_file.write_text(f'assets: {assets}\nregistry: {registry}\nwork: {work}\n')
    env = {**os.environ, 'PYTHONPATH': str(SRC), 'HICRUN_CONFIG': str(config_file), 'HOME': str(tmp_path)}
    for name in ('HICRUN_ASSETS', 'HICRUN_WORK', 'HICRUN_REGISTRY'):
        env.pop(name, None)
    calls = [('hic_list', {}, 'Loops per map'), ('hic_list', {'keyword': 'loops'}, 'loop_count'),
             ('hic_describe', {'names': ['loop_count']}, 'How many loops?'),
             ('hic_describe', {'names': ['loop_count'], 'detail': True}, 'Author 2020'),
             ('hic_datasets', {}, 'demo'), ('hic_samples', {'dataset': 'demo'}, 'wt'),
             ('hic_history', {}, 'loop_count'), ('hic_result', {'call': 1}, 'the result page'),
             ('hic_result', {'call': 'last', 'page': 'card'}, '# card'), ('hic_problems', {}, 'none'),
             ('hic_methods', {}, ''), ('hic_settings', {}, 'First source that sets a value wins'),
             ('hic_settings', {'what': 'parameters', 'name': 'loop_count'}, 'flank = 3'),
             ('hic_settings', {'what': 'history'}, 'No change')]
    messages = [{'jsonrpc': '2.0', 'id': 0, 'method': 'initialize',
                 'params': {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 't', 'version': '1'}}},
                {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
                {'jsonrpc': '2.0', 'id': 'list', 'method': 'tools/list'},
                {'jsonrpc': '2.0', 'id': 'ping', 'method': 'ping'},
                {'jsonrpc': '2.0', 'id': 'nope', 'method': 'tools/call', 'params': {'name': 'hic_query', 'arguments': {}}},
                {'jsonrpc': '2.0', 'id': 'bad', 'method': 'resources/list'},
                {'jsonrpc': '2.0', 'id': 'missing', 'method': 'tools/call',
                 'params': {'name': 'hic_samples', 'arguments': {'dataset': 'nosuch'}}}]
    messages += [{'jsonrpc': '2.0', 'id': i, 'method': 'tools/call', 'params': {'name': n, 'arguments': a}}
                 for i, (n, a, _) in enumerate(calls, 1)]
    got = _mcp(messages, env)
    init = got[0]['result']
    assert init['protocolVersion'] == '2025-06-18' and init['capabilities'] == {'tools': {'listChanged': False}}
    names = {t['name'] for t in got['list']['result']['tools']}
    assert names == {c[0] for c in calls} and not names & {'hic_query', 'hic_measure', 'hic_compare', 'hic_ask'}
    assert got['ping']['result'] == {} and got['nope']['error']['code'] == -32602
    assert got['bad']['error']['code'] == -32601 and got['missing']['result']['isError']
    for i, (name, args, expected) in enumerate(calls, 1):
        result = got[i]['result']
        text = result['content'][0]['text']
        assert expected in text, (name, args, text)
        if name != 'hic_methods':
            assert not result['isError'], (name, text)
    # the same text as the command prints
    cli = subprocess.run([sys.executable, '-m', 'hicrun', 'describe', 'loop_count', '--detail'], capture_output=True,
                         text=True, env=env, timeout=60)
    assert got[4]['result']['content'][0]['text'] == cli.stdout
    newer = _mcp([{'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2099-01-01'}}], env)
    assert newer[1]['result']['protocolVersion'] == '2025-11-25'


def test_describe_code_prints_the_code_behind_an_analysis_numbered_and_in_parts():
    from hicrun import mcp
    text, error = mcp.call_tool('hic_describe', {'names': ['boundary_comparison'], 'code': True})
    assert not error and text.startswith('queries/boundary_comparison.py: lines 1-') and '\n    1  ' in text
    assert 'the rest: hic describe boundary_comparison --code --from-line ' in text            # 93 KB: in parts
    nxt = int(text.split('--from-line ')[1].split('\n')[0])
    more, error = mcp.call_tool('hic_describe', {'names': ['boundary_comparison'], 'code': True, 'from_line': nxt})
    assert not error and f'lines {nxt}-' in more
    measure, error = mcp.call_tool('hic_describe', {'names': ['insulation_profile'], 'code': True})
    assert not error and measure.startswith('recipes/')
    assert mcp.call_tool('hic_describe', {'names': ['a', 'b'], 'code': True})[1]              # one name only
    assert mcp.call_tool('hic_describe', {'names': ['no_such_analysis'], 'code': True})[1]


def test_history_answers_from_a_request_thread_of_hic_serve(tmp_path, monkeypatch):
    # hic serve answers each request in a thread: hic history's SIGPIPE handler is for the main thread only (12-10)
    from hicrun import mcp
    monkeypatch.setenv('HICRUN_WORK', str(tmp_path / 'work'))
    config.config.cache_clear()
    got = {}
    worker = threading.Thread(target=lambda: got.update(answer=mcp.call_tool('hic_history', {})))
    worker.start()
    worker.join(60)
    text, error = got['answer']
    assert not error, text
    config.config.cache_clear()
