"""A metric_table declared with a count_matrix and no path asks for a draft sample sheet.

The engine reads the matrix header and its first rows, matches each count column to a dataset condition by the words
in the column's name, derives a donor, writes the draft (sample, condition, donor) into the workspace and tells the
agent what it matched and what it could not. Nothing is guessed silently: every match the page cannot make is named,
and the draft is a file the agent edits and then declares itself."""
import csv
import json
import math
import re
from pathlib import Path

ROWS_READ = 200      # data rows of the matrix read to tell count columns from the others
ROWS_SHOWN = 12      # draft rows printed on the page
NAMES_SHOWN = 6      # non-count column names printed on the page


class DraftError(ValueError):
    """The matrix cannot be read as a count matrix; the text says why."""


def asks_for_draft(declaration):
    """Whether an external-set declaration is a metric_table with a count_matrix and no path."""
    if not isinstance(declaration, dict) or declaration.get('path'):
        return False
    if declaration.get('type', 'metric_table' if declaration.get('adapter') == 'processed_table' else None) != 'metric_table':
        return False
    declared = declaration.get('declare')
    return isinstance(declared, dict) and bool(declared.get('count_matrix'))


def matrix_path(value):
    path = value.get('path') if isinstance(value, dict) else value
    if not isinstance(path, str) or not path.strip():
        raise DraftError('count_matrix needs a path: {"path": "/absolute/path/to/matrix"}')
    return Path(path).expanduser().resolve()


def read_matrix(path):
    """(header, rows): the header names (blank kept) and up to ROWS_READ data rows, each as long as the header."""
    try:
        with open(path, newline='') as handle:
            reader = csv.reader(handle, delimiter='\t')
            header = next(reader, None)
            if header is None:
                raise DraftError(f'{path} is empty')
            rows = []
            for row in reader:
                if not row:
                    continue
                if len(row) == len(header) + 1:   # R-style header without the name of the row-name column
                    header = [''] + header
                rows.append((row + [''] * len(header))[:len(header)])
                if len(rows) >= ROWS_READ:
                    break
    except (OSError, UnicodeDecodeError) as exc:
        raise DraftError(f'cannot read {path}: {exc}') from exc
    if not rows:
        raise DraftError(f'{path} has a header and no rows')
    return [h.strip() for h in header], rows


def is_count(values):
    for value in values:
        try:
            number = float(value)
        except ValueError:
            return False
        if not math.isfinite(number) or number < 0:
            return False
    return True


def gene_ids(dataset, declarations):
    """The ids of the dataset's registered gene sets and of the gene sets declared with a path in this call."""
    from . import importing
    records = [r for r in dataset.external_sets.values() if isinstance(r, dict)]
    records += [r for r in declarations.values() if isinstance(r, dict)]
    ids = set()
    for record in records:
        if record.get('type', importing.default_type(record.get('adapter'))) != 'gene_set':
            continue
        path = record.get('path') or (record.get('file') or {}).get('path')
        if not path or record.get('adapter') not in importing.ADAPTERS:
            continue
        try:
            frame, columns, problem = importing.adapter_source(path, record.get('options') or {}, record['adapter'])
        except Exception:    # an unreadable set gives no ids; the declaration itself reports its problem
            continue
        if not problem and 'name' in frame:
            ids.update(frame['name'].astype(str))
    return ids


def gene_id_column(header, rows, counts, ids):
    """(index, guessed): the non-count column best matching the registered gene ids, else the one named gene_id.
    guessed is True when neither rule found one and the first non-count column is taken."""
    others = [i for i in range(len(header)) if i not in counts]
    scores = {i: sum(row[i] in ids for row in rows) for i in others} if ids else {}
    best = max(scores, key=lambda i: (scores[i], -i), default=None)
    if best is not None and scores[best] > 0:
        return best, False
    named = [i for i in others if header[i] == 'gene_id']
    if named:
        return named[0], False
    return (others[0] if others else None), True


def words_of(name):
    return [w for w in re.split(r'[^0-9A-Za-z]+', name) if w]


def condition_words(name, conditions):
    """(matched conditions, the words that matched them): a word matches a condition when it equals, or is a prefix of,
    the condition's name or one of its registered aliases (case-insensitive)."""
    found, used = [], []
    for word in words_of(name):
        low = word.lower()
        for condition, info in conditions.items():
            names = [condition, *((info or {}).get('aliases') or [])]
            if any(str(n).lower().startswith(low) for n in names):
                used.append(word)
                if condition not in found:
                    found.append(condition)
    return found, used


def donor_of(name, used):
    return '_'.join(w for w in words_of(name) if w not in used)


def draft_rows(header, counts, conditions):
    """[(sample, condition, donor)] per count column, with the columns left without a condition and the columns that
    fit two or more conditions. The donor is filled only when every donor appears under at least two conditions."""
    rows, unmatched, ambiguous, donors = [], [], [], {}
    for i in counts:
        sample = header[i] or str(i + 1)
        found, used = condition_words(header[i], conditions)
        if len(found) == 1:
            donor = donor_of(header[i], used)
            donors[sample] = (found[0], donor)
            rows.append([sample, found[0], donor])
        else:
            (ambiguous if found else unmatched).append(sample)
            rows.append([sample, '', ''])
    seen = {}
    for condition, donor in donors.values():
        seen.setdefault(donor, set()).add(condition)
    if not all(donor and len(found) >= 2 for donor, found in seen.items()):
        for row in rows:
            row[2] = ''
    return rows, unmatched, ambiguous


