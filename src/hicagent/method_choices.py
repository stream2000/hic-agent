"""The method choices shared by a plan page and the asset set's result cards."""
import json
import re

from .measure_schema import (
    CONVENTION, SLOT, _concepts, block_reach, declared, parameter_names, registry, same_value, template_names, variants,
)


def _value_text(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _source_text(source):
    parts = []
    for item in source if isinstance(source, list) else [source]:
        if not isinstance(item, dict):
            continue
        if item.get('paper'):
            name = item['paper']
        elif item.get('tool'):
            name = f"{item['tool']} {item.get('version', '')}".strip()
        elif item.get('library'):
            name = 'library'
        else:
            continue
        where = item.get('where') or item.get('library') or ''
        short = re.split(r'[,;] (?![^()]*\))', where, maxsplit=1)[0]
        if len(short) > 72:
            short = short[:71].rsplit(' ', 1)[0] + '…'
            if short.count('(') > short.count(')'):
                short = short.split(' (', 1)[0]
        parts.append(f'{name}, {short}' if short else name)
    return ' / '.join(parts)


def _variants_setting(root, measure, names, parameters):
    available = registry(root)
    return [variant for variant, doc in variants(root).items()
            if any(set(parameters) & (block.get('overrides') or {}).keys() and
                   measure in block_reach(root, block, available, names)
                   for block in doc.get('extends') or [])]


def _choice_default(entry, row, source, choices):
    if 'default' in entry:
        return _value_text(entry['default']), source, choices
    rule = entry.get('default_from') or ''
    # A literal fallback remains the default when this run inherited an explicit value from another parameter.
    if rule.startswith('param_or:'):
        rule = rule.split(':', 2)[2]
    if rule.startswith('literal:'):
        return rule.split(':', 1)[1], source, choices
    if 'rule_value' in row or (row.get('rule') and row.get('from') in ('assembly', 'data', 'measure', 'query')):
        default = row.get('rule_value', row['value'])
        source = next((citation for alt, citation in choices if same_value(default, alt['value'])), source)
        return _value_text(default), source, [(a, c) for a, c in choices if not same_value(default, a['value'])]
    rule = (entry.get('default_from') or '').split(':', 1)[0]
    return (f'from {rule}' if rule else 'unset'), source, choices


def site_pair_pooling_note(root, measure, params, *, concepts=None):
    """Explain the all-pair pileup when orientation was requested separately."""
    if measure.get('measure') != 'site_pair_contacts':
        return ''
    concepts = _concepts(root) if concepts is None else concepts
    orientation, selector = (
        next((key for key in reversed(parameter_names(root, measure, name, concepts)) if key in params), name)
        for name in ('motif_orientation', 'site_pair_motif_classes')
    )
    if not params.get(orientation, {}).get('value') or params.get(selector, {}).get('value'):
        return ''
    classes = concepts.get('site_pair_motif_class', {}).get('item_choices')
    if not classes:
        return ''
    return (f'Contacts are pooled over all orientation classes. Set {selector}={_value_text(classes[:1])} '
            f'(or a list) to measure a class. Available classes are {", ".join(classes)}.')


def method_choice_lines(root, measure, params, *, names=None, effect=None, observed_effect=None, describe=False):
    """Yield one line per choice. Cards can supply effects derived from their delivered rows."""
    concepts = _concepts(root)
    if note := site_pair_pooling_note(root, measure, params, concepts=concepts):
        yield note
    for parameter, entry in (declared(measure) or {}).items():
        level = entry['level']
        if not (source := _source_text(entry.get('source'))):
            continue
        choices = [(alt, citation) for alt in entry.get('alternatives') or []
                   if isinstance(alt, dict) and 'value' in alt and (citation := _source_text(alt.get('source')))]
        keys = parameter_names(root, measure, parameter, concepts)
        fallback = keys[len(template_names(parameter, concepts)) - 1]
        call_key = next((key for key in reversed(keys) if key in params), fallback)
        row = params.get(call_key) or {}
        if '.' in parameter and not row:
            row = next((p for p in params.values() if p.get('operator_parameter') == parameter), {})
        changed = level == CONVENTION and 'standard' in row
        default, source, choices = _choice_default(entry, row, source, choices)
        if changed:
            default = _value_text(row['default'])
            source = _source_text(row.get('default_source')) or source
            line = f'{parameter}: default {default} ({source}); this run {_value_text(row["value"])}'
            line += (f' ({_source_text(row["source"])})' if row['standard']
                     else ', non-standard (not a listed alternative)')
            line += (f", caller's reason: {json.dumps(row['reason'], ensure_ascii=False)}."
                     if 'reason' in row else ', no reason given.')
        elif choices or (describe and level == CONVENTION):
            line = f'{parameter}: {default} ({source}).'
        else:
            continue
        listed = [(alt, citation) for alt, citation in choices if not changed or not same_value(row['value'], alt['value'])]
        if listed:
            other = ', '.join(f"{_value_text(alt['value'])} ({citation})" for alt, citation in listed)
            if changed:
                line += f' Standard alternatives: {other}.'
            else:
                line = line.removesuffix('.') + f'; also standard: {other}.'
        if level in (SLOT, CONVENTION):
            if changed:
                # the run already uses its value: offer the default back and the alternatives not used
                others = [default] + [_value_text(alt['value']) for alt, _ in listed]
                line += f" give {' or '.join(f'{call_key}={v}' for v in others)} (or leave {call_key} out for the default)."
            else:
                switches = ' or '.join(f"{call_key}={_value_text(alt['value'])}" for alt, _ in choices) or f'{call_key}=<value>'
                line += f' give {switches}.'
            if level == CONVENTION:
                name = measure['measure']
                registered = _variants_setting(root, name, names or [name], keys)
                if registered:
                    line += f" Registered variants: {', '.join(registered)}."
        else:
            line += ' fixed in this measure.'
        for alt, _ in choices:
            value = _value_text(alt['value'])
            if 'value' in row and same_value(row['value'], alt['value']):
                if not changed:
                    line += f' used: {value}; default {default}.'
            elif effect is not None or observed_effect is not None:
                difference = observed_effect(parameter, alt['value']) if observed_effect else None
                if difference is None and effect is not None and 'already_computed' in alt:
                    difference = effect(alt['already_computed']) or '(no comparable rows in the delivery)'
                line += f" with {value}: {difference or '(not computed in this run)'}."
        yield line
