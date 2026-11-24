"""Q14 item_46: a delivery whose note says it is written only with a switch has a `when:` on that switch, so the trust line
"declared but not delivered" is not printed for a table the run was never going to write. One lint over the core set."""
import re

import yaml

from tests.helpers.library import REPO

ONLY = re.compile(r'(?:Written\s+only|^Only|Not\s+written)\s+(?:with|when|without)\b[^.;]*', re.I)
NAME = re.compile(r'\b[a-z]+(?:_[a-z0-9]+)+\b')


def deliveries():
    for path in sorted((REPO / 'sets/core/measures').glob('*.yaml')):
        for item in yaml.safe_load(path.read_text()).get('delivers') or []:
            yield path.stem, item


def test_every_delivery_that_says_it_is_written_only_with_a_switch_carries_a_when_on_it():
    bad = []
    for measure, item in deliveries():
        said = ONLY.search(str(item.get('note') or '').strip())
        if not said:
            continue
        tokens = [t.removeprefix('not ').partition(' has ')[0].strip() for t in str(item.get('when') or '').split(',') if t.strip()]
        named = NAME.findall(said.group(0))
        if not tokens or (named and not any(t.startswith(n.rstrip('s')) or n.startswith(t.rstrip('s')) for t in tokens for n in named)):
            bad.append((measure, item['table'], said.group(0)[:60], item.get('when')))
    assert not bad, bad


def test_the_lint_sees_the_deliveries_it_is_about():
    seen = {(m, i['table']) for m, i in deliveries() if ONLY.search(str(i.get('note') or '').strip())}
    assert {('region_contact_counts', 'region_contact_counts/domain_windows.tsv'),
            ('region_contact_counts', 'region_contact_counts/samples_shifted.tsv'),
            ('insulation_profile', 'insulation_profile/site_set.tsv'),
            ('anchor_motif_orientation', 'loop_anchor_motifs/by_rule/summary.tsv')} <= seen


def test_the_domain_windows_table_is_expected_only_when_domain_windows_is_given():
    from hicagent.delivers import held
    item = next(i for m, i in deliveries() if i['table'] == 'region_contact_counts/domain_windows.tsv')
    given = {'measure': 'region_contact_counts', 'when': item['when']}
    assert not held(given, {'domain_windows': []}) and not held(given, {})
    assert held(given, {'domain_windows': ['chr1:0-1000000']})
    both = {'measure': 'anchor_motif_orientation',
            'when': next(i for m, i in deliveries() if i['table'] == 'loop_anchor_motifs/by_rule/summary.tsv')['when']}
    assert not held(both, {'anchor_peak_rules': ['all']}) and held(both, {'anchor_peak_rules': ['all', 'any']})
