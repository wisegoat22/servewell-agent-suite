"""Load the data pack and seeds into Postgres and print the row counts."""

from __future__ import annotations

import sys

from agent_suite.config import get_settings
from agent_suite.db.loader import load_all, table_counts
from agent_suite.db.session import get_sync_engine


def main() -> int:
    settings = get_settings()
    engine = get_sync_engine()
    counts = load_all(engine, settings.pack_dir, settings.seeds_dir)
    print(f"Loaded: {counts}")
    print(f"Rows now: {table_counts(engine)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
