"""Small, offline MathML renderer for inline equations in analysis notes."""
import re
from html import escape

TOKENS = re.compile(r'\\[A-Za-z]+|\\.|[0-9]+(?:\.[0-9]+)?|[^ \t\r\n]')
OPERATORS = dict(zip(
    'times cdot pm mp le leq ge geq ne neq approx sim infty to rightarrow sum in'.split(),
    '× · ± ∓ ≤ ≤ ≥ ≥ ≠ ≠ ≈ ∼ ∞ → → ∑ ∈'.split(),
))
GREEK = dict(zip(
    'alpha beta gamma delta epsilon theta lambda mu pi rho sigma tau phi chi psi omega'.split(),
    'α β γ δ ε θ λ μ π ρ σ τ φ χ ψ ω'.split(),
))
GREEK.update({name.capitalize(): letter.upper() for name, letter in GREEK.items()})


def render(source):
    tokens = iter(TOKENS.findall(source))
    token = next(tokens, '')

    def take():
        nonlocal token
        value = token
        token = next(tokens, '')
        return value

    def atom():
        value = take()
        if not value or value in ('}', '_', '^'):
            raise ValueError
        if value == '{':
            content = expression()
            if take() != '}':
                raise ValueError
            return f'<mrow>{content}</mrow>'
        if value == r'\frac':
            numerator, denominator = atom(), atom()
            return f'<mfrac>{numerator}{denominator}</mfrac>'
        if value == r'\sqrt':
            return f'<msqrt>{atom()}</msqrt>'
        name = value.removeprefix('\\')
        if name in GREEK and value != name:
            return f'<mi>{GREEK[name]}</mi>'
        if name in OPERATORS and value != name:
            return f'<mo>{OPERATORS[name]}</mo>'
        tag = 'mn' if value[0].isdigit() else 'mi' if value.isalpha() else 'mo'
        if value.startswith('\\'):
            tag, value = 'mtext', name
        return f'<{tag}>{escape(value)}</{tag}>'

    def expression():
        parts = []
        while token and token != '}':
            base = atom()
            scripts = {}
            while token in ('_', '^') and token not in scripts:
                marker = take()
                scripts[marker] = atom()
            if scripts:
                tag = 'msubsup' if len(scripts) == 2 else 'msub' if '_' in scripts else 'msup'
                base = f'<{tag}>{base}{scripts.get("_", "")}{scripts.get("^", "")}</{tag}>'
            parts.append(base)
        return ''.join(parts)

    try:
        result = expression()
        if token or not result:
            raise ValueError
    except (ValueError, RecursionError):
        return f'<span class="math-text">{escape(source)}</span>'
    return f'<math><mrow>{result}</mrow></math>'
