"""hicrun.figures: which jobs a figure draws together. A query computes one measure several ways (its steps, each a
call with a label): each way is a figure of its own and names itself; a map is drawn once in a figure. A call draws
its figures when it ends, and the session's report takes them."""
from pathlib import Path

import pytest

from hicrun import figures
from test_settings_mcp import lab_config  # noqa: F401  (the config of a lab)


def _job(label, reading=None, params=None):
    return figures.Job(label, '/nowhere', params or {'resolution': 100000}, reading=reading)


def test_a_figure_holds_one_reading_and_one_job_a_map():
    jobs = [_job(s, r) for r in ('own', 'pooled') for s in ('C1', 'T1')] + [_job('C1', 'own')]
    groups = figures._groups(jobs)
    assert [[(j.label, j.reading) for j in g] for g in groups] == [
        [('C1', 'own'), ('T1', 'own')], [('C1', 'own')], [('C1', 'pooled'), ('T1', 'pooled')]]
    # four calls of one group job each (one map a call): four figures, not one drawing the first
    assert len(figures._groups([_job('group') for _ in range(4)])) == 4
    assert len(figures._groups([_job('C1', params={'resolution': 1}), _job('C1')])) == 2


def test_the_reading_is_the_label_of_the_call_that_made_the_job():
    assert figures.call_label('/w/compartment_strength/baseline-without-1-8af44d58cb') == 'baseline-without-1'
    assert figures.call_label('/w/compartment_strength/37d99120d5') is None
    assert figures.call_label('/w/contact_map/group-25ccbc0340ce0d7e') is None      # a job folder is no call folder
    assert figures.call_label(None) is None


@pytest.mark.parametrize('order', [(1, 2), (2, 1)])
def test_tracks_belong_to_the_call_and_declared_layer(tmp_path, monkeypatch, order):
    name = 'profile'
    figure = {'name': name, 'measure': 'main', 'tracks': {'track': {}, 'count': {}},
              'track_scope': 'call', 'track_match': ['scale', 'width']}
    monkeypatch.setattr(figures, 'catalog', lambda assets: {name: figure})
    def jobs(call):
        params = {'scale': 25000 * call, 'width': 500000}
        def job(label, what, **changes):
            return figures.Job(label, tmp_path / f'{call}-{what}', {**params, **changes}, call=call)
        return {'main': [job('ref', 'ref')], 'count': [job('A', 'count')],
                'track': [job('A', 'wrong-layer', scale=10000), job('A', 'wrong-window', width=200000),
                          job('A', 'track'), job('B', 'other-call')]}
    calls = {n: jobs(n) for n in order}
    # A concurrent call with the same settings contributes no extra conditions.
    for n, items in calls.items():
        items['track'][-1].call = 3
    session = {m: [j for n in order for j in calls[n][m]] for m in calls[1]}
    monkeypatch.setattr(figures, 'jobs_of', lambda *args: session)
    for own in (None, calls[2]):
        planned = figures.plan(object(), [], tmp_path, by_measure=own)
        assert len(planned) == (2 if own is None else 1)
        for _, (main,), tracks in planned:
            for m, spec in tracks.items():
                assert [j.out.name for j in spec['jobs']] == [f'{main.call}-{m}']


def test_session_tracks_from_other_calls_match_the_maps_dataset(tmp_path, monkeypatch):
    panel = figures.Job('group', tmp_path / 'map', {'resolution': 25000}, call=3, dataset='one')
    track = figures.Job('A', tmp_path / 'track', {'resolution': 100000}, call=1, dataset='one')
    other = figures.Job('A', tmp_path / 'other', track.params, call=2, dataset='two')
    figure = {'name': 'region', 'measure': 'map', 'tracks': {'track': {}}, 'track_scope': 'session'}
    monkeypatch.setattr(figures, 'catalog', lambda assets: {'region': figure})
    monkeypatch.setattr(figures, 'jobs_of', lambda *args: {'map': [panel], 'track': [other, track]})
    for own in (None, {'map': [panel]}):
        [(_, jobs, tracks)] = figures.plan(object(), [], tmp_path, by_measure=own)
        assert jobs == [panel] and tracks['track']['jobs'] == [track]


