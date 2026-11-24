"""The name a page gives a step: the quantity (measure) it belongs to, never its internal path (`reference_track.pooled.balance`,
`steps.x.in.tables`). The receipt keeps both: `step_owners` ({step id: [measures the step feeds]}) and `step_items` ({step id:
the quantity a caller reads}) come from the compile (planner/report.py), and a receipt without them (an older one) names the
step by its quantity only when it has one."""
import re

STEP_PATH = re.compile(r"steps\.[\w.\-\[\]]*[\w\]]")


def plain(receipt, step_id):
    """The measure(s) a step belongs to, else the quantity it computes, else 'a step of this plan'."""
    step_id = str(step_id)
    owners = (receipt.get('step_owners') or {})
    if step_id in owners and owners[step_id]:
        return ' / '.join(owners[step_id])
    item = (receipt.get('step_items') or {}).get(step_id)
    if item and item != step_id:
        return str(item)
    return 'a step of this plan'


def where_plain(receipt, where):
    """An error's `where` said at the measure: `steps.<id>[.in.<slot>]` becomes the measure that owns the step."""
    where = str(where or '')
    if not where.startswith('steps.'):
        return where
    ids = [s for s in (list((receipt.get('step_owners') or {})) + list((receipt.get('step_items') or {})))]
    path = where.removeprefix('steps.')
    best = max((i for i in ids if path == i or path.startswith(i + '.')), key=len, default=None)
    return plain(receipt, best) if best else 'a step of this plan'


def scrub(receipt, text):
    """Text with every `steps.<path>` said as the measure that owns it."""
    return STEP_PATH.sub(lambda m: where_plain(receipt, m.group(0)), str(text))
