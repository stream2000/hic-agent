"""Advisory scan of quoted names, not a Python data-flow analysis."""
import ast
import io
from pathlib import Path
import tokenize


def literal_warnings(dataset, params, steps):
    scripts = list(dict.fromkeys(step['script'] for step in steps if 'script' in step))
    if not scripts:
        return []
    names = set(dataset.samples) | set(dataset.conditions)
    for condition in dataset.conditions.values():
        names.update(condition.get('aliases', []))
    for sample in dataset.samples.values():
        for layer in sample.get('files', {}).get('mcool', {}).get('resolutions', {}).values():
            names.update(layer.get('chromsizes', {}))

    def parameter_names(values):
        for key, value in values.items():
            if key in ('groups', 'confirmed_groups') and isinstance(value, dict):
                names.update(value)
            if key in ('chroms', 'exclude_chroms') and isinstance(value, list):
                names.update(x for x in value if isinstance(x, str))
    parameter_names(params)
    for step in steps:
        parameter_names(step.get('params', {}))

    warnings = []
    for script in scripts:
        path = Path(script)
        try:
            tokens = tokenize.generate_tokens(io.StringIO(path.read_text()).readline)
            for token in tokens:
                if token.type != tokenize.STRING:
                    continue
                try:
                    value = ast.literal_eval(token.string)
                except (ValueError, SyntaxError):
                    continue
                if not isinstance(value, str) or value not in names:
                    continue
                line = token.start[0]
                warnings.append(dict(script=str(path), line=line, literal=value, hint=(
                    f'{path}:{line} string literal {value!r} equals a sample, condition or chromosome name of this run\'s inputs; '
                    'it will not follow a change of data; read it from the inputs or a parameter instead.')))
        except (OSError, UnicodeError, tokenize.TokenError, IndentationError):
            # An unavailable/unreadable script is not a reason to block saving.
            continue
    return warnings


def warning_summaries(warnings, assets_dir):
    """One advisory per file; the receipt retains the complete occurrence list."""
    grouped = {}
    for row in warnings:
        grouped.setdefault(row['script'], []).append(row)
    result = []
    for script, rows in grouped.items():
        path = Path(script)
        relative = path.relative_to(assets_dir).as_posix() if path.is_relative_to(assets_dir) else path.name
        examples = {}
        for row in rows:
            if row['literal'] not in examples and len(examples) < 8:
                examples[row['literal']] = row['line']
        shown = '; '.join(f'{value!r}: line {line}' for value, line in examples.items())
        remaining = len(rows) - len(examples)
        if remaining:
            shown += f'; {remaining} more in the full list'
        result.append(dict(script=relative, count=len(rows), shown=len(examples), hint=(
            f'{relative} has {len(rows)} string literals equal to names of this run\'s inputs ({shown}); '
            'they will not follow a change of data; read them from the inputs or a parameter instead.')))
    return result