def test_shared_tracks_stay_with_their_own_panels_when_calls_have_identical_settings(tmp_path):
    figure = {'tracks': {'track': {}}}
    mains = [figures.Job(label, tmp_path / label, call=i) for i, label in enumerate(('a', 'b'))]
    shared = {'track': [figures.Job('A', tmp_path / 'shared', call=i) for i in (0, 1)]}
    assert figures._figure_groups(figure, mains) == [[mains[0]], [mains[1]]]
    figure['across'] = ['region']
    [group] = figures._figure_groups(figure, mains)
    assert figures._tracks_for(figure, group, shared)['track']['jobs'] == shared['track']


def test_a_failed_job_beside_a_finished_one_of_the_same_map_does_not_cost_the_figure(tmp_path, monkeypatch):
    # loop_pileup of a session where the first call failed on one map and a second call with the same parameters
    # finished it: the figure draws both maps from the jobs that have the table
    def job(label, call, done):
        out = tmp_path / f'{label}-{call}'
        out.mkdir()
        if done:
            (out / 'pileup.tsv').write_text('x\n')
        return figures.Job(label, out, {'resolution': 10000}, call=call)
    jobs = [job('A', 8, True), job('B', 8, False), job('B', 9, True)]
    figure = {'name': 'loop_pileup', 'measure': 'loop_strength', 'reads': ['pileup.tsv']}
    monkeypatch.setattr(figures, 'catalog', lambda assets=None: {'loop_pileup': figure})
    monkeypatch.setattr(figures, 'jobs_of', lambda history, calls, work: {'loop_strength': jobs})
    [(drawn, together, _)] = figures.plan(None, [], None, tmp_path)
    assert [(j.label, j.call) for j in together] == [('A', 8), ('B', 9)]


def _counts_figure(tmp_path, monkeypatch, tracks=''):
    """An asset set of one figure, `counts`, drawn from the faked measure `calls` (its summary.tsv)."""
    from hicrun import config
    assets = tmp_path / 'assets'
    (assets / 'figures').mkdir(parents=True)
    (assets / 'figures' / 'counts.yaml').write_text(
        'name: counts\ntitle: Counts per map\nmeasure: calls\nreads: [summary.tsv]\nlook_for: x\nparameters: {}\n' + tracks)
    (assets / 'figures' / 'counts.py').write_text(
        'def draw(jobs, params, plt, read):\n'
        '    fig, axis = plt.subplots()\n'
        '    axis.set_title(",".join(j.label for j in jobs))\n'
        '    return fig, 0\n')
    monkeypatch.setattr(config, 'assets', lambda: assets)
    return assets


def test_a_call_draws_its_figure_when_it_ends_and_its_page_names_the_file(tmp_path, monkeypatch, lab_config, capsys):
    # a plain `hic measure` in a shell (no hic serve, no hic ask, no session): the figure is drawn into the call's
    # folder and the page printed and written ends with it
    pytest.importorskip('matplotlib')
    from hicrun import api
    from test_given_sets import _two_maps
    monkeypatch.delenv('HICRUN_SESSION_ID', raising=False)
    ds, _ = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 100})
    _counts_figure(tmp_path, monkeypatch)
    out = api.measure('calls', ds, samples=['a', 'b'])
    assert out.text.endswith('## Figures\n- figures/counts.png: Counts per map\n')
    assert (out.folder / 'RESULT.md').read_text() == out.text and out.text.rstrip() in capsys.readouterr().out
    assert (out.folder / 'figures' / 'counts.png').stat().st_size > 1000
    [entry] = figures.read_entries(out.folder / 'figures')
    assert entry['samples'] == ['a', 'b'] and entry['calls'] == [out.entry] and len(entry['jobs']) == 2


def test_a_figure_that_fails_is_named_on_the_page_and_the_call_stands(tmp_path, monkeypatch, lab_config):
    pytest.importorskip('matplotlib')
    from hicrun import api
    from test_given_sets import _two_maps
    ds, _ = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 100})
    assets = _counts_figure(tmp_path, monkeypatch)
    (assets / 'figures' / 'counts.py').write_text('def draw(jobs, params, plt, read):\n    raise ValueError("no x")\n')

    def no_image(spec):
        raise RuntimeError('no test image')

    monkeypatch.setattr(figures.figure_draw, '_draw_in_image', no_image)
    out = api.measure('calls', ds, samples=['a', 'b'])
    assert '- counts not drawn: ValueError: no x' in out.text and out.status


