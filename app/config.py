"""Application configuration.

All settings are read from environment variables so the service can be
configured without code changes. Defaults are chosen for a small CPU-only
footprint.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration sourced from the environment."""

    model_config = SettingsConfigDict(
        env_prefix="",
        case_sensitive=False,
        extra="ignore",
    )

    # Hugging Face model identifier for Llama Prompt Guard 2 (86M).
    model_id: str = Field(default="meta-llama/Llama-Prompt-Guard-2-86M")

    # Optional Hugging Face token. The Llama models are gated and require a
    # token (plus accepted license) to download.
    hf_token: str | None = None

    # Directory used to cache downloaded model weights. Mount a volume here
    # to avoid re-downloading on every container start.
    hf_home: str = "/cache/huggingface"

    # Force CPU inference even if a GPU is visible. The image targets CPU.
    cpu_only: bool = True

    # Limit the number of Torch CPU threads. "0" lets Torch decide.
    torch_threads: int = Field(default=0)

    # Hard cap on tokens per request. The Prompt Guard 2 (DeBERTa-v2) model has
    # 512 max position embeddings; longer inputs are truncated. This bounds
    # per-request activation memory (the tokenizer's own model_max_length is an
    # effectively-infinite sentinel, so it must be set explicitly).
    max_tokens: int = Field(default=512)

    # Host/port for the ASGI server.
    host: str = "0.0.0.0"
    port: int = 8000

    # Maximum accepted request body size in bytes (1 MiB default).
    max_body_bytes: int = Field(default=1_048_576)

    # Log level for the application logger.
    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()