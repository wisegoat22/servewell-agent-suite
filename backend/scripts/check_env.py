"""Check that the environment is ready. Prints what is missing and never prints a secret."""

from __future__ import annotations

import sys

from sqlalchemy import create_engine, text

from agent_suite.config import get_settings


def main() -> int:
    settings = get_settings()
    problems: list[str] = []
    notes: list[str] = []

    if settings.has_api_key:
        notes.append("ANTHROPIC_API_KEY is set (value not shown).")
    else:
        notes.append("ANTHROPIC_API_KEY is not set. Model calls will fail; everything else works.")

    runbook = settings.pack_dir / "kb" / "runbooks" / "printer-offline.md"
    if runbook.exists():
        notes.append(f"Data pack found at {settings.pack_dir}.")
    else:
        problems.append(f"Data pack not unpacked: {runbook} is missing. Run make setup.")

    model_dir = settings.models_dir
    if model_dir.exists() and any(model_dir.rglob("config.json")):
        notes.append("Embedding model is in the local cache.")
    else:
        problems.append("Embedding model not downloaded. Run make setup.")

    try:
        with create_engine(settings.database_url).connect() as connection:
            connection.execute(text("select 1"))
        notes.append("Database is reachable.")
    except Exception as exc:  # the check reports any failure in plain words
        problems.append(f"Database is not reachable: {type(exc).__name__}.")

    for line in notes:
        print(f"ok    {line}")
    for line in problems:
        print(f"todo  {line}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