def column_label(header, i):
    """A column as the page names it to the agent: its header name, or its one-based position when the name is blank."""
    return header[i] if header[i] else i + 1


def draft_page(name, declaration, dataset, root, reference, declarations):
    """(text, path) of the draft for one declaration; raises DraftError when the matrix cannot be read as counts."""
    declared = declaration['declare']
    matrix = matrix_path(declared['count_matrix'])
    header, data = read_matrix(matrix)
    counts = [i for i in range(len(header)) if is_count([row[i] for row in data])]
    if not counts:
        raise DraftError(f'no column of {matrix.name} holds only finite non-negative numbers, so it has no count columns')
    ids = gene_ids(dataset, declarations)
    gene, guessed = gene_id_column(header, data, counts, ids)
    conditions = dict(dataset.conditions)
    rows, unmatched, ambiguous = draft_rows(header, counts, conditions)
    others = [i for i in range(len(header)) if i not in counts]

    folder = Path(root) / 'drafts'
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'{name}-samples.tsv'
    path.write_text('sample\tcondition\tdonor\n' + ''.join('\t'.join(r) + '\n' for r in rows), encoding='utf-8')

    other_names = [header[i] or f'column {i + 1}' for i in others]
    shown = ', '.join(other_names[:NAMES_SHOWN]) + (', …' if len(other_names) > NAMES_SHOWN else '') or 'none'
    lines = [f'Sample sheet drafted from the count matrix (nothing ran): {path}']
    if gene is None:
        gene_text = 'no column left for gene ids'
    else:
        examples = ', '.join(row[gene] for row in data[:2])
        gene_text = f'gene ids in column {column_label(header, gene)} (e.g. {examples})'
    matched = sum(1 for r in rows if r[1])
    lines.append(f"{len(counts)} numeric columns of {matrix.name} read as counts, {matched} of them matched to this "
                 f"dataset's conditions ({', '.join(conditions)}) by the words in their names; {gene_text}; "
                 f"{len(others)} other columns are not counts ({shown}).")
    lines.append('sample | condition | donor')
    lines += [' | '.join(r) for r in rows[:ROWS_SHOWN]]
    if len(rows) > ROWS_SHOWN:
        lines.append(f'… {len(rows) - ROWS_SHOWN} more rows in the file')
    if unmatched or ambiguous:
        clauses = ([f"No condition found for: {', '.join(unmatched)}."] if unmatched else []) \
            + ([f"Two conditions fit: {', '.join(ambiguous)}."] if ambiguous else [])
        lines.append(' '.join(clauses) + ' Their condition is blank; fill it or delete the row.')
    if guessed:
        lines.append('Gene ids: no column matches the ids of a registered gene set and none is named gene_id; column '
                     f'{column_label(header, gene)} (the first that is not a count) is taken: check it.')
    compared = [c for c in conditions if c != reference] or list(conditions)
    against = (f'the reference {reference}' if reference else
               'the reference condition: this dataset declares no reference condition; give reference_condition=<one of: '
               f"{', '.join(conditions)}> and declare the sheet once for each other condition")
    lines.append('Check the conditions and the donor column (a donor is filled only when every donor appears under two '
                 'conditions or more; it is the pairing DESeq2 can use as expression_deseq2_block_column="donor"). Edit '
                 'the file with write_file if needed, then declare it, once per compared condition (the sheet\'s '
                 f'condition is the one compared against {against}):')
    for condition in compared:
        set_name = name if len(compared) == 1 else f'{name}_{condition}'
        entry = {'path': str(path), 'type': 'metric_table', 'adapter': 'processed_table', 'options': {'header': True},
                 'declare': {**declared, 'condition': condition}}
        lines.append('external_sets=' + json.dumps({set_name: entry}, ensure_ascii=False))
    if gene is not None and header[gene] != 'gene_id':
        lines.append(f'and give expression_deseq2_gene_id_column={json.dumps(column_label(header, gene))}.')
    return '\n'.join(lines), path


def draft_sheets(declarations, dataset, root, reference):
    """(remaining declarations, errors): the declarations that asked for a draft are taken out and each answered by an
    error carrying the page text in `draft`; a matrix that cannot be read gives an ordinary error."""
    remaining, errors = {}, []
    for name, declaration in declarations.items():
        if not asks_for_draft(declaration):
            remaining[name] = declaration
            continue
        where = f'external_sets.{name}.declare.count_matrix'
        try:
            text, path = draft_page(name, declaration, dataset, root, reference, declarations)
        except DraftError as exc:
            errors.append({'where': where, 'what': str(exc)})
            continue
        errors.append({'where': f'external_sets.{name}.path', 'what': 'sample sheet drafted, not declared yet',
                       'draft': text, 'draft_path': str(path)})
    return remaining, errors
