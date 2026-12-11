"""balancing (a measure's parameter): settled once for the whole call before its maps are converted: a .hic is read
with its stored SCALE, else KR (the first every compared .hic stores); cis_ice when the call mixes .hic and cooler maps
or a .hic stores neither; genome_ice for a reading of balanced trans contacts; a weight the caller names is read as
named. The conversion fits genome-wide ICE only under genome_ice, map_weights is asked the matching scope, and a
retired parameter name is refused with what replaced it."""
from types import SimpleNamespace

import pytest

from hicrun import catalog, maps
from hicrun.result import MeasureError

RECORD = {'name': 'e', 'parameters': {'weight': {'default': 'weight'},
                                      'balancing': {'default': 'stored', 'choices': ['stored', 'cis_ice', 'genome_ice']},
                                      'axis': {'default': 'E1'}},
          'balanced_trans': ['axis == trans and weight != NONE']}


def sample(name, kind='hic', norms=('SCALE', 'KR', 'VC')):
    rec = {'path': f'{name}.{kind}'}
    if norms is not None:
        rec['normalizations'] = list(norms)
    return SimpleNamespace(name=name, map_kind=lambda: kind, record={'files': {kind: rec}},
                           map_record=lambda: (kind, rec))


def resolve(samples, given=None, draw=None, **params):
    p = {'weight': 'weight', 'balancing': 'stored', 'axis': 'E1', **params}
    maps.resolve_balancing('e', RECORD, p, dict(given or {}), samples, draw)
    return p


def test_hic_reads_its_stored_vector():
    p = resolve([sample('a'), sample('b')])
    assert (p['weight'], p['balancing']) == ('juicer_scale_mult', 'stored')
    assert 'SCALE' in p['_resolved'][0]
    p = resolve([sample('a'), sample('b', norms=('KR', 'VC'))])
    assert p['weight'] == 'juicer_kr_mult'


def test_one_balancing_when_the_stored_vectors_cannot_serve():
    for samples, word in (([sample('a'), sample('b', kind='mcool')], '.hic and cooler'),
                          ([sample('a'), sample('b', norms=('VC',))], 'SCALE or KR'),
                          ([sample('a'), sample('b', norms=None)], 'does not list')):
        p = resolve(samples)
        assert (p['weight'], p['balancing']) == ('weight', 'cis_ice'), samples
        assert word in p['_resolved'][-1]


def test_coolers_keep_their_weight_and_trans_reads_genome_wide():
    p = resolve([sample('a', kind='mcool'), sample('b', kind='mcool')])
    assert (p['weight'], p['balancing'], p.get('_resolved')) == ('weight', 'stored', None)
    p = resolve([sample('a'), sample('b')], axis='trans')
    assert (p['weight'], p['balancing']) == ('weight', 'genome_ice')
    assert maps._converts_with_ice('e', RECORD, p)
    assert not maps._converts_with_ice('e', RECORD, resolve([sample('a')], balancing='cis_ice'))


def test_named_weight_and_drawn_maps():
    p = resolve([sample('a')], given={'weight': 'juicer_kr_mult'}, weight='juicer_kr_mult')
    assert (p['weight'], p['balancing']) == ('juicer_kr_mult', 'stored')
    with pytest.raises(MeasureError, match='balancing=stored'):
        resolve([sample('a')], given={'weight': 'juicer_kr_mult', 'balancing': 'genome_ice'}, weight='juicer_kr_mult',
                balancing='genome_ice')
    # an equal-depth branch reads the drawn maps' per-chromosome weight
    p = resolve([sample('a')], given={'weight': 'juicer_kr_mult'}, draw={'seed': 0}, weight='juicer_kr_mult')
    assert p['weight'] == 'weight'


def test_map_weights_scope_follows_balancing(monkeypatch):
    from hicrun import run
    from hicrun.run import JobResult
    monkeypatch.setattr(catalog, 'get', lambda name: ('step', {'recipe': 'map_weights.py', 'cost': {'cores': 1}}))
    sent = []

    def run_many(jobs, **k):
        sent.append([(j['label'], j['params']['scope']) for j in jobs])
        return [JobResult(j['label'], None, {}, {}, {'weight_scope': 'cis-only' if j['label'] == 'b' else 'genome-wide'},
                          [], 0, False) for j in jobs]
    monkeypatch.setattr(run, 'run_many', run_many)
    samples = [sample('a', kind='mcool'), sample('b', kind='mcool')]
    uris = {s.name: f'{s.name}.cool' for s in samples}
    p = {'weight': 'weight', 'balancing': 'stored', 'axis': 'E1', 'resolution': 1000}
    _, info = maps._map_weights(None, 'e', RECORD, p, {}, samples, uris, {})
    assert sent == [[('a', 'stored'), ('b', 'stored')], [('a', 'cis-only')]]
    assert info['forced'] and (info['forced_param'], p['balancing']) == ('balancing', 'cis_ice')
    sent.clear()
    p = {'weight': 'weight', 'balancing': 'genome_ice', 'axis': 'E1', 'resolution': 1000}
    _, info = maps._map_weights(None, 'e', RECORD, p, {'balancing': 'genome_ice'}, samples, uris, {})
    assert sent == [[('a', 'genome-wide'), ('b', 'genome-wide')]] and not info['forced']
    assert info['problems'] and p['balancing'] == 'genome_ice'


def test_retired_name_is_refused_with_its_replacement():
    spec = {'balancing': {'default': 'stored'}}
    with pytest.raises(MeasureError, match='balance_scope is retired: balancing replaced it'):
        catalog.check_params('e', spec, {'balance_scope': 'cis-only'},
                             {'balance_scope': 'balancing replaced it: cis-only is balancing=cis_ice'})
