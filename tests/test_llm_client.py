"""Tests for dynamic config loading and loopback-only local LLM client."""

from __future__ import annotations

from pathlib import Path

import pytest

from codelens.config import (
    DEFAULT_LLM_BACKEND,
    DEFAULT_LLM_BASE_URL,
    DEFAULT_LLM_MODEL,
    DEFAULT_LLM_TEMPERATURE,
    load_config,
)
from codelens.llm_client import generate_chat, validate_loopback_url


def test_config_precedence_cli_over_env_over_dotenv_over_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Configuration resolves in strict order: explicit args > os.environ > .env > defaults."""
    monkeypatch.delenv("CODELENS_LLM_BACKEND", raising=False)
    monkeypatch.delenv("CODELENS_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("CODELENS_LLM_MODEL", raising=False)
    monkeypatch.delenv("CODELENS_LLM_TEMPERATURE", raising=False)
    monkeypatch.delenv("CODELENS_LOCAL_FILES_ONLY", raising=False)

    # 1. Defaults
    cfg_default = load_config(tmp_path)
    assert cfg_default.llm_backend == DEFAULT_LLM_BACKEND
    assert cfg_default.llm_base_url == DEFAULT_LLM_BASE_URL
    assert cfg_default.llm_model == DEFAULT_LLM_MODEL
    assert cfg_default.llm_temperature == DEFAULT_LLM_TEMPERATURE
    assert cfg_default.local_files_only is False

    # 2. .env overrides defaults
    (tmp_path / ".env").write_text(
        "CODELENS_LLM_BACKEND=openai\n"
        "CODELENS_LLM_BASE_URL=http://127.0.0.1:8085/v1\n"
        "CODELENS_LLM_MODEL=custom-3b\n"
        "CODELENS_LLM_TEMPERATURE=0.0\n"
        "CODELENS_LOCAL_FILES_ONLY=1\n",
        encoding="utf-8",
    )
    cfg_dotenv = load_config(tmp_path)
    assert cfg_dotenv.llm_backend == "openai"
    assert cfg_dotenv.llm_base_url == "http://127.0.0.1:8085/v1"
    assert cfg_dotenv.llm_model == "custom-3b"
    assert cfg_dotenv.llm_temperature == 0.0
    assert cfg_dotenv.local_files_only is True

    # 3. Environment variable overrides .env
    monkeypatch.setenv("CODELENS_LLM_MODEL", "env-7b")
    monkeypatch.setenv("CODELENS_LLM_TEMPERATURE", "0.25")
    cfg_env = load_config(tmp_path)
    assert cfg_env.llm_model == "env-7b"
    assert cfg_env.llm_temperature == 0.25

    # 4. Explicit CLI argument overrides env
    cfg_cli = load_config(tmp_path, llm_model="cli-override", llm_temperature=0.0)
    assert cfg_cli.llm_model == "cli-override"
    assert cfg_cli.llm_temperature == 0.0


def test_validate_loopback_url_allows_local_and_blocks_external() -> None:
    """Loopback guard permits localhost/127.0.0.1/::1 and rejects external hosts."""
    assert validate_loopback_url("http://127.0.0.1:11434/") == "http://127.0.0.1:11434"
    assert validate_loopback_url("http://localhost:8080/v1") == "http://localhost:8080/v1"
    assert validate_loopback_url("http://[::1]:11434") == "http://[::1]:11434"

    with pytest.raises(ValueError, match="loopback-only"):
        validate_loopback_url("https://api.openai.com/v1")
    with pytest.raises(ValueError, match="loopback-only"):
        validate_loopback_url("http://192.168.1.50:11434")
    with pytest.raises(ValueError, match="Unsupported URL scheme"):
        validate_loopback_url("file:///etc/passwd")


def test_generate_chat_rejects_unknown_backend() -> None:
    """Unknown LLM backend names raise ValueError cleanly."""
    with pytest.raises(ValueError, match="Unsupported LLM backend"):
        generate_chat(
            backend="cloud-xyz",
            base_url="http://127.0.0.1:11434",
            model="qwen2.5-coder:3b",
            system_prompt="sys",
            user_prompt="user",
        )
