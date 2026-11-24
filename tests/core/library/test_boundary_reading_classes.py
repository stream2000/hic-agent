"""Library-wide checks of the defect classes behind 4B-C1..C3 (the class rule of the 4b lanes). Each walks every shipped measure.

C1  a second school of a choice that exists in the library but cannot be reached from the measure: the readings schema already
    refuses an option that sets no declared parameter or a value its concept does not offer (test_readings_schema); the
    DI-HMM reading of boundary_consensus_retention is a member and is reached by boundary_callers.
C2  a source field that cites a paper for a rule the default does not apply: a measure that cites Crane 2015 and whose `threshold`
    parameter defaults to Li states the departure and offers the Crane rule (`crane_delta`) among its alternatives.
C3  a bin-membership rule with no sensitivity reading: the only measure of the family that counts bins into regions by their
    midpoint (region_contact_counts) carries the region_window axis; any other measure delivering region counts must too.
"""
from pathlib import Path

import yaml

from tests.helpers.library import SET


def measures():
    for path in sorted((Path(SET) / 'measures').glob('*.yaml')):
        data = yaml.safe_load(path.read_text())
        if isinstance(data, dict) and data.get('kind') == 'measure':
            yield data


def test_a_threshold_that_defaults_to_li_states_the_departure_from_crane_and_offers_the_crane_rule():
    """The Li threshold of cooltools is what runs; Crane 2015 (the paper behind the insulation boundaries) calls them with a delta rule.
    Every measure of the boundary family with the Li default says so in its source field and offers the rule as an alternative."""
    members, bad = [], []
    for m in measures():
        parameter = (m.get('parameters') or {}).get('threshold')
        if not parameter or parameter.get('default') != 'Li' or 'crane2015' not in str(m.get('source')):
            continue
        members.append(m['measure'])
        offered = {a.get('value'): a for a in parameter.get('alternatives') or []}
        cited = (offered.get('crane_delta') or {}).get('source', {}).get('paper')
        if "Crane's delta rule is the `crane_delta` option" not in str(parameter.get('source')) or cited != 'crane2015':
            bad.append(m['measure'])
    assert not bad, bad
    assert len(members) >= 11, members


def test_a_measure_that_delivers_region_counts_reads_the_region_window_beside_the_regions_as_given():
    without = []
    for m in measures():
        tables = [d.get('table', '') for d in m.get('delivers') or []]
        if any(t.startswith('region_contact_counts/') for t in tables) and 'region_window' not in (m.get('readings') or {}):
            without.append(m['measure'])
    assert not without, without
