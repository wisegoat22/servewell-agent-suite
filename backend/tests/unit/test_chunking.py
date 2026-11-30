"""A search piece is never longer than the embedding model reads: a longer one is split between its blocks, nothing is
lost, and a piece that fits is left exactly as it is."""

from __future__ import annotations

import re
from pathlib import Path

from sqlalchemy import select

from agent_suite.config import get_settings
from agent_suite.db.models import KbChunkRow, KbDocumentRow
from agent_suite.db.session import get_sessionmaker
from agent_suite.services.platform import knowledge
from agent_suite.services.platform.chunking import Piece, chunk_document, fits, split_to_fit
from agent_suite.services.platform.embeddings import HashingEmbedder
from tests.conftest import TEST_KB_EXTRA


class SmallEmbedder(HashingEmbedder):
    def __init__(self, max_tokens: int) -> None:
        super().__init__()
        self.max_tokens = max_tokens


def numbered(count: int) -> str:
    return "\n\n".join(
        f"{n}. **Step {n}**:\n   - Do part one of step {n}.\n   - Do part two of step {n}.\n\n   Now wait for step {n}."
        for n in range(1, count + 1)
    )


def table(rows: int) -> str:
    lines = ["| Code | Meaning |", "| ---------- | -------------------- |"]
    return "\n".join([*lines, *(f"| E{n:02d} | Error number {n} of the machine |" for n in range(1, rows + 1))])


def lines_of(text: str) -> list[str]:
    return [line.strip() for line in text.split("\n") if line.strip()]


def test_a_piece_that_fits_is_left_exactly_as_it_is() -> None:
    piece = Piece("Codes", "Sheet > Codes\n" + table(2))
    assert split_to_fit(piece, "Sheet", 5, SmallEmbedder(100)) == [piece]  # its long divider row too


def test_a_long_list_is_split_between_its_steps() -> None:
    piece = Piece("Fixing", "Book > Fixing\n" + numbered(6))
    for limit in range(24, 90):  # wherever the cut falls
        embedder = SmallEmbedder(limit)
        parts = split_to_fit(piece, "Book", 5, embedder)
        assert len(parts) > 1 and all(fits(p.content, embedder) for p in parts)
        assert all(p.heading_path == "Fixing" and p.content.startswith("Book > Fixing\n") for p in parts)
        for n in range(1, 7):  # a step and everything under it stay in one piece
            [home] = [p for p in parts if f"**Step {n}**" in p.content]
            for line in (f"part one of step {n}", f"part two of step {n}", f"wait for step {n}"):
                assert line in home.content, (limit, n)
        kept = [line for p in parts for line in lines_of(p.content) if line != "Book > Fixing"]
        assert kept == [line for line in lines_of(piece.content) if line != "Book > Fixing"]  # nothing lost, in order


def test_a_long_table_repeats_its_header_and_never_cuts_a_row() -> None:
    piece = Piece("Codes", "Sheet > Codes\n" + table(12))
    embedder = SmallEmbedder(40)
    parts = split_to_fit(piece, "Sheet", 5, embedder)
    assert len(parts) > 1 and all(fits(p.content, embedder) for p in parts)
    for part in parts:
        assert part.content.startswith("Sheet > Codes\n| Code | Meaning |\n| --- | --- |\n| E")
    rows = [line for p in parts for line in lines_of(p.content) if line.startswith("| E")]
    assert rows == [line for line in table(12).split("\n") if line.startswith("| E")]


def test_shorter_table_dividers_can_be_enough() -> None:
    piece = Piece("Codes", "Sheet > Codes\n" + table(2))

    class DashesCount(SmallEmbedder):
        def count_tokens(self, text: str) -> int:  # like the real model, every dash is a token
            return super().count_tokens(text) + text.count("-")

    [part] = split_to_fit(piece, "Sheet", 5, DashesCount(40))
    assert part.content == piece.content.replace("| ---------- | -------------------- |", "| --- | --- |")


