"""How much of a card page a run reply carries, and how a long reply is cut.

Replies of a finished run can be over 100,000 characters, mostly the card page: a client saves a reply that long as a file
and the agent reads it back in pieces. The whole page is a file of the delivery (result/<run>/cards.md) and each full card is
detail(section="cards", measure=name), so the reply carries a first screen of REPLY_BUDGET characters: the page's head
(PARTIAL line, accepted checks, index, labels in doubt, lab reports), then every card cut to its header and the lines
it can afford, then the Trust lines. Nothing is dropped from the page or the files; only where it is read changes, and
every cut says so and how to read the rest.

The page's own layout is read, not its words: a card starts at a line beginning `== `, the Trust section at a line
`Trust:`. Card text is written by the asset set (assets/tools/cards.py); this module only places it."""
import re

REPLY_BUDGET = 30000
DETAIL_BUDGET = 40000
LEVELS = ((170, 60), (110, 25))   # (line width, longest parenthesis kept) of a cut card line: the fuller form first
HEADER_WIDTH = 190      # a cut card header (title, branch it reads, file the numbers are in)
FLOOR = 260             # the least a cut card gets: header, a marker, a line
POINTER = '→ table: '   # cards.py POINTER: a line that names the delivered table beside the numbers it refines
COVERAGE_PREFIX = 'Not shown here '  # cards.py's "not shown here" line (its delivered tables beyond the card's numbers) follow the readings and use spare reply room


def _shorten(line, width, keep=60):
    """A line cut to `width`: long parentheses (the reasons and basis behind a verdict) become (…) first, so the
    words before and after them survive, then the end is cut."""
    if len(line) <= width:
        return line
    out, depth, start = [], 0, 0
    for i, ch in enumerate(line):
        if ch == '(':
            if depth == 0:
                start = i
            depth += 1
        elif ch == ')' and depth:
            depth -= 1
            if depth == 0 and i - start + 1 > keep:
                out.append((start, i + 1))
    for a, b in reversed(out):
        if len(line) <= width:
            break
        line = line[:a] + '(…)' + line[b:]
    return line if len(line) <= width else line[:width - 1].rstrip() + '…'


# the line that says which measures were not computed because their switch is off (cards.py): part of the tail,
# not a card, so it takes none of the cards' room
NOT_COMPUTED = 'Not computed this run'


def split_page(page):
    """(head lines, [card blocks], tail lines) of a card page; blocks start at '== ', the tail at 'Trust:' (or the not-computed line before it)."""
    lines = page.split('\n')
    starts = [i for i, line in enumerate(lines) if line.startswith('== ')]
    if not starts:
        return lines, [], []
    trust = next((i for i in range(starts[-1], len(lines)) if lines[i] == 'Trust:' or lines[i].startswith(NOT_COMPUTED)),
                 len(lines))
    ends = starts[1:] + [trust]
    return lines[:starts[0]], [lines[a:b] for a, b in zip(starts, ends)], lines[trust:]


def card_name(block):
    """The measure a card block is about (None for a block that says several or is unavailable)."""
    head = block[0]
    if ' unavailable' in head:
        return None
    word = head[3:].split(' ', 1)[0]
    return word if re.fullmatch(r'[a-z0-9_]+', word) else None


def _size(lines):
    return sum(len(x) + 1 for x in lines)


def is_pointer(line):
    """A pointer line of a card: `  → table: <path> (<what it holds>)`, the delivered table that refines the numbers above it
    (cards.py POINTER)."""
    return line.lstrip().startswith(POINTER)


def cut_block(block, room, name, run_id):
    """A card cut to `room` characters: header, then lines in order, then where the rest is. Two forms of the lines
    are tried, the fuller first (LEVELS); the one that shows more of the card's lines wins, so a card whose verdict
    lines are long still shows every condition's verdict when it cannot show their reasons. A pointer line (the delivered
    table that refines a block of numbers) is never cut: the lines before it are, so the room of the pointers is taken first."""
    if _size(block) <= room:
        return block
    pointers = {i for i, line in enumerate(block) if i and is_pointer(line)}
    marker = lambda left: (f'  … {left} more lines of this card; complete: detail(run_id={run_id!r}, section="cards", measure="{name}")'
                           if name else f'  … {left} more lines')
    best = None
    for width, keep in LEVELS:
        head = [_shorten(block[0], HEADER_WIDTH, keep)]
        left_room = room - _size(head) - len(marker(len(block))) - 1 - _size([block[i] for i in pointers])
        kept = []
        for i, line in enumerate(block[1:], 1):
            if i in pointers:
                continue
            short = _shorten(line, width, keep)
            if _size([short]) > left_room:
                break
            kept.append((i, short))
            left_room -= _size([short])
        taken = len(kept)
        lines = [line for _, line in sorted(kept + [(i, block[i]) for i in pointers])]
        if best is None or taken > best[0]:
            best = (taken, head + lines + [marker(len(block) - 1 - taken - len(pointers))])
    return best[1]


