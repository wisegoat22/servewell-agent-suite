"""Markdown parsing shared by the indexer and the grounding check.

A heading path joins the headings above a line with " > ", without the document title (the H1).
A line that is only bold text, such as **Step 4: Verify Windows Print Spooler Service** or a FAQ
question, counts as the lowest heading level, because the runbooks use it that way.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_BOLD_LINE = re.compile(r"^\s*\*\*(.+?)\*\*\s*:?\s*$")
_MD_MARKS = re.compile(r"(\*\*|__|`|~~|^\s*[-*+]\s+|^\s*\d+\.\s+|^\s*>\s?|\[|\]\([^)]*\))", re.MULTILINE)
_WS = re.compile(r"\s+")
BOLD_LEVEL = 7
PATH_SEPARATOR = " > "


@dataclass(frozen=True)
class Section:
    heading_path: str
    level: int
    body: str  # the text directly under this heading, before the next heading of any level


@dataclass(frozen=True)
class ParsedDoc:
    title: str
    sections: list[Section]


def normalise(text: str) -> str:
    """Remove markdown marks, unify dashes and quotes, collapse whitespace and lower-case."""
    text = _MD_MARKS.sub(" ", text)
    text = text.replace("–", "-").replace("—", "-").replace("→", "->")
    text = text.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")
    text = text.replace("*", " ").replace("|", " ")
    return _WS.sub(" ", text).strip().lower()


def normalise_path(path: str) -> str:
    parts = [normalise(p) for p in re.split(r"\s*>\s*", path) if p.strip()]
    return PATH_SEPARATOR.join(parts)


def parse(text: str) -> ParsedDoc:
    title = ""
    stack: list[tuple[int, str]] = []
    sections: list[Section] = []
    body: list[str] = []
    current_path = ""
    current_level = 0

    def flush() -> None:
        sections.append(Section(current_path, current_level, "\n".join(body).strip()))

    for line in text.splitlines():
        heading = _HEADING.match(line)
        bold = _BOLD_LINE.match(line) if not heading else None
        if heading or bold:
            level = len(heading.group(1)) if heading else BOLD_LEVEL
            name = (heading.group(2) if heading else bold.group(1) if bold else "").strip().strip("*").strip()
            if level == 1 and heading and not title:
                title = name
                flush()
                body = []
                stack = []
                current_path, current_level = "", 0
                continue
            flush()
            body = []
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, name))
            current_path = PATH_SEPARATOR.join(n for _, n in stack)
            current_level = level
            continue
        body.append(line)
    flush()
    return ParsedDoc(title=title, sections=[s for s in sections if s.heading_path or s.body])


def section_text(doc: ParsedDoc, heading_path: str) -> str | None:
    """All text under a heading path, including its sub-sections. None when the path does not exist."""
    wanted = normalise_path(heading_path)
    if not wanted:
        return "\n".join(s.body for s in doc.sections)
    found = False
    parts: list[str] = []
    for section in doc.sections:
        path = normalise_path(section.heading_path)
        if path == wanted or path.startswith(wanted + PATH_SEPARATOR):
            found = True
            parts.append(section.heading_path.rsplit(PATH_SEPARATOR, 1)[-1])
            parts.append(section.body)
    return "\n".join(parts) if found else None


def quote_in_section(doc: ParsedDoc, heading_path: str, quote: str) -> bool:
    text = section_text(doc, heading_path)
    if text is None:
        return False
    wanted = normalise(quote)
    return bool(wanted) and wanted in normalise(text)


def top_heading(heading_path: str) -> str:
    return heading_path.split(PATH_SEPARATOR, 1)[0].strip()
