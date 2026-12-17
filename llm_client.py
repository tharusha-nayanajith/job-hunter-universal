"""Optional OpenAI-compatible LLM helper (OpenAI, OpenRouter, Gemini compat, or local Ollama).

Everything in Job Hunter Universal works 100% offline without an API key.
When LLM_API_KEY (or a local LLM_BASE_URL like Ollama) is configured in .env,
this module upgrades CV parsing, job scoring, and cover-email personalization.
"""
import json
import os
import re
from pathlib import Path
from typing import Any

import requests
from dotenv import dotenv_values

ROOT = Path(__file__).parent
ENV_PATH = ROOT / ".env"


def load_llm_config() -> dict[str, str]:
    vals = dotenv_values(ENV_PATH) if ENV_PATH.exists() else {}
    api_key = (vals.get("LLM_API_KEY") or os.environ.get("LLM_API_KEY") or vals.get("OPENAI_API_KEY") or os.environ.get("OPENAI_API_KEY") or "").strip()
    base_url = (vals.get("LLM_BASE_URL") or os.environ.get("LLM_BASE_URL") or "https://api.openai.com/v1").strip().rstrip("/")
    model = (vals.get("LLM_MODEL") or os.environ.get("LLM_MODEL") or "gpt-4o-mini").strip()
    return {
        "api_key": api_key,
        "base_url": base_url,
        "model": model,
    }


def is_llm_configured() -> bool:
    cfg = load_llm_config()
    if cfg["api_key"]:
        return True
    # Allow keyless local Ollama / LM Studio endpoints
    return any(h in cfg["base_url"].lower() for h in ("localhost", "127.0.0.1"))


def chat_json(system_prompt: str, user_prompt: str, timeout: int = 35) -> dict[str, Any] | None:
    """Call an OpenAI-compatible chat completions endpoint and parse a JSON object response."""
    if not is_llm_configured():
        return None
    cfg = load_llm_config()
    url = f"{cfg['base_url']}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if cfg["api_key"]:
        headers["Authorization"] = f"Bearer {cfg['api_key']}"

    payload: dict[str, Any] = {
        "model": cfg["model"],
        "temperature": 0.15,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    if "openai.com" in cfg["base_url"] or "openrouter.ai" in cfg["base_url"]:
        payload["response_format"] = {"type": "json_object"}

    try:
        r = requests.post(url, headers=headers, json=payload, timeout=timeout)
        if r.status_code != 200:
            return None
        data = r.json()
        content = (((data.get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
        content = content.strip()
        if not content:
            return None
        # Strip markdown fences if model wrapped JSON
        fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", content, re.S)
        if fence:
            content = fence.group(1)
        parsed = json.loads(content)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None
