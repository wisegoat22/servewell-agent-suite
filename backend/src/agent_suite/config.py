"""Settings from the environment. Nothing a reviewer would want to change is hard-coded elsewhere."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

LlmMode = Literal["live", "record", "replay", "down"]

_BACKEND_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """All runtime settings. Per-step model settings live in configs/steps.yaml."""

    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    app_env: str = "dev"
    log_level: str = "INFO"

    database_url: str = "postgresql+psycopg://agent:agent@localhost:5433/agent_suite"

    anthropic_api_key: SecretStr | None = None
    llm_mode: LlmMode = "live"

    max_spend_usd: float = 40.0
    max_run_cost_usd: float = 1.50
    retry_delays_seconds: Annotated[list[float], NoDecode] = Field(default_factory=lambda: [10.0, 30.0, 60.0])
    allow_high_effort: bool = False

    max_concurrent_runs: int = 4
    scorecard_concurrency: int = 2
    expiry_sweep_seconds: float = 30.0

    data_dir: Path = _BACKEND_ROOT.parent / "data"
    docs_dir: Path = _BACKEND_ROOT.parent / "docs"
    config_dir: Path = _BACKEND_ROOT / "configs"

    embedding_model: str = "Snowflake/snowflake-arctic-embed-m-v1.5"
    embedding_device: str = "cpu"

    code_version: str = "0.1.0"

    @field_validator("retry_delays_seconds", mode="before")
    @classmethod
    def _split_delays(cls, value: object) -> object:
        if isinstance(value, str):
            return [float(part) for part in value.split(",") if part.strip()]
        return value

    @property
    def is_dev(self) -> bool:
        return self.app_env == "dev"

    @property
    def pack_dir(self) -> Path:
        return self.data_dir / "pack"

    @property
    def kb_dirs(self) -> list[Path]:
        return [self.pack_dir / "kb", self.data_dir / "kb_extra"]

    @property
    def seeds_dir(self) -> Path:
        return self.data_dir / "seeds"

    @property
    def recordings_dir(self) -> Path:
        return self.data_dir / "recordings"

    @property
    def models_dir(self) -> Path:
        return self.data_dir / "models"

    @property
    def has_api_key(self) -> bool:
        return self.anthropic_api_key is not None and bool(self.anthropic_api_key.get_secret_value())


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
