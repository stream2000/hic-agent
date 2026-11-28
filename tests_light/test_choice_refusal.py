"""A value outside a parameter's choices is refused with the default and each value's when-to-use text."""
import pytest

from hicrun import api


def test_refusal_names_each_value():
    record = {'name': 'm', 'parameters': {'view': {'default': 'arms', 'choices': ['arms', 'chrom'], 'level': 'convention',
                                                   'source': 'per arm', 'alternatives': {'chrom': 'when arms are unknown'}}}}
    with pytest.raises(api.MeasureError) as err:
        api._resolve_params(record, {'view': 'genome'})
    text = str(err.value)
    assert "view='genome' is not one of ['arms', 'chrom']" in text
    assert "'arms' (default): per arm" in text and "'chrom': when arms are unknown" in text


def test_query_refuses_before_any_step(monkeypatch):
    record = {'name': 'q', 'parameters': {'split_half': {'default': 'auto', 'choices': ['auto', 'all', 'none'],
                                                         'level': 'convention', 'source': 'auto = one-unit conditions',
                                                         'alternatives': {'none': 'off'}}}}
    monkeypatch.setattr(api.catalog, 'get', lambda name: ('query', record))
    monkeypatch.setattr(api.catalog, 'query_code', lambda rec: (_ for _ in ()).throw(AssertionError('query ran')))
    with pytest.raises(api.MeasureError, match="split_half='some' is not one of"):
        api.query('q', object(), split_half='some')
