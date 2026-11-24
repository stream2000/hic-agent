"""Stage 2.5-k (4b lane F2, QU-25-k): the methods of one operator are tool options for one product, so they read the same
input slots and write the same output slots with the same types. A difference is listed in DIFFERENCES with its reason; the
test fails on one that is not listed and on a listed one that is gone, so the list only shrinks.

Class: an operator whose methods are really two analyses (the defect found three times in 2.5: measure_loops, contact_decay,
chromosome_pair_contacts, each split since). The check walks every operator of the shipped library with `methods:`."""
from tests.helpers.library import shipped

# (operator, side) -> why the methods differ. side: 'inputs' or 'outputs' (the slot names, or a slot's type).
DIFFERENCES = {
    ('arrowhead_domains', 'inputs'): "`pooled` reads every .hic (`hics`) where `each` reads one: it is `each` on every .hic plus a union; target "
                                     'is `each` per sample plus a generic domain-set union step (2.5 design §2.10, low priority)',
    ('compartment_call', 'outputs'): '`cooltools` also writes `eigvals`: an extra table of the same analysis (2.5 design §2.10)',
    ('contact_ratio_track', 'inputs'): '`ab` takes a baseline; `oci` does not: two registered measures sharing an operator shape '
                                       '(borderline; split when zero exceptions are wanted)',
    ('contact_ratio_track', 'outputs'): '`ab` also writes `summary` (same borderline as its inputs)',
    ('count_table_to_gene_table', 'inputs'): '`pseudobulk_logcpm` reads the reference counts the log scale needs; `precomputed_values` is an '
                                              'import that belongs at the data entrance (2.5 design §2.10)',
    ('insulation', 'outputs'): '`cooltools` also writes `variance` (an extra table of the same analysis) and each method names its own '
                               'track type of the same product',
    ('loop_pileup', 'inputs'): '`juicer_apa` reads a .hic and the loops only; `cooltools` reads matrices, expecteds and the motif labels',
    ('loop_pileup', 'outputs'): '`juicer_apa` writes the summary and the cells only; `cooltools` also the per-feature values and support',
}


def slot_type(entry):
    kind = entry.get('type')
    return kind if isinstance(kind, str) else '|'.join(sorted(map(str, kind)))


def differing():
    """{(operator, side): {method: {slot: type}}} for every operator with methods whose methods do not agree on a side."""
    found = {}
    for name, operator in sorted(shipped().operators.items()):
        if not operator.methods:
            continue
        for side in ('inputs', 'outputs'):
            by_method = {m: {slot: slot_type(entry) for slot, entry in (one.spec.get(side) or {}).items()}
                         for m, one in operator.methods.items()}
            if len({tuple(sorted(slots.items())) for slots in by_method.values()}) > 1:
                found[(name, side)] = by_method
    return found


def test_the_methods_of_one_operator_read_and_write_the_same_slots_and_types_unless_listed():
    found = differing()
    new = {key: slots for key, slots in found.items() if key not in DIFFERENCES}
    gone = [key for key in DIFFERENCES if key not in found]
    message = []
    if new:
        message.append('methods of one operator that differ and are not listed (split the operator into the analyses, or list the '
                       'difference with its reason):\n'
                       + '\n'.join(f'  {op} {side}: {slots}' for (op, side), slots in sorted(new.items())))
    if gone:
        message.append('listed differences that are gone: delete them from DIFFERENCES:\n' + '\n'.join(f'  {k}' for k in sorted(gone)))
    assert not message, '\n'.join(message)


def test_every_listed_difference_names_an_operator_with_methods_and_gives_a_reason():
    operators = shipped().operators
    for (name, side), why in DIFFERENCES.items():
        assert name in operators and operators[name].methods and side in ('inputs', 'outputs') and len(why) > 20, (name, side)
