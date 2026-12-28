"""Claude(Anthropic)와 Gemini(Google) REST 스트리밍 호출을 파이썬 표준 라이브러리만으로 감싼다."""

from dataclasses import dataclass
from datetime import date
import json
import ssl
from typing import Callable
import urllib.error
import urllib.parse
import urllib.request

MAX_OUTPUT_TOKENS = 16000
GOOGLE_MAX_OUTPUT_TOKENS = 65536  # Gemini 3/4 사고+출력 통합 상한 (64K)
REQUEST_TIMEOUT_SEC = 180
USER_AGENT = "7week-sogyeonseo/2.2"

# 100만 토큰당 USD (유료 기준). Gemini 무료 키로 쓰면 실제 청구액은 0원이다.
MODELS = {
    "Claude Haiku 5.5": {
        "provider": "anthropic", "id": "claude-haiku-5-5",
        "in": 0.10, "out": 0.50, "long_threshold": 100_000, "in_long": 0.50, "out_long": 2.50,
    },
    "Claude Sonnet 5.5": {"provider": "anthropic", "id": "claude-sonnet-5-5", "in": 2.00, "out": 10.00},
    "Gemini 3.5 Flash-Lite": {"provider": "google", "id": "gemini-3.5-flash-lite", "in": 0.30, "out": 2.50},
    # 2026-12-31까지 할인가($0.75 / $3.75). 2027-01-01부터 $1.50 / $7.50 자동 적용.
    "Gemini 3.8 Flash": {
        "provider": "google", "id": "gemini-3.8-flash",
        "in": 0.75, "out": 3.75,
        "rate_change_date": date(2027, 1, 1), "in_after": 1.50, "out_after": 7.50,
    },
    "Gemini Helium": {"provider": "google", "id": "gemini-helium", "in": 1.50, "out": 7.50},
    "Gemini 4 Neon (유료 전용)": {
        "provider": "google", "id": "gemini-4-neon", "in": 3.00, "out": 15.00, "paid_only": True,
    },
    "Gemini 4 Carbon (유료 전용)": {
        "provider": "google", "id": "gemini-4-carbon", "in": 4.00, "out": 20.00, "paid_only": True,
    },
}

PROVIDERS = {
    "anthropic": {
        "name": "Anthropic (Claude)", "key_file": "api_key.txt", "env": ["ANTHROPIC_API_KEY"], "prefix": "sk-ant-",
    },
    "google": {
        "name": "Google AI Studio (Gemini)", "key_file": "gemini_key.txt", "env": ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
        "prefix": "AIza",
    },
}


def check_key(provider: dict, key: str) -> tuple[str | None, str | None]:
    """(오류, 경고)를 돌려준다. 오류가 있으면 그 키는 쓸 수 없다."""
    if not key.isascii() or any(c.isspace() for c in key):
        return "키에 띄어쓰기나 한글 등 키가 아닌 글자가 들어 있습니다. 키만 다시 복사해 붙여넣어 주세요.", None
    if not key.startswith(provider["prefix"]):
        return None, f"{provider['name']} 키는 보통 '{provider['prefix']}'로 시작합니다. 맞는 키인지 확인해 주세요."
    return None, None


class LLMError(Exception):
    """사용자에게 그대로 보여줄 수 있는 오류."""


@dataclass
class Result:
    text: str
    input_tokens: int
    output_tokens: int  # 사고과정(thinking) 토큰 포함
    truncated: bool


def cost_usd(model: dict, input_tokens: int, output_tokens: int, today: date | None = None) -> float:
    ref_date = today or date.today()
    rate_in = model["in"]
    rate_out = model["out"]
    if "rate_change_date" in model and ref_date >= model["rate_change_date"]:
        rate_in = model["in_after"]
        rate_out = model["out_after"]
    if "long_threshold" in model and input_tokens > model["long_threshold"]:
        rate_in = model["in_long"]
        rate_out = model["out_long"]
    return (input_tokens * rate_in + output_tokens * rate_out) / 1_000_000


def generate(model: dict, api_key: str, system: str, user: str, on_text: Callable[[str], None]) -> Result:
    if model["provider"] == "anthropic":
        return _generate_anthropic(model["id"], api_key, system, user, on_text)
    return _generate_google(model["id"], api_key, system, user, on_text)


def _open_sse(url: str, headers: dict[str, str], payload: dict):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req_headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "text/event-stream",
        "User-Agent": USER_AGENT,
        **headers,
    }
    req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
    ctx = ssl.create_default_context()
    return urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_SEC, context=ctx)


def _iter_sse_json(resp):
    """SSE 스트림에서 `data: {...}` 줄을 읽어 파싱한 JSON 객체를 순서대로 내보낸다."""
    while True:
        raw_line = resp.readline()
        if not raw_line:
            break
        line = raw_line.decode("utf-8", errors="replace").strip()
        if not line or not line.startswith("data:"):
            continue
        data_str = line[5:].strip()
        if not data_str or data_str == "[DONE]":
            continue
        yield json.loads(data_str)


def _extract_error_message(raw: str) -> str:
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            err = parsed.get("error")
            if isinstance(err, dict) and err.get("message"):
                return str(err["message"])
            if isinstance(err, str):
                return err
    except ValueError:
        pass
    return raw.strip() or "알 수 없는 오류"


