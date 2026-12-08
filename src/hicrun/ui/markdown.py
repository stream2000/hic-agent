"""Render the Markdown used in HiCAgent's pages. Literal HTML is always escaped."""
import re
from html import escape
from urllib.parse import urlsplit

from hicrun.ui import mathtext

TOKEN = re.compile(
    r'`(?P<code>[^`]+)`'
    r'|(?P<brackets>(?<!\\)\\\((?P<paren_math>.+?)\\\))'
    r'|(?<![\\$])\$(?![\s$])(?P<dollar_math>[^$\n]+?)(?<![\s\\])\$(?![\d$])'
    r'|(?P<image>!?)\[(?P<label>[^\]\n]+)\]\('
    r'|\*\*(?P<bold>.+?)\*\*|(?<!\w)\*(?P<emphasis>[^*]+)\*|(?<!\w)_(?P<underscore>[^_]+)_(?!\w)'
)
LIST = re.compile(r'^\s*([-+*]|\d+[.)])\s+(.+)')
DIVIDER = re.compile(r'\s*:?-{3,}:?\s*$')


def _destination(text, start):
    if text[start:start + 1] == '<':
        end = text.find('>', start + 1)
        if end >= 0 and text[end + 1:end + 2] == ')':
            return text[start + 1:end], end + 2
        return None
    depth = 0
    pos = start
    while pos < len(text) and text[pos] != '\n':
        char = text[pos]
        if char == '\\' and pos + 1 < len(text) and text[pos + 1] in '()':
            pos += 2
            continue
        if char == '(':
            depth += 1
        if char == ')':
            if not depth:
                target = re.sub(r'\\([()])', r'\1', text[start:pos].strip())
                return target, pos + 1
            depth -= 1
        pos += 1
    return None


def inline(text, resolve):
    out = []
    start = 0
    while token := TOKEN.search(text, start):
        fields = token.groupdict()
        out.append(escape(text[start:token.start()]))
        start = token.end()
        if fields['code'] is not None:
            out.append(f'<code>{escape(fields["code"])}</code>')
        elif equation := fields['paren_math'] or fields['dollar_math']:
            out.append(mathtext.render(equation))
        elif fields['label'] is not None:
            location = _destination(text, start)
            if not location:
                out.append(escape(token[0]))
                continue
            target, start = location
            label, image = fields['label'], fields['image']
            try:
                uri = urlsplit(target)
                url = target if uri.scheme in ('http', 'https', 'mailto') and not image else None
                if not uri.scheme and not uri.netloc and not target.startswith(('//', '\\')):
                    url = resolve(target, bool(image))
            except ValueError:
                url = None
            if not url:
                out.append(inline(label, resolve))
            elif image:
                out.append(f'<img src="{escape(url)}" alt="{escape(label)}">')
            else:
                out.append(f'<a href="{escape(url)}">{inline(label, resolve)}</a>')
        elif fields['bold'] is not None:
            out.append(f'<strong>{inline(fields["bold"], resolve)}</strong>')
        else:
            out.append(f'<em>{inline(fields["emphasis"] or fields["underscore"], resolve)}</em>')
    out.append(escape(text[start:]))
    return ''.join(out)


def cells(line):
    return [cell.strip().replace(r'\|', '|') for cell in re.split(r'(?<!\\)\|', line.strip().strip('|'))]


def table(header, rows, render=escape):
    headings = ''.join(f'<th scope="col">{render(str(cell))}</th>' for cell in header)
    body = ''.join('<tr>' + ''.join(f'<td>{render(str(cell))}</td>' for cell in row) + '</tr>' for row in rows)
    return f'<div class="table-scroll"><table><thead><tr>{headings}</tr></thead><tbody>{body}</tbody></table></div>'


def render(text, resolve=None):
    resolve = resolve or (lambda target, image: target if target.startswith('#') and not image else None)
    lines = text.splitlines()
    blocks = []
    paragraph = []

    def inline_text(text):
        return inline(text, resolve)

    def flush():
        if paragraph:
            blocks.append(f'<p>{inline_text(" ".join(paragraph))}</p>')
            paragraph.clear()

    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        heading = re.match(r'^(#{1,6})\s+(.+)', line)
        item = LIST.match(line)
        if not line.strip():
            flush()
        elif line.startswith(('```', '~~~')):
            flush()
            code = []
            while i < len(lines) and not lines[i].startswith(line[:3]):
                code.append(lines[i])
                i += 1
            i += 1
            blocks.append('<pre><code>' + escape('\n'.join(code)) + '</code></pre>')
        elif heading:
            flush()
            level = len(heading[1])
            blocks.append(f'<h{level}>{inline_text(heading[2])}</h{level}>')
        elif item:
            flush()
            tag = 'ol' if item[1][0].isdigit() else 'ul'
            items = [item[2]]
            while i < len(lines) and (item := LIST.match(lines[i])) and item[1][0].isdigit() == (tag == 'ol'):
                items.append(item[2])
                i += 1
            blocks.append(f'<{tag}>' + ''.join(f'<li>{inline_text(value)}</li>' for value in items) + f'</{tag}>')
        elif '|' in line and i < len(lines) and '|' in lines[i] and all(map(DIVIDER.fullmatch, cells(lines[i]))):
            flush()
            i += 1
            rows = []
            while i < len(lines) and '|' in lines[i]:
                rows.append(cells(lines[i]))
                i += 1
            blocks.append(table(cells(line), rows, inline_text))
        elif re.fullmatch(r'\s*(?:-{3,}|\*{3,}|_{3,})\s*', line):
            flush()
            blocks.append('<hr>')
        else:
            paragraph.append(line)
    flush()
    return '\n'.join(blocks)
