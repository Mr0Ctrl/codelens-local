"""Zero-dependency, loopback-only HTTP client for local SLMs (Ollama & llama-server)."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

_ALLOWED_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

CODE_QA_SYSTEM_PROMPT = (
    "You are CodeLens-Local, an offline codebase analysis assistant. "
    "Answer the user's question STRICTLY using only the provided Structural Relationships "
    "and Grounded Code Context. "
    "Rules:\n"
    "1. Cite exact `file:line` or `file:start-end` locations for every claim.\n"
    "2. Explain call relationships accurately using the provided edges; only attribute "
    "a method to a class if that class actually appears in the snippet or edge.\n"
    "3. Ignore retrieved snippets that are unrelated to the question—do not combine "
    "unrelated functions into one narrative.\n"
    "4. Do NOT write new code or answer general programming/off-topic questions that are "
    "not about the provided repository context. If the context does not contain the "
    "answer, reply only: \"I do not know.\"\n"
    "5. Do not invent CLI flags, filenames, or parameters absent from the snippets.\n"
    "6. Keep the answer concise, direct, and technical."
)


@dataclass(frozen=True)
class LLMResponse:
    """Structured response returned by a local SLM backend."""

    content: str
    backend: str
    model: str
    base_url: str
    prompt_eval_count: int | None = None
    eval_count: int | None = None


def validate_loopback_url(base_url: str) -> str:
    """Validate that `base_url` uses HTTP(S) and targets a loopback host only."""
    parsed = urllib.parse.urlparse(base_url.strip())
    if parsed.scheme not in ("http", "https"):
        raise ValueError(
            f"Unsupported URL scheme {parsed.scheme!r}; only http/https loopback URLs are allowed."
        )
    hostname = (parsed.hostname or "").lower()
    if hostname not in _ALLOWED_HOSTS:
        raise ValueError(
            f"Blocked non-local LLM endpoint host {hostname!r}. "
            "CodeLens-Local enforces loopback-only addresses (127.0.0.1, localhost, ::1) "
            "to guarantee air-gapped operation."
        )
    return base_url.rstrip("/")


def _post_json(url: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
    """Send a JSON POST request and decode the JSON response."""
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace").strip()
        raise RuntimeError(
            f"Local LLM server returned HTTP {exc.code} from {url}: {detail}"
        ) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(
            f"Could not reach local LLM server at {url}: {exc.reason}. "
            "Make sure Ollama or llama-server is running locally."
        ) from exc


def generate_chat(
    *,
    backend: str,
    base_url: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    num_ctx: int = 8192,
    temperature: float = 0.1,
    timeout: float = 120.0,
) -> LLMResponse:
    """Send a grounded chat completion request to a local Ollama or OpenAI-compatible server."""
    safe_base = validate_loopback_url(base_url)
    norm_backend = backend.strip().lower()
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    if norm_backend == "ollama":
        url = f"{safe_base}/api/chat"
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": temperature, "num_ctx": num_ctx},
        }
        raw = _post_json(url, payload, timeout=timeout)
        message = raw.get("message") or {}
        return LLMResponse(
            content=str(message.get("content", "")).strip(),
            backend=norm_backend,
            model=model,
            base_url=safe_base,
            prompt_eval_count=raw.get("prompt_eval_count"),
            eval_count=raw.get("eval_count"),
        )

    if norm_backend == "openai":
        endpoint = (
            f"{safe_base}/chat/completions"
            if safe_base.endswith("/v1")
            else f"{safe_base}/v1/chat/completions"
        )
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "stream": False,
        }
        raw = _post_json(endpoint, payload, timeout=timeout)
        choices = raw.get("choices") or []
        content = ""
        if choices:
            content = str((choices[0].get("message") or {}).get("content", "")).strip()
        usage = raw.get("usage") or {}
        return LLMResponse(
            content=content,
            backend=norm_backend,
            model=model,
            base_url=safe_base,
            prompt_eval_count=usage.get("prompt_tokens"),
            eval_count=usage.get("completion_tokens"),
        )

    raise ValueError(
        f"Unsupported LLM backend {backend!r}. Expected 'ollama' or 'openai'."
    )
