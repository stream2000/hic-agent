"""S3-6b: the default depth draw is pruned (prune_default_depth) for a measure whose primary reading is the full-depth one. A step that
lists the draw's outputs among several inputs, the summary step of a measure, must not keep a reference to a draw step that is gone
(planning stopped at "unknown or forward input reference" on a template call; found at the R2 probe on Q05's data)."""
from hicagent.compiler import prune_default_depth


def step(sid, **inputs):
    return {'id': sid, 'in': inputs, 'for_each': None, 'params': {}}


def test_a_summary_step_loses_its_references_to_the_draw_steps_that_are_dropped_and_keeps_the_others():
    steps = [step('full'), step('draw'), step('draw_read', x='draw'),
             step('summary', tables=['full', {'from': 'draw_read.out', 'when': '$depth'}, {'from': 'full', 'when': '$other'}], contrast=['full'])]
    query = {'measure_outputs': {'m': ['o']}, 'outputs': {'o': {'type': 'metric_table', 'from': 'full'}}}
    labels = {s['id']: {} for s in steps}
    labels['draw'] = {'seed_source': '$seeds'}
    labels['draw_read'] = {'seed_source': '$seeds'}
    dropped, _, _ = prune_default_depth(steps, {}, labels, {'$seeds': [('', query, ['m'])]},
                                        {'seeds': {'measures': {'m': {'branch': 'main', 'asked': True}}}})
    assert dropped == {'draw', 'draw_read'}
    summary = next(s for s in steps if s['id'] == 'summary')
    assert summary['in']['tables'] == ['full', {'from': 'full', 'when': '$other'}] and summary['in']['contrast'] == ['full']