def test_the_last_piece_is_not_tiny() -> None:
    body = "\n\n".join(f"Paragraph {n} says nine more words about this one machine." for n in range(1, 5))
    embedder = SmallEmbedder(38)
    parts = split_to_fit(Piece("Notes", f"Book > Notes\n{body}"), "Book", 14, embedder)
    assert all(fits(p.content, embedder) for p in parts)
    assert len(parts[-1].content.split()) >= 14


def test_a_heading_line_goes_with_the_text_after_it() -> None:
    opening = "Book > First\nAn opening line with exactly nine words in it here."
    merged = f"{opening}\n\nBook > First > Second\n1. The first step has six words.\n2. The second step has six words."
    for limit in range(17, 34):  # among them the limits where the cut falls right after the heading line
        embedder = SmallEmbedder(limit)
        parts = split_to_fit(Piece("First > Second", merged), "Book", 1, embedder)
        assert all(fits(p.content, embedder) for p in parts)
        assert not any(lines_of(p.content)[-1].startswith("Book > ") for p in parts), limit


def test_one_block_that_is_too_long_is_cut_too() -> None:
    body = " ".join(f"word{n}" for n in range(100))
    embedder = SmallEmbedder(30)
    parts = split_to_fit(Piece("Notes", f"Book > Notes\n{body}"), "Book", 3, embedder)
    assert all(fits(p.content, embedder) for p in parts)
    assert [w for p in parts for w in re.findall(r"word\d+", p.content)] == body.split()


def test_without_a_model_there_is_no_limit() -> None:
    long = "# Book\n\n## Fixing\n\n" + numbered(400)
    assert len(chunk_document(long, 60)) == 1
    assert len(chunk_document(long, 60, HashingEmbedder())) > 1


def test_every_file_in_the_data_fits_and_loses_no_line() -> None:
    embedder = HashingEmbedder()
    files = sorted((get_settings().pack_dir / "kb").rglob("*.md"))
    assert files
    for path in files:
        text = path.read_text(encoding="utf-8")
        whole, parts = chunk_document(text, 60), chunk_document(text, 60, embedder)
        assert all(fits(p.content, embedder) for p in parts), path.name
        kept = {re.sub(r"-{3,}", "---", line) for p in parts for line in lines_of(p.content)}
        assert {re.sub(r"-{3,}", "---", line) for p in whole for line in lines_of(p.content)} <= kept, path.name


async def vectors(doc_id: str) -> list[bool]:
    async with get_sessionmaker()() as session:
        rows = await session.scalars(select(KbChunkRow.embedding).where(KbChunkRow.doc_id == doc_id))
        return [row is not None for row in rows]


async def test_a_file_indexed_without_the_model_gets_its_vectors_later(kb_dirs: list[Path], indexed: None) -> None:
    (TEST_KB_EXTRA / "no-model-yet.md").write_text(
        "# No Model Yet\n\n## Steps\n\nTurn it off and on.\n", encoding="utf-8"
    )

    async def run(embedder: HashingEmbedder | None) -> int:
        async with get_sessionmaker()() as session:
            report = await knowledge.reindex(session, kb_dirs, embedder, min_words=60)
            await session.commit()
            return report.indexed

    assert await run(None) == 1 and await vectors("extra/no-model-yet.md") == [False]
    assert await run(HashingEmbedder()) == 1 and await vectors("extra/no-model-yet.md") == [True]
    assert await run(None) == 0 and await vectors("extra/no-model-yet.md") == [True]  # and it keeps them


async def test_indexing_a_changed_file_again_renews_its_date(kb_dirs: list[Path], indexed: None) -> None:
    path = TEST_KB_EXTRA / "changed-later.md"
    dates = []
    for text in ("Turn it off.", "Turn it off and on."):
        path.write_text(f"# Changed Later\n\n## Steps\n\n{text}\n", encoding="utf-8")
        async with get_sessionmaker()() as session:
            assert (await knowledge.reindex(session, kb_dirs, HashingEmbedder(), min_words=60)).indexed == 1
            await session.commit()
        async with get_sessionmaker()() as session:
            row = await session.get(KbDocumentRow, "extra/changed-later.md")
            assert row is not None
            dates.append(row.indexed_at)
    assert dates[0] < dates[1]
