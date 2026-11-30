"""make stats: write the numbers for one ticket and the comparison with the manual process to
docs/value-estimate.md. Changing configs/value_assumptions.yaml changes both with no code change."""

from __future__ import annotations

import asyncio
import sys

from agent_suite.config import get_settings
from agent_suite.db.session import get_sessionmaker
from agent_suite.evaluation.stats_report import render_markdown, stats_bundle


async def main() -> int:
    settings = get_settings()
    async with get_sessionmaker()() as session:
        bundle = await stats_bundle(session, settings.config_dir / "value_assumptions.yaml")
    text = render_markdown(bundle)
    out = settings.docs_dir / "value-estimate.md"
    await asyncio.to_thread(out.parent.mkdir, parents=True, exist_ok=True)
    await asyncio.to_thread(out.write_text, text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
