"""DEPRECATED: llm.py is no longer used by main.py.

The online path targets localhost:20128 (9router) and the fallback targets
127.0.0.1:11434 (Ollama). Neither local service is running, so llm.chat()
always fails. main.py uses Gemini (gemini-2.5-flash) directly.
Kept for reference only; do not import in new code.
"""

import json
import time
import requests
from config import BASE_URL, MODEL, api_key

LOCAL_URL = "http://127.0.0.1:11434/api/chat"
LOCAL_MODEL = "llama3.2:1b-seira-64k"
ONLINE_RETRY_AFTER = 0.0


def _read_message(msg):
    """Normalize OpenAI/Ollama message response to the parser's expected text."""
    if not isinstance(msg, dict):
        raise ValueError("LLM returned an invalid message")
    tool_calls = msg.get("tool_calls")
    if tool_calls:
        return json.dumps({"tool_calls": tool_calls})
    content = msg.get("content") or ""
    if not isinstance(content, str) or not content.strip():
        raise ValueError("LLM returned an empty response")
    return content.strip()


def _chat_online(messages):
    headers = {"Content-Type": "application/json"}
    key = api_key()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    payload = {
        "model": MODEL,
        "messages": messages,
        "temperature": 0.4,
        "max_tokens": 192,
    }
    response = requests.post(
        f"{BASE_URL}/chat/completions", json=payload, headers=headers, timeout=(2, 20)
    )
    response.raise_for_status()
    data = response.json()
    return _read_message(data["choices"][0]["message"])


def _chat_local(messages):
    payload = {
        "model": LOCAL_MODEL,
        "messages": messages,
        "stream": False,
        "keep_alive": "10m",
        "options": {"temperature": 0.4, "num_predict": 192},
    }
    response = requests.post(LOCAL_URL, json=payload, timeout=30)
    response.raise_for_status()
    data = response.json()
    return _read_message(data.get("message"))


def chat(messages):
    """Try 9router first, with a short circuit-breaker and Ollama fallback."""
    global ONLINE_RETRY_AFTER
    now = time.monotonic()
    if now < ONLINE_RETRY_AFTER:
        return _chat_local(messages)

    try:
        result = _chat_online(messages)
        ONLINE_RETRY_AFTER = 0.0
        return result
    except (requests.RequestException, ValueError, KeyError, IndexError) as online_error:
        # Do not waste time retrying a stopped router or deprecated combo every turn.
        ONLINE_RETRY_AFTER = time.monotonic() + 20.0
        print(f"9router tidak tersedia ({online_error}); memakai Ollama lokal.")
        try:
            return _chat_local(messages)
        except (requests.RequestException, ValueError, KeyError, IndexError) as local_error:
            raise RuntimeError(
                "AI online gagal dan fallback Ollama lokal juga gagal. "
                f"Online: {online_error}; lokal: {local_error}"
            ) from local_error
