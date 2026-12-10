"""hicrun.figures: which jobs a figure draws together. A query computes one measure several ways (its steps, each a
call with a label): each way is a figure of its own and names itself; a map is drawn once in a figure."""
from hicrun import figures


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
