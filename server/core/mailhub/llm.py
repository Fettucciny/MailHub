"""The household assistant model, through its OpenAI-compatible API.

The `Assistant` container on Unraid (llama.cpp serving Qwen3.5-4B, 4-bit, always loaded, two
request slots of 8192 tokens each, thinking off). MailHub uses it for the calendar agent and the
Junk review; Home Assistant can use it too. Since 2026-12-06; before that an on-demand Qwen3-4B
ran inside MailHub-Spam.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

LLM_URL = os.environ.get("MAILHUB_LLM_URL", "http://172.17.0.1:8796").rstrip("/")


class Unavailable(RuntimeError):
    """The model can't answer now (container restarting or unreachable): try again later."""


class TooLong(ValueError):
    """The request doesn't fit the model's context; retrying won't help."""


def text(limit: int) -> dict:
    return {"type": "string", "maxLength": limit}


def nullable(kind: dict) -> dict:
    return {"anyOf": [kind, {"type": "null"}]}


def fields(**props) -> dict:
    """The JSON schema of an object with exactly these fields, written in this order."""
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def chat(messages: list[dict], max_tokens: int = 700, temperature: float = 0.0, timeout: float = 300,
         schema: dict | None = None) -> dict:
    """One chat completion. Returns {"text", "prompt_tokens", "tokens", "seconds"}. With a JSON schema the server
    lets the model write nothing else: left free, it dropped the last bracket whenever a list had two entries
    (2026-12-24, 20 of 20 mails with two meetings) and the whole answer was lost."""
    req = {"model": "assistant", "messages": messages, "max_tokens": max_tokens, "temperature": temperature}
    if schema:
        req["response_format"] = {"type": "json_schema", "json_schema": {"name": "answer", "schema": schema}}
    body = json.dumps(req).encode()
    req = urllib.request.Request(LLM_URL + "/v1/chat/completions", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            res = json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read() or b"{}").get("error", {})
            msg = msg.get("message", "") if isinstance(msg, dict) else str(msg)
        except ValueError:
            msg = ""
        if e.code == 400 and "context" in msg.lower():
            raise TooLong(msg) from None
        raise Unavailable(msg or f"HTTP {e.code}") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
        raise Unavailable(str(getattr(e, "reason", e))) from None
    t = res.get("timings") or {}
    return {"text": (res.get("choices") or [{}])[0].get("message", {}).get("content") or "",
            "prompt_tokens": t.get("prompt_n"), "tokens": t.get("predicted_n"),
            "seconds": round(((t.get("prompt_ms") or 0) + (t.get("predicted_ms") or 0)) / 1000, 1)}


def json_answer(text: str) -> dict | None:
    """The JSON object in a model answer (it sometimes wraps it in a ```json fence)."""
    try:
        return json.loads(text[text.index("{"):text.rindex("}") + 1])
    except ValueError:
        return None


def health() -> dict:
    """{"model": file name, "state": "loaded" | "loading" | "unreachable"} for Settings."""
    try:
        with urllib.request.urlopen(LLM_URL + "/v1/models", timeout=5) as r:
            data = json.loads(r.read()).get("data") or [{}]
        name = os.path.basename(str((data[0].get("meta") or {}).get("model_path") or data[0].get("id") or "")) or None
        return {"model": name or "assistant", "state": "loaded"}
    except urllib.error.HTTPError as e:
        return {"model": None, "state": "loading" if e.code == 503 else "unreachable"}
    except Exception:  # noqa: BLE001
        return {"model": None, "state": "unreachable"}
