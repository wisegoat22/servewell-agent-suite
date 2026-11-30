"""Retrieval: chunking keeps heading paths, fusion ranks correctly, the code boost works (plan 18, unit 4)."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

from agent_suite.db.session import get_sessionmaker
from agent_suite.services.platform import knowledge, markdown
from agent_suite.services.platform.embeddings import HashingEmbedder
from agent_suite.services.platform.local import LocalPlatform

SAMPLE = """# Printer Offline

## Immediate Steps (First 2 Minutes)

1. **Physical Check**
   - Verify the printer is powered on (check LED indicator)

## L1 Diagnosis Steps

### For USB Printers

**Step 4: Verify Windows Print Spooler Service**

1. Press **Windows Key + R**, type `services.msc`, and press Enter
2. Scroll to locate **Print Spooler** service
"""

SETTINGS = {
    "vector_similarity_threshold": 0.3,
    "rrf_k": 60,
    "code_token_boost": 0.02,
    "device_family_boost": 0.01,
    "top_documents": 5,
    "candidates_per_search": 40,
    "min_chunk_words": 60,
}


def test_heading_paths_skip_the_title_and_include_bold_steps() -> None:
    parsed = markdown.parse(SAMPLE)
    paths = [s.heading_path for s in parsed.sections]
    assert parsed.title == "Printer Offline"
    assert "Immediate Steps (First 2 Minutes)" in paths
    assert "L1 Diagnosis Steps > For USB Printers > Step 4: Verify Windows Print Spooler Service" in paths


def test_quote_must_sit_under_the_named_heading() -> None:
    parsed = markdown.parse(SAMPLE)
    quote = "Verify the printer is powered on (check LED indicator)"
    assert markdown.quote_in_section(parsed, "Immediate Steps (First 2 Minutes)", quote)
    assert not markdown.quote_in_section(parsed, "L1 Diagnosis Steps", quote)
    assert markdown.quote_in_section(
        parsed, "L1 Diagnosis Steps > For USB Printers", "Scroll to locate Print Spooler service"
    )
    assert not markdown.quote_in_section(parsed, "No Such Heading", quote)


def test_chunks_keep_heading_paths_and_merge_small_pieces() -> None:
    pieces = knowledge.chunk_document(SAMPLE, min_words=12)
    assert all(p.words >= 12 for p in pieces[:-1])
    assert any("For USB Printers" in p.heading_path for p in pieces)


def test_code_tokens() -> None:
    assert "Code 43" in knowledge.code_tokens("Device Manager shows Code 43 on the printer")
    assert "0x00000050" in knowledge.code_tokens("stop error 0x00000050 after update")
    assert knowledge.code_tokens("no error lights on printer PRN-0048-P1") == []
    assert "ERR_PRN_04" in knowledge.code_tokens("shows ERR_PRN_04 on screen")


def test_device_family_from_file_name() -> None:
    assert knowledge.device_family_for(Path("runbooks/printer-offline.md"), "runbook") == "receipt_printer"
    assert knowledge.device_family_for(Path("runbooks/pos-printer-integration.md"), "runbook") == "receipt_printer"
    assert knowledge.device_family_for(Path("system-specs/star-printer.md"), "spec") == "receipt_printer"
    assert knowledge.device_family_for(Path("runbooks/pos-startup-failure.md"), "runbook") == "pos_terminal"
    assert knowledge.device_family_for(Path("faq/printers-faq.md"), "faq") == "receipt_printer"
    assert knowledge.device_family_for(Path("sop/escalation-procedure.md"), "sop") == "general"


async def test_search_finds_the_printer_runbook(platform: LocalPlatform, indexed: None) -> None:
    result = await platform.search_knowledge(
        "receipt printer offline not printing print spooler", "receipt_printer", ["runbook"], 3
    )
    assert result.hits
    top = result.hits[0].doc_id
    assert top.startswith("runbooks/printer") or top == "runbooks/pos-printer-integration.md"
    assert result.hits[0].keyword_hit


async def test_fusion_puts_a_chunk_found_by_both_searches_first(indexed: None) -> None:
    async with get_sessionmaker()() as session:
        result = await knowledge.search(
            session,
            query="soft serve machine motor alarm",
            device_family="",
            doc_types=["runbook"],
            top_k=3,
            embedder=HashingEmbedder(),
            settings=SETTINGS,
        )
    assert result.hits[0].doc_id == "runbooks/soft-serve-motor-alarm.md"


async def test_code_boost_lifts_a_document_with_the_exact_code(indexed: None) -> None:
    async with get_sessionmaker()() as session:
        plain = await knowledge.search(
            session,
            query="printer error Code 43",
            device_family="",
            doc_types=[],
            top_k=10,
            embedder=HashingEmbedder(),
            settings={**SETTINGS, "code_token_boost": 0.0},
        )
        boosted = await knowledge.search(
            session,
            query="printer error Code 43",
            device_family="",
            doc_types=[],
            top_k=10,
            embedder=HashingEmbedder(),
            settings={**SETTINGS, "code_token_boost": 1.0},
        )
    top_boosted = boosted.hits[0]
    assert any("code 43" in s.excerpt.lower() for s in top_boosted.sections)
    assert boosted.hits[0].score > plain.hits[0].score


class SlowEmbedder(HashingEmbedder):
    def encode_query(self, text: str) -> list[float]:
        time.sleep(0.3)  # the real model uses the CPU for about 80 ms
        return super().encode_query(text)


async def test_a_search_does_not_hold_up_other_work_while_it_encodes(indexed: None) -> None:
    async with get_sessionmaker()() as session:
        search = asyncio.create_task(
            knowledge.search(
                session,
                query="printer offline",
                device_family="",
                doc_types=[],
                top_k=3,
                embedder=SlowEmbedder(),
                settings=SETTINGS,
            )
        )
        ticks = 0
        while not search.done():
            await asyncio.sleep(0.01)
            ticks += 1
        assert (await search).hits
    assert ticks >= 15
