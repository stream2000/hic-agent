"""Small reporting and registration rules from the active asset set, executed like query code.

The caller names the rule explicitly. Cache by path and source so switching sets or editing a rule
cannot reuse an earlier implementation. A declared rule must load before the result can be published.
"""
from functools import lru_cache
from types import ModuleType

from hicrun import config
from hicrun.definitions import MeasureError


def rule(name):
    if not isinstance(name, str) or not name.isidentifier():
        raise MeasureError(f'invalid asset rule name {name!r}')
    path = config.rule_root() / f'{name}.py'
    try:
        return _load(path, path.read_bytes())
    except (OSError, ImportError, SyntaxError) as exc:
        raise MeasureError(f'cannot load asset rule {path}: {exc}') from exc


@lru_cache(maxsize=32)
def _load(path, source):
    module = ModuleType(f'hicrun_rule_{path.stem}')
    module.__file__ = str(path)
    exec(compile(source, str(path), 'exec'), vars(module))
    return module
