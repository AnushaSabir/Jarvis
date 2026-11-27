import json
from typing import Any, Optional

import requests

from config import settings


def call_openai_chat(
    messages: list[dict[str, Any]],
    tools: Optional[list[dict[str, Any]]] = None,
    max_tokens: int = 700,
) -> dict[str, Any]:
    """Call OpenAI Chat Completions API via HTTPS (no extra SDK required)."""
    if not settings.openai_api_key:
        raise RuntimeError("OPENAI_API_KEY set nahi hai. .env file mein apni OpenAI key add karein.")

    payload: dict[str, Any] = {
        "model": settings.openai_model,
        "messages": messages,
        "max_tokens": max_tokens,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    resp = requests.post(
        "https://api.openai.com/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {settings.openai_api_key}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=30,
    )
    if not resp.ok:
        raise RuntimeError(f"OpenAI API HTTP {resp.status_code}: {resp.text[:300]}")

    data = resp.json()
    msg = data["choices"][0]["message"]
    tool_calls = []
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        tool_calls.append(
            {
                "id": tc.get("id", ""),
                "name": fn.get("name", ""),
                "arguments": fn.get("arguments", "{}"),
            }
        )

    return {
        "content": (msg.get("content") or "").strip(),
        "tool_calls": tool_calls,
        "raw_tool_calls": msg.get("tool_calls") or [],
    }


def call_anthropic_chat(
    messages: list[dict[str, Any]],
    system_prompt: str = "",
    tools: Optional[list[dict[str, Any]]] = None,
    max_tokens: int = 800,
) -> dict[str, Any]:
    """Call Anthropic Claude Messages API via HTTPS (no extra SDK required)."""
    if not settings.anthropic_api_key:
        raise RuntimeError("ANTHROPIC_API_KEY set nahi hai. .env file mein apni Claude key add karein.")

    payload: dict[str, Any] = {
        "model": settings.anthropic_model,
        "messages": messages,
        "max_tokens": max_tokens,
    }
    if system_prompt:
        payload["system"] = system_prompt
    if tools:
        payload["tools"] = tools

    resp = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={
            "x-api-key": settings.anthropic_api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=30,
    )
    if not resp.ok:
        raise RuntimeError(f"Claude API HTTP {resp.status_code}: {resp.text[:300]}")

    data = resp.json()
    blocks = data.get("content") or []
    text_parts = [b.get("text", "") for b in blocks if b.get("type") == "text"]
    tool_calls = [
        {
            "id": b.get("id", ""),
            "name": b.get("name", ""),
            "arguments": json.dumps(b.get("input") or {}),
        }
        for b in blocks
        if b.get("type") == "tool_use"
    ]

    return {
        "content": "\n".join(text_parts).strip(),
        "tool_calls": tool_calls,
        "raw_blocks": blocks,
    }