def test_calls_of_one_setup_at_other_regions_are_one_figure_when_the_figure_draws_across_regions():
    jobs = [figures.Job('group', '/a', {'region': 'chr1:1-2', 'resolution': 1}),
            figures.Job('group', '/b', {'region': 'chr2:1-2', 'resolution': 1}),
            figures.Job('group', '/c', {'region': 'chr2:1-2', 'resolution': 1})]
    assert [len(g) for g in figures._groups(jobs, ['region'])] == [2, 1]      # the same region again: another figure
    assert [len(g) for g in figures._groups(jobs)] == [1, 1, 1]              # without across: one region a figure



@pytest.mark.parametrize('result, credited', [(2, [1, 2, 3]), ({'left_out': 2, 'calls': [1, 3]}, [1, 3])])
def test_without_matplotlib_a_figure_is_drawn_in_the_analysis_image(tmp_path, monkeypatch, result, credited):
    # the install's Python holds PyYAML only: the figure runs as a recipe does, figure_draw.py in the image's Python
    # with the figure's code and the job's tables bound read-only and the PNG's folder read-write
    import json
    from hicrun import engine, figure_draw, run
    out = tmp_path / 'job' / 'out'
    out.mkdir(parents=True)
    script = tmp_path / 'assets' / 'figures' / 'f.py'
    script.parent.mkdir(parents=True)
    script.write_text('')
    monkeypatch.setattr(figure_draw, 'available', lambda: False)
    monkeypatch.setattr(run, 'image_of', lambda name: ('/images/a.sif', {'python': '/opt/py'}))
    seen = {}

    def argv(image, command, read=(), write=(), env=None, workdir=None):
        seen.update(image=image, command=command, read=read, write=write)
        return ['true']
    monkeypatch.setattr(engine, 'run_argv', argv)

    def ran(argv, **kw):
        spec = json.loads(seen['command'][2].read_text())
        Path(spec['result']).write_text(json.dumps({'left_out': result}))
        return type('Done', (), {'returncode': 0, 'stdout': '', 'stderr': ''})()
    monkeypatch.setattr('subprocess.run', ran)
    figure = {'name': 'f', 'title': 'F', 'look_for': 'x', '_script': script, 'parameters': {}, 'tracks': {'t': {}}}
    tracks = {'t': {'jobs': [figures.Job('a', out, call=1), figures.Job('b', out, call=2)]}}
    entry = figures.render(figure, [figures.Job('a', out, call=3)], tmp_path / 'png' / 'f.png', tracks=tracks)
    assert entry['calls'] == credited
    assert entry['left_out'] == 2 and seen['image'] == '/images/a.sif'
    assert seen['command'][:2] == ['/opt/py', Path(figure_draw.__file__)]
    assert str(out) in seen['read'] and str(script.parent) in seen['read'] and seen['write'] == [tmp_path / 'png']
    assert not list((tmp_path / 'png').glob('.figure-*'))           # its spec and scratch are gone after


def test_a_job_two_calls_share_is_drawn_once(tmp_path, monkeypatch):
    # a query run twice reuses its jobs: the second call's ledger rows name the same folders, and the report drew the
    # same strip twice (12-11 trial); one map is one panel once
    out = tmp_path / 'j1' / 'out'
    out.mkdir(parents=True)
    (out / 'saddle.tsv').write_text('x\n')
    jobs = [figures.Job('A', out, {'r': 1}, call=61, reading='pooled'), figures.Job('A', out, {'r': 1}, call=75,
                                                                                  reading='pooled')]
    figure = {'name': 'compartment_saddle', 'measure': 'compartment_strength', 'reads': ['saddle.tsv']}
    monkeypatch.setattr(figures, 'catalog', lambda assets=None: {'compartment_saddle': figure})
    monkeypatch.setattr(figures, 'jobs_of', lambda history, calls, work: {'compartment_strength': jobs})
    [(_, together, _)] = figures.plan(None, [], None, tmp_path)
    assert [j.call for j in together] == [61]


