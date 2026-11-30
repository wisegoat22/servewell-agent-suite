"""Knowledge: indexing and search over the runbooks, FAQs, SOPs and spec sheets.

Local stand-in for the platform's retrieval block. Keyword search (Postgres full text) and vector search
(pgvector) run side by side and are merged with reciprocal rank fusion. Files are read as text only;
an instruction written inside a file is indexed like any other text and changes nothing the agent may do.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from agent_suite.db.models import KbChunkRow, KbDocumentRow
from agent_suite.domain.models import KbDocument, SearchHit, SearchResult, SearchSection
from agent_suite.services.platform import markdown
from agent_suite.services.platform.chunking import chunk_document, fits
from agent_suite.services.platform.embeddings import Embedder

log = logging.getLogger(__name__)

# Part of every content hash, so a change to the chunking re-indexes every file on the next run.
INDEX_VERSION = "chunks-v3-size-limit"
KEYWORDS_ONLY = "keywords only"

_DOC_TYPES = {"runbooks": "runbook", "faq": "faq", "sop": "sop", "system-specs": "spec"}
_FAMILY_RULES: list[tuple[str, str]] = [
    ("pos-printer-integration", "receipt_printer"),
    ("printer", "receipt_printer"),
    ("epson-printer", "receipt_printer"),
    ("star-printer", "receipt_printer"),
    ("pos", "pos_terminal"),
    ("foodtech-pos", "pos_terminal"),
    ("orbitpos", "pos_terminal"),
    ("network", "network"),
    ("netlink-router", "network"),
    ("kiosk", "kiosk"),
    ("soft-serve", "soft_serve"),
    ("creamtech-soft-serve", "soft_serve"),
    ("frostypro-soft-serve", "soft_serve"),
    ("online-orders", "online_orders"),
]
# Code-like tokens: "Code 43", "0x00000050", "E-102", "ERR_PRN_04", "SC-300". Asset ids such as PRN-0048 are not codes.
_CODE_TOKEN = re.compile(
    r"\b(?:code\s*\d{1,4}|0x[0-9a-f]{4,}|[a-z]{1,4}-?\d{2,4}[a-z]?|err[_-][a-z0-9_]+)\b", re.IGNORECASE
)
_ASSET_ID = re.compile(r"^[A-Z]{2,4}-\d{4}$", re.IGNORECASE)


@dataclass
class IndexReport:
    indexed: int = 0
    unchanged: int = 0
    removed: int = 0
    chunks: int = 0
    too_long: int = 0  # pieces the embedding model cannot read whole; the split should leave none
    keyword_only: bool = False
    files: list[str] = field(default_factory=list)


def doc_type_for(relative: Path) -> str:
    return _DOC_TYPES.get(relative.parts[0], "runbook") if len(relative.parts) > 1 else "runbook"


def device_family_for(relative: Path, doc_type: str) -> str:
    if doc_type == "sop":
        return "general"
    stem = relative.stem.lower()
    for prefix, family in _FAMILY_RULES:
        if stem == prefix or stem.startswith(prefix):
            return family
    return "general"


def _iter_files(kb_dirs: list[Path]) -> list[tuple[str, Path, str]]:
    found: list[tuple[str, Path, str]] = []
    for base in kb_dirs:
        if not base.exists():
            continue
        prefix = "" if base.name == "kb" else "extra/"
        source = "pack" if base.name == "kb" else "kb_extra"
        for path in sorted(base.rglob("*.md")):
            relative = path.relative_to(base)
            found.append((prefix + relative.as_posix(), path, source))
    return found


def index_hash(content: str, embedder: Embedder | None) -> str:
    """What a file's pieces and vectors depend on: the way of chunking, the embedding model and the text."""
    model = embedder.name if embedder else KEYWORDS_ONLY
    return hashlib.sha256(f"{INDEX_VERSION}|{model}|{content}".encode()).hexdigest()


