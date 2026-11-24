"""Sample facts the registry records beyond the engine's own fields reach the agent (Q13 r2, 11-21: the X haplotype
activity was registered per sample, but find and describe of the conditions did not show it). find shows each field
once, a value shared by several samples once with the samples it applies to; describe(condition) shows its samples'
facts. Outcomes only, on the synthetic toy registry."""
import json

import pytest

from tests.helpers.engine import timed, toy_workspace

LONG = 'x' * 2000


def facts(raw):
    """`change` for toy_registry: a fact every sample shares, one only T1 has (with its evidence), a long one, and the
    time axis (an engine field, not one of these facts)."""
    timed(raw)
    for record in raw['samples'].values():
        record['cell_line'] = 'toyline_shared'
    raw['samples']['T1']['edit_made'] = {'deleted_copy': 'copy_b', 'size_kb': 390}
    raw['samples']['T1']['edit_made_evidence'] = 'toy paper p_3'
    raw['samples']['T2']['long_note'] = LONG


@pytest.fixture(scope='module')
def ws(tmp_path_factory):
    return toy_workspace(tmp_path_factory.mktemp('sample-facts'), facts)


def test_find_shows_each_registered_sample_fact_once_with_the_samples_it_applies_to(ws):
    page = ws.find('anything')['page']
    assert page.count('toyline_shared') == 1                      # shared by all four samples: said once
    line = next(l for l in page.splitlines() if 'edit_made' in l)
    assert 'copy_b' in line and '390' in line and 'T1' in line and 'toy paper p_3' in line   # value, sample, evidence together
    assert LONG not in page and str(ws.dataset.path) in page       # a long value is cut and names the registry file
    assert not any(l.startswith('- treatment_duration_hours') for l in page.splitlines())    # the time axis is the engine's


def test_describe_of_a_condition_shows_the_facts_of_its_samples_only(ws):
    treated = json.dumps(ws.describe('Treatment'))
    control = json.dumps(ws.describe('Control'))
    assert 'copy_b' in treated and 'toyline_shared' in treated
    assert 'copy_b' not in control and 'toyline_shared' in control
