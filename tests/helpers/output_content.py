"""Check the data bytes produced by a named or workspace measure."""


def written_text(path):
    """What a file holds as text to search: its bytes, and for parquet its metadata and string columns decoded."""
    yield path.read_bytes()
    if path.suffix == '.parquet':
        import pyarrow.parquet as pq
        table = pq.read_table(path)
        yield b'\n'.join(k + b'=' + v for k, v in (table.schema.metadata or {}).items())
        for column in table.itercolumns():
            if str(column.type) in ('string', 'large_string') or str(column.type).startswith('dictionary'):
                yield '\n'.join(map(str, column.to_pylist())).encode()


def assert_clean_outputs(workspace, steps, *input_paths):
    paths = [str(p.resolve()).encode() for p in input_paths]
    found = []
    for step in steps:
        ids = [i.encode() for group in step.get('inputs', {}).values() for i in group]
        for oid in step.get('outputs', []):
            for path in sorted((workspace / 'objects' / oid / 'data').rglob('*')):
                if path.is_file():
                    for text in written_text(path):
                        found += [(step.get('operator') or step.get('script'), path.name, what) for what in [*ids, *paths] if what in text]
    assert sorted(set(found)) == []
