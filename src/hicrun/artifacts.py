"""Write complete call artifacts, including when concurrent calls share a result folder."""
import csv
import io
import os
import threading


def atomic_text(path, text):
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.{threading.get_ident()}')
    tmp.write_text(text)
    os.replace(tmp, path)


def write_tsv(path, rows):
    """`rows` as one TSV written whole: the columns in the order they first appear, a value a row lacks empty, lines
    ending in a newline; an empty file for no rows."""
    text = ''
    if rows:
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=list(dict.fromkeys(k for r in rows for k in r)), delimiter='\t',
                                lineterminator='\n', restval='')
        writer.writeheader()
        writer.writerows(rows)
        text = buf.getvalue()
    atomic_text(path, text)