def _generate_anthropic(model_id: str, api_key: str, system: str, user: str, on_text: Callable[[str], None]) -> Result:
    url = "https://api.anthropic.com/v1/messages"
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
    }
    payload = {
        "model": model_id,
        "max_tokens": MAX_OUTPUT_TOKENS,
        "thinking": {"type": "adaptive"},
        "output_config": {"effort": "medium"},
        "system": system,
        "messages": [{"role": "user", "content": user}],
        "stream": True,
    }
    text_parts: list[str] = []
    input_tokens = 0
    output_tokens = 0
    stop_reason: str | None = None

    try:
        with _open_sse(url, headers, payload) as resp:
            for event in _iter_sse_json(resp):
                etype = event.get("type")
                if etype == "message_start":
                    usage = (event.get("message") or {}).get("usage") or {}
                    input_tokens = usage.get("input_tokens") or input_tokens
                    output_tokens = usage.get("output_tokens") or output_tokens
                elif etype == "content_block_delta":
                    delta = event.get("delta") or {}
                    if delta.get("type") == "text_delta" and delta.get("text"):
                        chunk = delta["text"]
                        text_parts.append(chunk)
                        on_text(chunk)
                elif etype == "message_delta":
                    delta = event.get("delta") or {}
                    if delta.get("stop_reason"):
                        stop_reason = delta["stop_reason"]
                    usage = event.get("usage") or {}
                    if usage.get("input_tokens") is not None:
                        input_tokens = usage["input_tokens"]
                    if usage.get("output_tokens") is not None:
                        output_tokens = usage["output_tokens"]
                elif etype == "error":
                    err = event.get("error") or {}
                    raise LLMError(f"API 오류: {err.get('message') or '스트리밍 중 오류가 발생했습니다.'}")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        msg = _extract_error_message(raw)
        if e.code == 401:
            raise LLMError("API 키가 올바르지 않습니다. 키를 다시 확인해 주세요.")
        if e.code == 403:
            raise LLMError("이 API 키로는 해당 모델을 사용할 수 없습니다. 콘솔에서 권한·결제 상태를 확인해 주세요.")
        if e.code == 429:
            raise LLMError("요청 한도를 초과했습니다. 잠시 후 다시 시도해 주세요.")
        raise LLMError(f"API 오류 ({e.code}): {msg}")
    except LLMError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError):
        raise LLMError("인터넷 연결을 확인해 주세요.")

    if stop_reason == "refusal":
        raise LLMError("AI가 이 요청을 처리하지 않았습니다. 자료 내용을 확인하거나 다른 모델로 시도해 주세요.")
    return Result(
        text="".join(text_parts),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        truncated=stop_reason == "max_tokens",
    )


_GOOGLE_BLOCKED = {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION", "OTHER"}


def _generate_google(model_id: str, api_key: str, system: str, user: str, on_text: Callable[[str], None]) -> Result:
    safe_model = urllib.parse.quote(model_id, safe="-._")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{safe_model}:streamGenerateContent?alt=sse"
    headers = {"x-goog-api-key": api_key}
    payload = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {"maxOutputTokens": GOOGLE_MAX_OUTPUT_TOKENS},
    }
    text_parts: list[str] = []
    usage: dict | None = None
    finish: str | None = None

    try:
        with _open_sse(url, headers, payload) as resp:
            for event in _iter_sse_json(resp):
                items = event if isinstance(event, list) else [event]
                for item in items:
                    feedback = item.get("promptFeedback") or {}
                    if feedback.get("blockReason"):
                        raise LLMError("Gemini가 이 요청을 차단했습니다. 자료 내용을 확인하거나 다른 모델로 시도해 주세요.")
                    for cand in item.get("candidates") or []:
                        parts = (cand.get("content") or {}).get("parts") or []
                        for part in parts:
                            if not part.get("thought") and part.get("text"):
                                chunk = part["text"]
                                text_parts.append(chunk)
                                on_text(chunk)
                        if cand.get("finishReason"):
                            finish = cand["finishReason"]
                    if item.get("usageMetadata"):
                        usage = item["usageMetadata"]
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        msg = _extract_error_message(raw)
        if e.code == 429:
            raise LLMError(
                "요청 한도를 초과했습니다. 무료 키는 분당·하루 요청 수 제한이 있으며, "
                "유료 전용 모델(Neon·Carbon)은 결제 등록이 필요합니다. 잠시 후 다시 시도해 주세요."
            )
        if e.code in (400, 401, 403) and ("key" in msg.lower() or "key" in raw.lower()):
            raise LLMError("API 키가 올바르지 않습니다. Google AI Studio에서 키를 다시 확인해 주세요.")
        if e.code == 403:
            raise LLMError(
                "이 API 키로는 해당 모델을 사용할 수 없습니다. "
                "유료 전용 모델(Neon·Carbon)은 Google AI Studio에서 결제 등록이 필요합니다."
            )
        if e.code == 404:
            raise LLMError(f"모델 '{model_id}'을(를) 찾을 수 없습니다. 모델 이름이 바뀌었을 수 있습니다.")
        if e.code >= 500:
            raise LLMError(f"Gemini 서버 오류 ({e.code}). 잠시 후 다시 시도해 주세요.")
        raise LLMError(f"Gemini API 오류 ({e.code}): {msg}")
    except LLMError:
        raise
    except Exception as e:
        raise LLMError(f"Gemini 연결 오류: 인터넷 연결을 확인해 주세요. ({type(e).__name__})")

    if finish in _GOOGLE_BLOCKED:
        raise LLMError(f"Gemini가 응답을 중단했습니다 (사유: {finish}). 다른 모델로 시도해 주세요.")
    return Result(
        text="".join(text_parts),
        input_tokens=(usage.get("promptTokenCount") or 0) if usage else 0,
        output_tokens=((usage.get("candidatesTokenCount") or 0) + (usage.get("thoughtsTokenCount") or 0)) if usage else 0,
        truncated=finish == "MAX_TOKENS",
    )
