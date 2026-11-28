"""Talk to the office LLM through any OpenAI-compatible endpoint
(Ollama, vLLM, LM Studio, LiteLLM, ...)."""

from __future__ import annotations

import re
import time
from typing import Any, Callable, TypeVar

from pydantic import BaseModel, ValidationError

from .config import LLMConfig

T = TypeVar("T", bound=BaseModel)

ATTEMPTS = 3


class LLMError(Exception):
    """Base class for LLM problems."""


class LLMUnavailableError(LLMError):
    """Server unreachable, timed out, or refused the request (auth, bad model...)."""


class LLMResponseError(LLMError):
    """The server answered, but not with valid JSON for the schema (after one repair)."""


def json_only(text: str) -> str:
    """Strip <think> reasoning, ```json fences and any chatter around the outermost {...}."""
    text = re.sub(r"(?s)<think>.*?</think>", "", text or "")
    text = re.sub(r"(?s)^.*?</think>", "", text)          # opening tag eaten by the server
    text = re.sub(r"^```(?:json)?\s*|```\s*$", "", (text or "").strip(), flags=re.M)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end < start:
        raise ValueError("no JSON object in the response")
    return text[start:end + 1]


def _transient_errors() -> tuple[type[BaseException], ...]:
    import openai
    return (openai.APIConnectionError, openai.APITimeoutError,   # APITimeoutError ⊂ APIConnectionError
            openai.InternalServerError, openai.RateLimitError)


class LLM:
    def __init__(self, cfg: LLMConfig, client: Any = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.cfg = cfg
        self._sleep = sleep
        if client is None:
            from openai import OpenAI
            client = OpenAI(base_url=cfg.base_url, api_key=cfg.get_api_key(),
                            timeout=cfg.timeout_sec, max_retries=0)
        self.client = client

    # ------------------------------------------------------------ transport
    def _ask(self, messages: list[dict]) -> str:
        transient = _transient_errors()
        for attempt in range(ATTEMPTS):
            try:
                r = self.client.chat.completions.create(
                    model=self.cfg.model, messages=messages,
                    temperature=self.cfg.temperature)
                return r.choices[0].message.content or ""
            except transient as e:
                if attempt == ATTEMPTS - 1:
                    raise LLMUnavailableError(
                        f"LLM at {self.cfg.base_url} not reachable after {ATTEMPTS} tries: {e}"
                    ) from None
                self._sleep(2 * (attempt + 1))
            except Exception as e:  # auth error, unknown model, 4xx ...
                if type(e).__module__.startswith("openai"):
                    raise LLMUnavailableError(f"LLM request failed: {e}") from None
                raise
        raise AssertionError("unreachable")

    # ------------------------------------------------------------ public
    def ask_json(self, system: str, user: str, schema: type[T]) -> T:
        msgs = [{"role": "system", "content": system},
                {"role": "user", "content": user}]
        raw = self._ask(msgs)
        try:
            return schema.model_validate_json(json_only(raw))
        except (ValidationError, ValueError) as e:              # one repair attempt
            msgs += [{"role": "assistant", "content": raw},
                     {"role": "user", "content":
                      f"Invalid JSON: {_short(e)}. Return ONLY the corrected JSON object."}]
            raw = self._ask(msgs)
            try:
                return schema.model_validate_json(json_only(raw))
            except (ValidationError, ValueError) as e2:
                raise LLMResponseError(f"LLM returned invalid JSON twice: {_short(e2)}") from None

    def list_models(self) -> list[str]:
        """Model IDs the server offers (GET /v1/models)."""
        try:
            return sorted(m.id for m in self.client.models.list())
        except _transient_errors() as e:
            raise LLMUnavailableError(f"LLM at {self.cfg.base_url} not reachable: {e}") from None
        except Exception as e:
            if type(e).__module__.startswith("openai"):
                raise LLMUnavailableError(f"LLM request failed: {e}") from None
            raise

    def ping(self) -> str:
        """Tiny round trip; returns the model's reply."""
        reply = self._ask([{"role": "user",
                            "content": 'Reply with exactly this JSON: {"ok": true}'}])
        return reply.strip()


def _short(e: Exception) -> str:
    if isinstance(e, ValidationError):
        return "; ".join(f"{'.'.join(map(str, x['loc'])) or 'root'}: {x['msg']}"
                         for x in e.errors())[:500]
    return str(e)[:500]


__all__ = ["LLM", "LLMError", "LLMUnavailableError", "LLMResponseError", "json_only"]