async def reindex(session: AsyncSession, kb_dirs: list[Path], embedder: Embedder | None, min_words: int) -> IndexReport:
    """Index new or changed files by content hash. Safe to run again; unchanged files are skipped. A file that was
    indexed without the model is done again when the model is there; without it, an unchanged file keeps what it has."""
    report = IndexReport(keyword_only=embedder is None)
    existing = {row.doc_id: row for row in await session.scalars(select(KbDocumentRow))}
    seen: set[str] = set()
    for doc_id, path, source in _iter_files(kb_dirs):
        seen.add(doc_id)
        content = path.read_text(encoding="utf-8", errors="replace")
        content_hash = index_hash(content, embedder)
        row = existing.get(doc_id)
        if row is not None and (row.content_hash == content_hash or (embedder is None and row.content == content)):
            report.unchanged += 1
            continue
        relative = Path(doc_id.removeprefix("extra/"))
        doc_type = doc_type_for(relative)
        parsed = markdown.parse(content)
        pieces = chunk_document(content, min_words, embedder)
        vectors = embedder.encode_documents([p.content for p in pieces]) if embedder else [None] * len(pieces)
        await session.execute(delete(KbChunkRow).where(KbChunkRow.doc_id == doc_id))
        if row is None:
            row = KbDocumentRow(doc_id=doc_id)
            session.add(row)
        row.doc_type = doc_type
        row.device_family = device_family_for(relative, doc_type)
        row.title = parsed.title or relative.stem
        row.content = content
        row.content_hash = content_hash
        row.indexed_at = func.now()  # every run is stamped with the newest of these
        row.word_count = len(content.split())
        row.source_dir = source
        await session.flush()
        for ordinal, (piece, vector) in enumerate(zip(pieces, vectors, strict=True)):
            session.add(
                KbChunkRow(
                    doc_id=doc_id,
                    heading_path=piece.heading_path,
                    ordinal=ordinal,
                    content=piece.content,
                    embedding=vector,
                )
            )
        report.indexed += 1
        report.chunks += len(pieces)
        report.too_long += sum(1 for p in pieces if embedder is not None and not fits(p.content, embedder))
        report.files.append(doc_id)
    for doc_id in set(existing) - seen:
        await session.execute(delete(KbDocumentRow).where(KbDocumentRow.doc_id == doc_id))
        report.removed += 1
    await session.flush()
    return report


async def get_document(session: AsyncSession, doc_id: str) -> KbDocument | None:
    row = await session.get(KbDocumentRow, doc_id)
    if row is None:
        return None
    parsed = markdown.parse(row.content)
    return KbDocument(
        doc_id=row.doc_id,
        title=row.title,
        doc_type=row.doc_type,
        device_family=row.device_family,
        content=row.content,
        content_hash=row.content_hash,
        headings=[s.heading_path for s in parsed.sections if s.heading_path],
    )


def code_tokens(query: str) -> list[str]:
    tokens = {m.group(0).strip() for m in _CODE_TOKEN.finditer(query)}
    return sorted(t for t in tokens if not _ASSET_ID.match(t))


_BM25_K1 = 1.2
_BM25_B = 0.75


async def _keyword_ranking(
    session: AsyncSession, query: str, type_filter: str, doc_types: list[str], limit: int
) -> list[dict[str, Any]]:
    """BM25 over the chunks' tsvector column. Postgres finds the chunks that share a word with the query;
    the score weighs rare words above common ones, which ts_rank alone does not do."""
    lexemes = list(
        (await session.execute(text("SELECT tsvector_to_array(to_tsvector('english', :q))"), {"q": query})).scalar_one()
        or []
    )
    if not lexemes:
        return []
    corpus = (await session.execute(text("SELECT count(*), coalesce(avg(length(tsv)), 1) FROM kb_chunks"))).one()
    total, average_length = int(corpus[0]), float(corpus[1]) or 1.0
    frequencies: dict[str, int] = dict(
        (
            await session.execute(
                text(
                    "SELECT u.lexeme, count(*) FROM kb_chunks c, LATERAL unnest(c.tsv) AS u "
                    "WHERE u.lexeme = ANY(:lexemes) GROUP BY u.lexeme"
                ),
                {"lexemes": lexemes},
            )
        ).all()
    )
    rows = (
        await session.execute(
            text(
                f"""
                SELECT c.id, c.doc_id, c.heading_path, c.content, length(c.tsv) AS length, u.lexeme,
                       coalesce(array_length(u.positions, 1), 1) AS tf
                FROM kb_chunks c JOIN kb_documents d ON d.doc_id = c.doc_id, LATERAL unnest(c.tsv) AS u
                WHERE u.lexeme = ANY(:lexemes) {type_filter}
                """
            ),
            {"lexemes": lexemes, "types": doc_types},
        )
    ).all()
    chunks: dict[int, dict[str, Any]] = {}
    for row in rows:
        chunk = chunks.setdefault(
            row.id,
            {
                "id": row.id,
                "doc_id": row.doc_id,
                "heading_path": row.heading_path,
                "content": row.content,
                "score": 0.0,
            },
        )
        df = int(frequencies.get(row.lexeme, 1))
        idf = math.log(1 + (total - df + 0.5) / (df + 0.5))
        tf = float(row.tf)
        norm = 1 - _BM25_B + _BM25_B * float(row.length) / average_length
        chunk["score"] += idf * tf * (_BM25_K1 + 1) / (tf + _BM25_K1 * norm)
    return sorted(chunks.values(), key=lambda c: c["score"], reverse=True)[:limit]