def test_a_figure_this_python_cannot_draw_is_drawn_in_the_image_and_an_error_is_one_line(monkeypatch):
    from hicrun import figure_draw, figures
    tried = []
    monkeypatch.setattr(figure_draw, 'available', lambda: True)

    def old_matplotlib(spec):
        raise AttributeError("'Figure' object has no property 'width_ratios'")
    monkeypatch.setattr(figure_draw, 'draw', old_matplotlib)
    monkeypatch.setattr(figures.figure_draw, '_draw_in_image', lambda spec: tried.append(spec) or 0)
    assert figure_draw.render({'name': 'x'}) == 0 and tried                     # drawn in the image instead

    def no_image(spec):
        raise RuntimeError('drawing in the image failed')
    monkeypatch.setattr(figures.figure_draw, '_draw_in_image', no_image)
    with pytest.raises(AttributeError, match='width_ratios'):              # both failed: the first error
        figure_draw.render({'name': 'x'})
    error = ImportError('\nIMPORTANT: PLEASE READ THIS\n\nOriginal error was: libblas.so.3: cannot open shared object\n')
    assert figures._said(error) == 'ImportError: Original error was: libblas.so.3: cannot open shared object'


def test_equal_depth_draws_get_separate_figures_from_the_primary_tables(tmp_path, monkeypatch, lab_config):
    from hicrun import api
    from test_given_sets import _two_maps
    ds, _ = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 200}, primary_depth='equal_depth',
                      readings={'main': {'column': 'n', 'answers': 'count'}})
    _counts_figure(tmp_path, monkeypatch)
    monkeypatch.setattr(figures.figure_draw, 'render', lambda spec: 0)
    result = api.measure('calls', ds, depth_draws=2)
    entries = figures.read_entries(result.folder / 'figures')
    assert len(entries) == len(result.equal_depth) == 2
    for i, (entry, branch) in enumerate(zip(entries, result.equal_depth), 1):
        assert entry['jobs'] == sorted(str(j.folder) for j in branch.jobs.values())
        assert entry['samples'] == ['a', 'b']
        assert f'equal depth, draw {i} of 2' in entry['title']


def test_visual_settings_are_per_call_and_do_not_enter_recipe_parameters(tmp_path, monkeypatch, lab_config):
    import yaml
    from hicrun import api
    from test_given_sets import _two_maps
    ds, seen = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 100})
    visual = {'level': 'convention', 'source': 'display', 'render_only': True}
    api.catalog.get('calls')[1]['parameters'].update(
        shape={**visual, 'type': 'str', 'default': 'square'}, figure={**visual, 'type': 'bool', 'default': True})
    path = _counts_figure(tmp_path, monkeypatch) / 'figures' / 'counts.yaml'
    spec = yaml.safe_load(path.read_text())
    spec.update(per_job=True, job_file='figure', when={'figure': True},
                parameters={'shape': {'default': 'square', 'from_job': 'shape', 'choices': ['square', 'triangle']}})
    path.write_text(yaml.safe_dump(spec))
    rendered = []

    def draw(spec):
        rendered.append(spec['params'])
        path = Path(spec['path'])
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b'png')
        return 0

    monkeypatch.setattr(figures.figure_draw, 'render', draw)
    shown = api.measure('calls', ds, shape='triangle')
    hidden = api.measure('calls', ds, figure=False)
    assert rendered == [{'shape': 'triangle'}] * 2
    assert all(Path(j.files['figure']).is_file() for j in shown.jobs.values())
    assert all('figure' not in j.files for j in hidden.jobs.values())
    jobs = [j for j in seen if j['measure'] == 'calls']
    assert all(j['params'] == {'resolution': 5000} for j in jobs)
    assert jobs[0]['context']['render'] == {'shape': 'triangle', 'figure': True}
    assert jobs[-1]['context']['render']['figure'] is False


def test_redraw_uses_recorded_draw_and_design_even_after_moving_work(tmp_path):
    from types import SimpleNamespace
    out = tmp_path / 'jobs' / 'counts' / 'draw' / 'out'
    out.mkdir(parents=True)
    row = {'kind': 'job', 'id': 'draw', 'measure': 'counts', 'folder': '/old/work/jobs/counts/draw',
           'context': {'render': {'shape': 'triangle'}}}
    history = SimpleNamespace(ledger=[row], by_id={'draw': row})
    call = {'number': 4, 'record': {'jobs': ['full'], 'design': {'reference': 'WT'}},
            'detail': {'sources': [{'job': 'draw', 'folder': 'pooled-123456789a', 'depth': 'equal depth, draw 1 of 2'}]}}
    [job] = figures.jobs_of(history, [call], tmp_path)['counts']
    assert (job.out, job.reading, job.depth) == (out, 'pooled', 'equal depth, draw 1 of 2')
    assert job.params == {'shape': 'triangle'} and job.query == {'reference': 'WT'}
