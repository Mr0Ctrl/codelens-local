"""Zero-dependency configuration loader (CLI > env > .env > defaults)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_LLM_BACKEND = "ollama"
DEFAULT_LLM_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_LLM_MODEL = "qwen2.5-coder:3b"
DEFAULT_LLM_NUM_CTX = 8192
DEFAULT_LLM_TEMPERATURE = 0.1
DEFAULT_LLM_TIMEOUT = 120.0
DEFAULT_EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"


@dataclass(frozen=True)
class CodeLensConfig:
    """Resolved runtime configuration for local embeddings and local SLM inference."""

    llm_backend: str = DEFAULT_LLM_BACKEND
    llm_base_url: str = DEFAULT_LLM_BASE_URL
    llm_model: str = DEFAULT_LLM_MODEL
    llm_num_ctx: int = DEFAULT_LLM_NUM_CTX
    llm_temperature: float = DEFAULT_LLM_TEMPERATURE
    llm_timeout: float = DEFAULT_LLM_TIMEOUT
    embed_model: str = DEFAULT_EMBEDDING_MODEL
    cache_dir: str | None = None
    local_files_only: bool = False


def _parse_bool(value: str | None, default: bool = False) -> bool:
    """Parse common truthy/falsy env values."""
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _load_dotenv_file(dotenv_path: Path) -> dict[str, str]:
    """Parse a simple KEY=VALUE `.env` file using stdlib only."""
    if not dotenv_path.is_file():
        return {}
    values: dict[str, str] = {}
    for raw_line in dotenv_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            values[key] = val
    return values


def load_config(
    repo_root: Path | str | None = None,
    *,
    llm_backend: str | None = None,
    llm_base_url: str | None = None,
    llm_model: str | None = None,
    llm_num_ctx: int | None = None,
    llm_temperature: float | None = None,
    llm_timeout: float | None = None,
    embed_model: str | None = None,
    cache_dir: str | None = None,
    local_files_only: bool | None = None,
) -> CodeLensConfig:
    """Load configuration with precedence: explicit args > os.environ > .env > defaults."""
    dotenv_values: dict[str, str] = {}
    if repo_root is not None:
        root = Path(repo_root).resolve()
        # Allow either `<repo>/.env` or `<repo>/.codelens/.env`
        dotenv_values.update(_load_dotenv_file(root / ".env"))
        dotenv_values.update(_load_dotenv_file(root / ".codelens" / ".env"))

    def _get(env_key: str) -> str | None:
        if env_key in os.environ:
            return os.environ[env_key]
        return dotenv_values.get(env_key)

    num_ctx_raw = _get("CODELENS_LLM_NUM_CTX")
    resolved_num_ctx = (
        llm_num_ctx
        if llm_num_ctx is not None
        else (int(num_ctx_raw) if num_ctx_raw else DEFAULT_LLM_NUM_CTX)
    )

    temperature_raw = _get("CODELENS_LLM_TEMPERATURE")
    resolved_temperature = (
        llm_temperature
        if llm_temperature is not None
        else (float(temperature_raw) if temperature_raw else DEFAULT_LLM_TEMPERATURE)
    )

    timeout_raw = _get("CODELENS_LLM_TIMEOUT")
    resolved_timeout = (
        llm_timeout
        if llm_timeout is not None
        else (float(timeout_raw) if timeout_raw else DEFAULT_LLM_TIMEOUT)
    )

    resolved_local_only = (
        local_files_only
        if local_files_only is not None
        else _parse_bool(_get("CODELENS_LOCAL_FILES_ONLY"), default=False)
    )

    return CodeLensConfig(
        llm_backend=(llm_backend or _get("CODELENS_LLM_BACKEND") or DEFAULT_LLM_BACKEND).strip().lower(),
        llm_base_url=(llm_base_url or _get("CODELENS_LLM_BASE_URL") or DEFAULT_LLM_BASE_URL).strip(),
        llm_model=(llm_model or _get("CODELENS_LLM_MODEL") or DEFAULT_LLM_MODEL).strip(),
        llm_num_ctx=resolved_num_ctx,
        llm_temperature=resolved_temperature,
        llm_timeout=resolved_timeout,
        embed_model=(embed_model or _get("CODELENS_EMBED_MODEL") or DEFAULT_EMBEDDING_MODEL).strip(),
        cache_dir=cache_dir or _get("CODELENS_CACHE_DIR") or None,
        local_files_only=resolved_local_only,
    )
