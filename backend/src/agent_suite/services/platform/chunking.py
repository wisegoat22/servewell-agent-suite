"""How a knowledge file is cut into search pieces. A piece only has to lead to the right document,
which is then read whole, so pieces do not overlap.

1. Split at headings; every piece keeps its heading path and starts with the document's title and that path.
2. A piece under the minimum size is merged into the next one.
3. A piece longer than the embedding model can read is split between its blocks. The model ignores what comes after
   its limit, so the end of a long piece would have no place in the search by meaning.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from agent_suite.services.platform import markdown
from agent_suite.services.platform.embeddings import Embedder

# The row of dashes under a table's header. The embedding model counts every dash as a token.
_DIVIDER = re.compile(r"^\s*\|(?:\s*:?-+:?\s*\|)+\s*$", re.MULTILINE)
_LIST_ITEM = re.compile(r"^(?:[-*+]|\d+[.)])\s")


@dataclass
class Piece:
    heading_path: str
    content: str

    @property
    def words(self) -> int:
        return len(self.content.split())


@dataclass(frozen=True)
class _Block:
    """A part of a piece that stays together: a paragraph, a list item with everything under it, or a table row."""

    text: str
    blank_before: bool
    table_head: str = ""  # the header of the row's table, repeated when a new piece starts inside the table
    heading: bool = False  # a heading line of a merged piece, which belongs to the block after it


def chunk_document(content: str, min_words: int, embedder: Embedder | None = None) -> list[Piece]:
    """Split at headings, keep the heading path with each piece, merge pieces under min_words into the next, and
    split a piece the embedding model cannot read whole. Without a model there is no such limit.

    Each piece starts with its document title and heading path, so that keyword and vector search both
    know which runbook a piece belongs to (a step such as "restart the POS application" appears in many)."""
    parsed = markdown.parse(content)
    title = parsed.title
    pieces = [
        Piece(s.heading_path, f"{title} > {s.heading_path}\n{s.body}".strip() if title else s.body.strip())
        for s in parsed.sections
        if (s.heading_path or s.body).strip()
    ]
    merged: list[Piece] = []
    carry: Piece | None = None
    for piece in pieces:
        if carry is not None:
            piece = Piece(piece.heading_path, carry.content + "\n\n" + piece.content)
            carry = None
        if piece.words < min_words:
            carry = piece
            continue
        merged.append(piece)
    if carry is not None:
        if merged:
            last = merged[-1]
            merged[-1] = Piece(last.heading_path, last.content + "\n\n" + carry.content)
        else:
            merged.append(carry)
    if embedder is None:
        return merged
    return [part for piece in merged for part in split_to_fit(piece, title, min_words, embedder)]


def fits(text: str, embedder: Embedder) -> bool:
    return embedder.count_tokens(text) <= embedder.max_tokens


def split_to_fit(piece: Piece, title: str, min_words: int, embedder: Embedder) -> list[Piece]:
    """A piece the model can read whole stays exactly as it is. A longer one first loses the extra dashes of its
    table dividers, and is then split between its blocks. Every part starts with the title and the heading path, and
    a part that starts inside a table repeats the table's header."""
    if fits(piece.content, embedder):
        return [piece]
    content = _DIVIDER.sub(lambda m: re.sub(r"-+", "---", m.group(0)), piece.content)
    if fits(content, embedder):
        return [Piece(piece.heading_path, content)]
    label = f"{title} > {piece.heading_path}" if title else piece.heading_path

    def text_of(group: list[_Block], first: bool) -> str:
        return _render(group) if first else f"{label}\n{_render(group)}"

    def room_for(group: list[_Block], first: bool = False) -> bool:
        return fits(text_of(group, first), embedder)

    groups: list[list[_Block]] = [[]]
    for block in _blocks(content, title):
        for part in [block] if room_for([block]) else _smaller(block, label, embedder):
            if groups[-1] and not room_for([*groups[-1], part], first=len(groups) == 1):
                headings = _headings_at_the_end(groups[-1])
                groups.append(headings if room_for([*headings, part]) else [])
                del groups[-2][len(groups[-2]) - len(groups[-1]) :]
            groups[-1].append(part)
    # No tiny piece at the end: it takes blocks from the piece before it, as long as it still fits.
    while len(groups) > 1 and len(groups[-2]) > 1 and len(text_of(groups[-1], first=False).split()) < min_words:
        if not room_for([groups[-2][-1], *groups[-1]]):
            break
        groups[-1].insert(0, groups[-2].pop())
    return [Piece(piece.heading_path, text_of(group, first=i == 0)) for i, group in enumerate(groups)]


def _blocks(content: str, title: str) -> list[_Block]:
    blocks: list[_Block] = []
    table: list[str] = []  # the lines of the table being read
    blank = blank_before_table = False

    def close_table() -> None:
        if not table:
            return
        size = 2 if len(table) > 1 and _DIVIDER.match(table[1]) else 1
        head, rows = "\n".join(table[:size]), table[size:]
        blocks.extend(
            _Block(row, blank_before=blank_before_table and i == 0, table_head=head) for i, row in enumerate(rows)
        )
        if not rows:
            blocks.append(_Block(head, blank_before_table))
        table.clear()

    for line in content.split("\n"):
        if not line.strip():
            close_table()
            blank = True
            continue
        if line.lstrip().startswith("|"):
            if not table:
                blank_before_table = blank
            table.append(line)
            blank = False
            continue
        close_table()
        last = blocks[-1] if blocks else None
        own = blank or bool(_LIST_ITEM.match(line)) or last is None or last.heading
        if last is not None and not last.table_head and (line[0].isspace() or not own):
            gap = "\n\n" if blank else "\n"
            blocks[-1] = replace(last, text=f"{last.text}{gap}{line}")
        else:
            blocks.append(_Block(line, blank, heading=bool(title) and line.startswith(f"{title} > ")))
        blank = False
    close_table()
    return blocks


def _render(group: list[_Block]) -> str:
    text = ""
    for i, block in enumerate(group):
        if i:
            text += "\n\n" if block.blank_before else "\n"
        if block.table_head and (i == 0 or group[i - 1].table_head != block.table_head):
            text += f"{block.table_head}\n"
        text += block.text
    return text


def _headings_at_the_end(group: list[_Block]) -> list[_Block]:
    count = 0
    while count < len(group) - 1 and group[-1 - count].heading:
        count += 1
    return group[len(group) - count :]


def _smaller(block: _Block, label: str, embedder: Embedder) -> list[_Block]:
    """A block that is too long by itself, cut between its lines, or between words when one line is too long."""
    head = f"{label}\n{block.table_head}\n" if block.table_head else f"{label}\n"
    parts: list[str] = []
    for line in block.text.split("\n"):
        if parts and fits(f"{head}{parts[-1]}\n{line}", embedder):
            parts[-1] += f"\n{line}"
            continue
        parts.append("")
        for word in line.split(" "):
            longer = f"{parts[-1]} {word}" if parts[-1] else word
            if parts[-1] and not fits(head + longer, embedder):
                parts.append(word)
            else:
                parts[-1] = longer
    return [replace(block, text=text, blank_before=block.blank_before and i == 0) for i, text in enumerate(parts)]