@dataclass
class _Candidate:
    chunk_id: int
    doc_id: str
    heading_path: str
    content: str
    keyword_rank: int | None = None
    vector_rank: int | None = None
    similarity: float = 0.0
    score: float = 0.0


async def search(
    session: AsyncSession,
    *,
    query: str,
    device_family: str,
    doc_types: list[str],
    top_k: int,
    embedder: Embedder | None,
    settings: dict[str, Any],
) -> SearchResult:
    """Keyword and vector search merged by reciprocal rank fusion, with an exact-match boost for code-like
    tokens and a boost (not a filter) for the ticket's device family. Documents are ranked by their best piece."""
    limit = int(settings["candidates_per_search"])
    rrf_k = float(settings["rrf_k"])
    type_filter = "AND d.doc_type = ANY(:types)" if doc_types else ""
    params: dict[str, Any] = {"limit": limit, "types": doc_types}
    candidates: dict[int, _Candidate] = {}

    for position, hit in enumerate(await _keyword_ranking(session, query, type_filter, doc_types, limit), start=1):
        candidates[hit["id"]] = _Candidate(
            hit["id"], hit["doc_id"], hit["heading_path"], hit["content"], keyword_rank=position
        )

    if embedder is not None:
        # In a worker thread: encoding takes about 80 ms of CPU and would hold up every other request meanwhile.
        params["vec"] = str(await asyncio.to_thread(embedder.encode_query, query))
        vector_sql = text(
            f"""
            SELECT c.id, c.doc_id, c.heading_path, c.content, 1 - (c.embedding <=> CAST(:vec AS vector)) AS similarity
            FROM kb_chunks c JOIN kb_documents d ON d.doc_id = c.doc_id
            WHERE c.embedding IS NOT NULL {type_filter}
            ORDER BY c.embedding <=> CAST(:vec AS vector) LIMIT :limit
            """
        )
        for position, row in enumerate((await session.execute(vector_sql, params)).all(), start=1):
            candidate = candidates.get(row.id) or _Candidate(row.id, row.doc_id, row.heading_path, row.content)
            candidate.vector_rank = position
            candidate.similarity = float(row.similarity)
            candidates[row.id] = candidate

    families = {
        row.doc_id: (row.device_family, row.title, row.doc_type)
        for row in (
            await session.execute(
                select(KbDocumentRow.doc_id, KbDocumentRow.device_family, KbDocumentRow.title, KbDocumentRow.doc_type)
            )
        ).all()
    }
    tokens = [t.lower() for t in code_tokens(query)]
    for candidate in candidates.values():
        score = 0.0
        if candidate.keyword_rank is not None:
            score += 1.0 / (rrf_k + candidate.keyword_rank)
        if candidate.vector_rank is not None:
            score += 1.0 / (rrf_k + candidate.vector_rank)
        lowered = candidate.content.lower()
        if any(token in lowered for token in tokens):
            score += float(settings["code_token_boost"])
        if device_family and families.get(candidate.doc_id, ("", "", ""))[0] == device_family:
            score += float(settings["device_family_boost"])
        candidate.score = score

    by_doc: dict[str, list[_Candidate]] = defaultdict(list)
    for candidate in candidates.values():
        by_doc[candidate.doc_id].append(candidate)
    ranked = sorted(by_doc.items(), key=lambda item: max(c.score for c in item[1]), reverse=True)[:top_k]

    hits: list[SearchHit] = []
    for doc_id, pieces in ranked:
        pieces.sort(key=lambda c: c.score, reverse=True)
        family, title, doc_type = families.get(doc_id, ("general", doc_id, "runbook"))
        hits.append(
            SearchHit(
                doc_id=doc_id,
                title=title,
                doc_type=doc_type,
                device_family=family,
                score=round(pieces[0].score, 5),
                keyword_hit=any(c.keyword_rank is not None for c in pieces),
                vector_similarity=round(max(c.similarity for c in pieces), 4),
                sections=[
                    SearchSection(heading_path=c.heading_path, excerpt=c.content[:600], score=round(c.score, 5))
                    for c in pieces[:3]
                ],
            )
        )
    threshold = float(settings["vector_similarity_threshold"])
    if not hits:
        passes = False
    elif embedder is None:
        passes = hits[0].keyword_hit
    else:
        passes = hits[0].keyword_hit and hits[0].vector_similarity >= threshold
    return SearchResult(query=query, keyword_only=embedder is None, passes_bar=passes, hits=hits)
