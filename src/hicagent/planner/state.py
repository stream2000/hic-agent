"""The shared state of the planner stages.

Every field is a local that `_compile_query` used to hold and that crosses a stage boundary; the names are
the old ones. A field is unset until a stage or the driver writes it, so a read of a name nothing has bound
raises AttributeError (the old code raised UnboundLocalError)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(repr=False)
class Plan:
    """The locals of `_compile_query` that cross a stage boundary (see CHANGELOG-S2.md)."""

    accept: Any = field(init=False)
    compose_resolution: Any = field(init=False)
    dataset: Any = field(init=False)
    delivery_errors: Any = field(init=False)
    resolution_slots: Any = field(init=False)
    measure_checks: Any = field(init=False)
    ports: Any = field(init=False)
    contexts: Any = field(init=False)
    fixed_params: Any = field(init=False)
    params: Any = field(init=False)
    profile: Any = field(init=False)
    provide: Any = field(init=False)
    bin_size_mapping: Any = field(init=False)
    checks: Any = field(init=False)
    concepts: Any = field(init=False)
    declarations: Any = field(init=False)
    derived: Any = field(init=False)
    errors: Any = field(init=False)
    fixed: Any = field(init=False)
    generated: Any = field(init=False)
    given_as: Any = field(init=False)
    groups: Any = field(init=False)
    issue: Any = field(init=False)
    library: Any = field(init=False)
    narrowed: Any = field(init=False)
    needs: Any = field(init=False)
    normalize: Any = field(init=False)
    outside_assembly: Any = field(init=False)
    parameter_basis: Any = field(init=False)
    pending: Any = field(init=False)
    query: Any = field(init=False)
    reasons: Any = field(init=False)
    sides: Any = field(init=False)
    sources: Any = field(init=False)
    supplied: Any = field(init=False)
    unsupported_value: Any = field(init=False)
    values: Any = field(init=False)
    base: Any = field(init=False)
    bind_parameter: Any = field(init=False)
    default_parameter: Any = field(init=False)
    depth: Any = field(init=False)
    dotted: Any = field(init=False)
    later_copies: Any = field(init=False)
    unapplied: Any = field(init=False)
    depth_scopes: Any = field(init=False)
    exported: Any = field(init=False)
    labels: Any = field(init=False)
    notes: Any = field(init=False)
    overrides: Any = field(init=False)
    read: Any = field(init=False)
    scopes: Any = field(init=False)
    steps: Any = field(init=False)
    switched_off: Any = field(init=False)
    unbound: Any = field(init=False)
    invalid: Any = field(init=False)
    dotted_changes: Any = field(init=False)
    dropped_depth: Any = field(init=False)
    dropped_depth_outputs: Any = field(init=False)
    omitted_depth: Any = field(init=False)
    typed_ref: Any = field(init=False)
    replacements: Any = field(init=False)
    step_inputs: Any = field(init=False)
    asked_refs: Any = field(init=False)
    by_measures: Any = field(init=False)
    emptied: Any = field(init=False)
    kept: Any = field(init=False)
    kept_delivery_tables: Any = field(init=False)
    left_out_measures: Any = field(init=False)
    no_control: Any = field(init=False)
    not_produced: Any = field(init=False)
    optional_delivery_tables: Any = field(init=False)
    outputs: Any = field(init=False)
    required: Any = field(init=False)
    skipped: Any = field(init=False)
    used: Any = field(init=False)
    BATCH_MEASURES: Any = field(init=False)
    BATCH_PARAM: Any = field(init=False)
    LABEL_CHECK: Any = field(init=False)
    LABEL_MEASURES: Any = field(init=False)
    SEEDS: Any = field(init=False)
    axis_choices: Any = field(init=False)
    batch_off_reason: Any = field(init=False)
    batched: Any = field(init=False)
    bin_snapped: Any = field(init=False)
    cached_outputs: Any = field(init=False)
    contig_rows: Any = field(init=False)
    delivered_measures: Any = field(init=False)
    inputs: Any = field(init=False)
    known_ids: Any = field(init=False)
    labelled: Any = field(init=False)
    left_out: Any = field(init=False)
    main: Any = field(init=False)
    measure_names: Any = field(init=False)
    not_applied: Any = field(init=False)
    passthrough: Any = field(init=False)
    pool_notes: Any = field(init=False)
    rebalance_lines: Any = field(init=False)
    conversion_notes: Any = field(init=False)
    restored: Any = field(init=False)
    reused: Any = field(init=False)
    sample_of: Any = field(init=False)
    skip_fragments: Any = field(init=False)
    store: Any = field(init=False)
    switched_single: Any = field(init=False)
    targets: Any = field(init=False)
    total: Any = field(init=False)
    types: Any = field(init=False)
    unavailable_components: Any = field(init=False)
    unit_notes: Any = field(init=False)
    unmet: Any = field(init=False)
    vector_choices: Any = field(init=False)
    weight_reads: Any = field(init=False)
    earlier: Any = field(init=False)
    added_by_generator: Any = field(init=False)
    selected_signals: Any = field(init=False)
    contig_bases: Any = field(init=False)
    batch_only_conversions: Any = field(init=False)
    assembly: Any = field(init=False)
    stopping: Any = field(init=False)
    input_specs: Any = field(init=False)
    counts: Any = field(init=False)
    unknown_ids: Any = field(init=False)
    excluded_conversions: Any = field(init=False)
    seen_checks: Any = field(init=False)
    skip_groups: Any = field(init=False)
    stores: Any = field(init=False)
    lineage: Any = field(init=False)
    origin: Any = field(init=False)
    config: Any = field(init=False)
    expected_chroms: Any = field(init=False)
    execution: Any = field(init=False)
    ancestry: Any = field(init=False)
    bindings: Any = field(init=False)
    given_sets: Any = field(init=False)
    known_grid_facts: Any = field(init=False)
    produced_formats: Any = field(init=False)
    actual: Any = field(init=False)
    ancestors: Any = field(init=False)
    each: Any = field(init=False)
    excluded: Any = field(init=False)
    exists: Any = field(init=False)
    image: Any = field(init=False)
    incoming: Any = field(init=False)
    jobs: Any = field(init=False)
    known: Any = field(init=False)
    known_sizes: Any = field(init=False)
    lost: Any = field(init=False)
    matrix_axes: Any = field(init=False)
    path: Any = field(init=False)
    raw_params: Any = field(init=False)
    redirect: Any = field(init=False)
    scoped: Any = field(init=False)
    spec: Any = field(init=False)
    where: Any = field(init=False)
    actual: Any = field(init=False)
    ancestors: Any = field(init=False)
    each: Any = field(init=False)
    excluded: Any = field(init=False)
    exists: Any = field(init=False)
    image: Any = field(init=False)
    incoming: Any = field(init=False)
    jobs: Any = field(init=False)
    known: Any = field(init=False)
    known_sizes: Any = field(init=False)
    lost: Any = field(init=False)
    matrix_axes: Any = field(init=False)
    path: Any = field(init=False)
    raw_params: Any = field(init=False)
    redirect: Any = field(init=False)
    scoped: Any = field(init=False)
    spec: Any = field(init=False)
    where: Any = field(init=False)
    record: Any = field(init=False)
    supplied_origin: Any = field(init=False)
    defaulted: Any = field(init=False)
    alternatives: Any = field(init=False)
    readings: Any = field(init=False)
    parts: Any = field(init=False)
    part_targets: Any = field(init=False)
    reading_options: Any = field(init=False)

    def update(self, **bound):
        """Set fields; a name that is not a field is a typo."""
        for name, value in bound.items():
            if name not in _FIELDS:
                raise AttributeError(f"Plan has no field {name!r}")
            setattr(self, name, value)


    def set(self, name, value, source, origin, *, inputs=None, citation=None, changed_from=None, alternatives=None):
        """Bind a parameter: its value, the old `from` word (`sources`) and its record row, in one place.

        `origin` is `caller`, `measure:<m,...>`, `template`, `dataset:<key>`, `rule:<name>` or
        `preset:<name>`. `inputs` (rules only) is what the rule read as plain data {params, objects, facts}; `citation`
        is the source of the value (a measure entry's or a rule declaration's); `changed_from` is
        `self.replaced(...)` when a rule replaced a value the parameter had; `alternatives` is [{value, origin, why}].
        The row holds only what applies. The value written is the value the caller of `set` holds."""
        self.values[name], self.sources[name] = value, source
        row = {"from": source, "origin": origin}
        for key, item in (("inputs", inputs), ("source", citation), ("alternatives", alternatives),
                          ("changed_from", changed_from)):
            if item:
                row[key] = item
        self.record[name] = row

    def replaced(self, name, was, by):
        """The `changed_from` of a value a rule replaces: what it was, where that came from, and the rule."""
        before = self.record.get(name) or {}
        return {"value": was, "origin": before.get("origin", "caller"), "by": by,
                **({"inputs": before["inputs"]} if before.get("inputs") else {})}


_FIELDS = frozenset(Plan.__dataclass_fields__)


@dataclass(repr=False)
class StepState:
    """The locals of one pass of the per-step loop (`steps.run`) that cross a function boundary; `step` is the loop variable."""

    step: Any
    actual: Any = field(init=False)
    ancestors: Any = field(init=False)
    each: Any = field(init=False)
    excluded: Any = field(init=False)
    exists: Any = field(init=False)
    image: Any = field(init=False)
    incoming: Any = field(init=False)
    jobs: Any = field(init=False)
    known: Any = field(init=False)
    known_sizes: Any = field(init=False)
    lost: Any = field(init=False)
    matrix_axes: Any = field(init=False)
    path: Any = field(init=False)
    raw_params: Any = field(init=False)
    redirect: Any = field(init=False)
    scoped: Any = field(init=False)
    spec: Any = field(init=False)
    where: Any = field(init=False)

    def update(self, **bound):
        """Set fields; a name that is not a field is a typo."""
        for name, value in bound.items():
            if name not in _STEP_FIELDS:
                raise AttributeError(f"StepState has no field {name!r}")
            setattr(self, name, value)


_STEP_FIELDS = frozenset(StepState.__dataclass_fields__)
