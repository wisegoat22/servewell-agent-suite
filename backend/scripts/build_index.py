"""Index new or changed knowledge files from data/pack/kb and data/kb_extra. Unchanged files are skipped."""

from __future__ import annotations

import asyncio
import sys
import time

from agent_suite.config import get_settings
from agent_suite.db.session import get_sessionmaker
from agent_suite.services.platform.local import LocalPlatform


async def main() -> int:
    settings = get_settings()
    platform = LocalPlatform(get_sessionmaker(), settings.kb_dirs)
    started = time.monotonic()
    report = await platform.reindex_knowledge()
    print(f"Index: {report} in {time.monotonic() - started:.1f}s")
    if report["too_long"]:
        print(f"Warning: {report['too_long']} piece(s) are longer than the embedding model reads.")
    if report["keyword_only"]:
        print("Warning: the embedding model did not load. Search uses keywords only. Run make setup.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
