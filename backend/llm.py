"""Minimal OpenAI-compatible chat client (works with Sarvam, Gemini and OpenAI)."""
import json
import logging
import re

import requests

from .config import settings

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


def chat_json(system: str, user: str, timeout: float = 45) -> dict:
    cfg = settings.llm
    if cfg is None:
        raise LLMError("No LLM configured")
    base, key, model = cfg
    body = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": 0.1,
        "max_tokens": 4096,
        "response_format": {"type": "json_object"},
    }
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    if settings.llm_provider == "sarvam":
        headers["api-subscription-key"] = key
        effort = settings.llm_reasoning_effort.lower()
        body["reasoning_effort"] = None if effort in {"", "null", "off"} else effort
    try:
        r = requests.post(f"{base}/chat/completions", json=body, headers=headers, timeout=timeout)
    except requests.RequestException as e:
        raise LLMError(f"LLM request failed: {e}") from e
    if r.status_code >= 400:
        raise LLMError(f"LLM HTTP {r.status_code}: {r.text[:300]}")
    try:
        content = r.json()["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, ValueError) as e:
        raise LLMError(f"Unexpected LLM response: {r.text[:300]}") from e
    return extract_json(content)


def extract_json(content: str) -> dict:
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.S).strip()
    content = re.sub(r"^```(?:json)?|```$", "", content.strip(), flags=re.M).strip()
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", content, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
    raise LLMError(f"LLM did not return valid JSON: {content[:200]}")
