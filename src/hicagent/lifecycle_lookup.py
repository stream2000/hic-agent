"""Which dataset workspace holds a plan, request or run. The ids are unique across datasets, so a tool that is given one resolves
the workspace itself: the caller does not have to repeat `dataset=` for an id its own earlier call returned (EC-ly1 Q06: a plan
composed on one dataset, run(plan_id) without dataset= looked in the default one and said "No such lifecycle record. Nothing ran").
The lookup reads each workspace's database read-only; it opens no workspace."""
import sqlite3
from pathlib import Path

DATABASE = '.metadata/workspace.sqlite3'       # workspace/store.py
KINDS = {'plan_id': ('records', 'plans'), 'request_id': ('records', 'requests'), 'run_id': ('runs', None)}


def _holds(root, field, key):
    database = Path(root) / DATABASE
    if not database.is_file():
        return False
    table, kind = KINDS[field]
    try:
        with sqlite3.connect(f'file:{database}?mode=ro', uri=True, timeout=5) as db:
            if table == 'runs':
                return db.execute('SELECT 1 FROM runs WHERE id = ?', (key,)).fetchone() is not None
            return db.execute('SELECT 1 FROM records WHERE kind = ? AND key = ?', (kind, key)).fetchone() is not None
    except sqlite3.Error:
        return False


def workspace_roots(home, opened):
    """{dataset: workspace root}: the workspaces under the configured folder and the ones this server has open."""
    roots = {path.name: path for path in sorted(Path(home).glob('*')) if path.is_dir()} if home and Path(home).is_dir() else {}
    roots.update({name: Path(root) for name, root in opened.items()})
    return roots


def resolve_dataset(dataset, roots, **ids):
    """The dataset to use for a call that carries ids; a run_id nobody holds keeps the tool's own page (plan_id=, request_id=, run_id=; the ones that are None are ignored).
    The dataset the call names (or defaults to) when it holds them; else the one workspace that does. LookupError, naming every
    dataset checked and saying to give dataset=, when none or several do. A call with no id keeps its dataset."""
    ids = {field: key for field, key in ids.items() if key}
    if not ids:
        return dataset
    (field, key), *_ = ids.items()
    holders = [name for name, root in roots.items() if _holds(root, field, key)]
    if dataset in holders:
        return dataset
    if len(holders) == 1:
        return holders[0]
    if not holders and field == 'run_id':
        return dataset          # an unknown run keeps the tool's own refusal (detail says which run folders it read)
    checked = ', '.join(dict.fromkeys([dataset, *roots])) or dataset
    if holders:
        raise LookupError(f'{field} {key} is held by more than one dataset ({", ".join(holders)}); give dataset=. Checked: {checked}.')
    raise LookupError(f'No workspace holds {field} {key}. Checked the datasets {checked}; give dataset= if it is one of another registry. '
                      'Nothing ran.')
