"""Separate file methods from shared sources, without changing scientific tables."""
import json
from pathlib import Path
from .schema import sha256_json
from .workspace.store import write_json


def index_sources(path, write=write_json):
    data = json.loads(path.read_text())
    files = data.get('files') if isinstance(data, dict) else None
    if not isinstance(files, dict) or not any(isinstance(v, dict) and 'sources' in v for v in files.values()):
        return None
    sources, methods = {}, {}
    directory = path.parent / (path.stem + '-records')

    def source(value):
        if isinstance(value, dict) and not any(k in value for k in ('object_id', 'file', 'path')):
            return {k: source(v) for k, v in value.items()}
        if isinstance(value, list):
            return [source(v) for v in value]
        sid = value.get('object_id') if isinstance(value, dict) else None
        sid = sid or 'src-' + sha256_json(value).split(':')[1][:16]
        filename = directory / 'sources' / (sid + '.json')
        if sid not in sources:
            write(filename, value)
            sources[sid] = str(filename.relative_to(path.parent))
        return sid

    for record in files.values():
        if not isinstance(record, dict):
            continue
        if 'sources' in record:
            record['source_ids'] = source(record.pop('sources'))
        if 'method' in record:
            method = record.pop('method')
            mid = 'method-' + sha256_json(method).split(':')[1][:16]
            methods[mid] = method
            record['method_id'] = mid
    methods_path = directory / 'methods.json'
    write(methods_path, methods)
    data.update(sources=sources, methods=str(methods_path.relative_to(path.parent)))
    write(path, data)
    return {'sources': sources, 'methods': methods, 'methods_path': str(methods_path),
            'index': str(path)}