def first_screen(page, run_id, cards_file=None, budget=None, priority=()):
    """The card page as a reply carries it: whole when it fits `budget`, else head + cut cards + tail.
    priority: measures the caller asked for by name; a card marked (primary) is one too: they get twice the room."""
    budget = REPLY_BUDGET if budget is None else budget
    if len(page) <= budget:
        return page
    head, blocks, tail = split_page(page)
    if not blocks:
        return page      # no card to cut: the page's own text is all there is
    coverage = [{i: line for i, line in enumerate(block) if line.startswith(COVERAGE_PREFIX)} for block in blocks]
    blocks = [[line for i, line in enumerate(block) if i not in extra] if extra else block
              for block, extra in zip(blocks, coverage)]
    room = max(budget - _size(head) - _size(tail), FLOOR * len(blocks))
    weight = [2 if '(primary)' in block[0].split(' | ')[0] or card_name(block) in priority else 1 for block in blocks]
    # water-filling: a card shorter than its share keeps its size and leaves the rest to the longer ones
    share, left = [None] * len(blocks), room
    open_ = set(range(len(blocks)))
    while open_:
        unit = left / sum(weight[i] for i in open_)
        small = [i for i in open_ if _size(blocks[i]) <= unit * weight[i]]
        if not small:
            for i in open_:
                share[i] = max(int(unit * weight[i]), FLOOR)
            break
        for i in small:
            share[i] = _size(blocks[i])
            left -= share[i]
            open_.discard(i)
    cut = [cut_block(block, share[i], card_name(block), run_id) for i, block in enumerate(blocks)]
    shortened = sum(1 for block, new in zip(blocks, cut) if new is not block)
    spare = max(0, budget - _size(head) - _size(tail) - sum(map(_size, cut)))
    for i, extra in enumerate(coverage):
        block = cut[i]
        kept = len(block) - (block is not blocks[i])
        for at, line in extra.items():
            if at <= kept and _size([line]) <= spare:
                block = [*block[:at], line, *block[at:]]
                spare -= _size([line])
        cut[i] = block
    where = (f'the whole page is the file {cards_file}; ' if cards_file else '') + \
        f'one complete card: detail(run_id={run_id!r}, section="cards", measure="<name>") (a name or a list; without measure, the index of the cards and their sizes)'
    notice = [f'First screen: the card page is {len(page):,} characters; {shortened} of its {len(blocks)} cards are cut below to their header '
              f'and first lines (long parentheses in a cut line read (…)); {where}. Nothing was left out of the page, the file or the cards.', '']
    return '\n'.join([*head, *notice, *(line for block in cut for line in block), *tail])


def cards_index(full, run_id, legend=''):
    """detail(section="cards") without measure when all the cards together do not fit: each card and its size."""
    lines = [f"{run_id} | {len(full)} full cards, {sum(len(v) for v in full.values()):,} characters in all; give measure=name or a list of names "
             f'(about {DETAIL_BUDGET:,} characters come back at once; the rest are named for the next call):']
    lines += [f'- {name}: {len(text):,} characters' for name, text in full.items()]
    return '\n'.join(lines + ([legend] if legend else []))


def pack(full, asked, run_id, legend=''):
    """The full cards asked for, in order, up to DETAIL_BUDGET characters (at least the first); the rest are named."""
    out, size = [], 0
    for i, name in enumerate(asked):
        if out and size + len(full[name]) > DETAIL_BUDGET:
            later = ', '.join(asked[i:])
            out.append(f'[Not returned, the reply would pass {DETAIL_BUDGET:,} characters: {later}. Ask for them in another call: '
                       f'detail(run_id={run_id!r}, section="cards", measure={list(asked[i:])!r})]')
            break
        out.append(full[name])
        size += len(full[name])
    return out


def text_parts(text, size=None):
    """A long text cut at paragraph ends into parts of about `size` characters (detail page=n reads part n)."""
    size = size or DETAIL_BUDGET
    parts, current = [], ''
    for paragraph in text.split('\n\n'):
        if current and len(current) + len(paragraph) + 2 > size:
            parts.append(current)
            current = ''
        current += ('\n\n' if current else '') + paragraph
        while len(current) > size * 1.5:       # a paragraph with no break in it
            parts.append(current[:size])
            current = current[size:]
    return parts + [current] if current else parts
