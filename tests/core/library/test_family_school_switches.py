"""A family parameter that picks one school with `equals: [$<param>, <value>]` on a plain string parameter cannot hold two schools
at once (4B-C4 class check). Every `equals` on a string parameter in a fragment is listed here with why it is not (or is not yet)
a school the family should hold beside the other; a new one fails until it is listed or made a list read by membership."""
import re

import yaml

from tests.helpers.library import shipped

# (fragment, parameter) -> why it stays a plain switch
NOT_A_SCHOOL_PAIR = {
    ('domain-family', 'registered_boundary_source'): 'which registered file is the data (boundaries or domain ends): a provenance choice, not a method; no second computation beside it',
    ('reference-boundary-calls', 'registered_boundary_source'): 'as domain-family',
    ('compartment-calls', 'compartment_method'): 'cooltools vs Juicer eigenvector: two schools, compartment lane (not a boundary or domain parameter)',
    ('compartment-strength', 'compartment_method'): 'as compartment-calls',
    ('compartment-switching', 'compartment_method'): 'as compartment-calls',
    ('compartment-strength', 'orientation_track'): 'which track orients E1 (a data input)',
    ('compartment-signal-bins', 'signal_track'): 'registered vs computed signal track: a data choice',
    ('oci-feature-association', 'signal_track'): 'as compartment-signal-bins',
    ('open-chromatin-index-family', 'signal_track'): 'as compartment-signal-bins',
    ('reference-loops', 'reference_loop_caller'): 'HiCCUPS vs cooltools dots: two schools, loop lane (not a boundary or domain parameter)',
}
BOUNDARY_DOMAIN = ('boundary', 'domain', 'dihmm', 'tad')


def walk(node, found):
    if isinstance(node, dict):
        if 'equals' in node and isinstance(node['equals'], list) and node['equals'] and str(node['equals'][0]).startswith('$'):
            found.add(str(node['equals'][0])[1:])
        for value in node.values():
            walk(value, found)
    elif isinstance(node, list):
        for value in node:
            walk(value, found)


def test_every_equals_switch_on_a_string_parameter_is_listed_and_no_boundary_or_domain_school_is_left_plain():
    root = shipped().root / 'assets' if (shipped().root / 'assets').exists() else shipped().root
    seen = {}
    for path in sorted((root / 'fragments').glob('*/fragment.yaml')):
        doc = yaml.safe_load(path.read_text())
        found = set()
        walk(doc.get('steps'), found)
        walk(doc.get('outputs'), found)
        for name in found:
            kind = str(((doc.get('parameters') or {}).get(name) or {}).get('type', ''))
            if kind == 'string':
                seen[path.parent.name, name] = kind
    unlisted = sorted(set(seen) - set(NOT_A_SCHOOL_PAIR))
    assert not unlisted, (f'a string parameter picks a school by `equals` in {unlisted}: make it a list of readings read by '
                          '`contains` (domains_from, boundary_callers) or list it in NOT_A_SCHOOL_PAIR with the reason')
    stale = sorted(set(NOT_A_SCHOOL_PAIR) - set(seen))
    assert not stale, f'listed but no longer an equals switch: {stale}'
    # the boundary / domain ones that are schools (not data provenance) are lists now
    plain = [k for k in seen if any(w in k[1] for w in BOUNDARY_DOMAIN) and 'registered' not in k[1]]
    assert not plain, plain
