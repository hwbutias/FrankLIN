from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FRANKLIN_", env_file=".env", extra="ignore")

    data_dir: Path = Path("./data-local")
    database_url: str = ""  # default: SQLite in data_dir
    qdrant_url: str = ""  # default: embedded Qdrant in data_dir
    encryption_key: str = ""  # Fernet key; default: generated once in data_dir
    api_token: str = ""  # required on every request when set

    ollama_url: str = "http://localhost:11434"
    # Defaults suit a laptop with 8 GB of memory and no graphics card.
    local_model: str = "qwen3:4b-instruct"
    local_context_tokens: int = 8_192
    embed_model: str = "nomic-embed-text"

    claude_model: str = "claude-opus-5-6"
    claude_effort: str = "high"
    gemini_model: str = "gemini-3.8-flash"
    cloud_context_tokens: int = 900_000

    sandbox_url: str = ""  # run_python is only offered when set
    max_upload_mb: int = 50

    @field_validator("local_model", "embed_model")
    @classmethod
    def _really_local(cls, name: str) -> str:
        # Ollama can proxy "*-cloud" / ":cloud" models to a hosted service, which
        # would silently defeat Local-Only mode.
        if name.endswith(("-cloud", ":cloud")):
            raise ValueError(f"{name!r} runs in Ollama's cloud; choose a local model")
        return name


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    return settings
