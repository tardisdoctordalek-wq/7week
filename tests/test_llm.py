import io
import json
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import llm  # noqa: E402

GEMINI = llm.MODELS["Gemini 3.5 Flash-Lite"]
HAIKU = llm.MODELS["Claude Haiku 5.5"]


class _FakeSSEStream:
    def __init__(self, events: list[dict]):
        lines = []
        for ev in events:
            lines.append(f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8"))
        self._buf = io.BytesIO(b"".join(lines))

    def readline(self) -> bytes:
        return self._buf.readline()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _http_error(url: str, code: int, body: dict) -> urllib.error.HTTPError:
    fp = io.BytesIO(json.dumps(body).encode("utf-8"))
    return urllib.error.HTTPError(url, code, "Error", hdrs=None, fp=fp)


def test_gemini_streams_text_and_counts_thinking_tokens():
    calls = []
    events = [
        {"candidates": [{"content": {"parts": [{"thought": True, "text": "내부생각"}, {"text": "안녕"}]}}]},
        {
            "candidates": [{"content": {"parts": [{"text": "하세요"}]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 1000, "candidatesTokenCount": 200, "thoughtsTokenCount": 300},
        },
    ]
    orig = llm._open_sse
    llm._open_sse = lambda url, headers, payload: (calls.append((url, headers, payload)) or _FakeSSEStream(events))
    try:
        seen = []
        res = llm.generate(GEMINI, "AIzaTestKey", "sys", "user", seen.append)
        assert res.text == "안녕하세요" and seen == ["안녕", "하세요"]
        assert (res.input_tokens, res.output_tokens, res.truncated) == (1000, 500, False)
        url, headers, payload = calls[0]
        assert "gemini-3.5-flash-lite:streamGenerateContent?alt=sse" in url
        assert headers["x-goog-api-key"] == "AIzaTestKey"
        assert payload["systemInstruction"]["parts"][0]["text"] == "sys"
        assert payload["generationConfig"]["maxOutputTokens"] == llm.GOOGLE_MAX_OUTPUT_TOKENS == 65536
    finally:
        llm._open_sse = orig


def test_anthropic_streams_text_and_handles_thinking():
    calls = []
    events = [
        {"type": "message_start", "message": {"usage": {"input_tokens": 1500, "output_tokens": 1}}},
        {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "사고중..."}},
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "초안 "}},
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "완료"}},
        {"type": "message_delta", "delta": {"stop_reason": "max_tokens"}, "usage": {"output_tokens": 800}},
    ]
    orig = llm._open_sse
    llm._open_sse = lambda url, headers, payload: (calls.append((url, headers, payload)) or _FakeSSEStream(events))
    try:
        seen = []
        res = llm.generate(HAIKU, "sk-ant-test", "sys_p", "user_m", seen.append)
        assert res.text == "초안 완료" and seen == ["초안 ", "완료"]
        assert (res.input_tokens, res.output_tokens, res.truncated) == (1500, 800, True)
        url, headers, payload = calls[0]
        assert url == "https://api.anthropic.com/v1/messages"
        assert headers["x-api-key"] == "sk-ant-test"
        assert payload["stream"] is True and payload["system"] == "sys_p"
    finally:
        llm._open_sse = orig


def test_gemini_safety_stop_is_error():
    orig = llm._open_sse
    llm._open_sse = lambda *a: _FakeSSEStream([{"candidates": [{"finishReason": "SAFETY"}]}])
    try:
        try:
            llm.generate(GEMINI, "k", "s", "u", lambda _: None)
            assert False, "Expected LLMError"
        except llm.LLMError as e:
            assert "SAFETY" in str(e)
    finally:
        llm._open_sse = orig


def test_gemini_rate_limit_and_bad_key():
    orig = llm._open_sse
    try:
        llm._open_sse = lambda u, *a: (_ for _ in ()).throw(
            _http_error(u, 429, {"error": {"code": 429, "message": "quota"}})
        )
        try:
            llm.generate(GEMINI, "k", "s", "u", lambda _: None)
            assert False, "Expected LLMError"
        except llm.LLMError as e:
            assert "요청 한도" in str(e)

        llm._open_sse = lambda u, *a: (_ for _ in ()).throw(
            _http_error(u, 400, {"error": {"code": 400, "message": "API key not valid. Please pass a valid API key."}})
        )
        try:
            llm.generate(GEMINI, "k", "s", "u", lambda _: None)
            assert False, "Expected LLMError"
        except llm.LLMError as e:
            assert "API 키가 올바르지" in str(e)

        llm._open_sse = lambda u, *a: (_ for _ in ()).throw(
            _http_error(u, 403, {"error": {"code": 403, "message": "model requires billing"}})
        )
        try:
            llm.generate(llm.MODELS["Gemini 4 Neon (유료 전용)"], "k", "s", "u", lambda _: None)
            assert False, "Expected LLMError"
        except llm.LLMError as e:
            assert "결제 등록" in str(e)
    finally:
        llm._open_sse = orig


def test_anthropic_auth_and_refusal():
    orig = llm._open_sse
    try:
        llm._open_sse = lambda u, *a: (_ for _ in ()).throw(
            _http_error(u, 401, {"error": {"type": "authentication_error", "message": "invalid x-api-key"}})
        )
        try:
            llm.generate(HAIKU, "bad", "s", "u", lambda _: None)
            assert False, "Expected LLMError"
        except llm.LLMError as e:
            assert "API 키가 올바르지" in str(e)

        llm._open_sse = lambda *a: _FakeSSEStream(
            [{"type": "message_delta", "delta": {"stop_reason": "refusal"}, "usage": {"output_tokens": 5}}]
        )
        try:
            llm.generate(HAIKU, "k", "s", "u", lambda _: None)
            assert False, "Expected LLMError"
        except llm.LLMError as e:
            assert "처리하지 않았습니다" in str(e)
    finally:
        llm._open_sse = orig


def test_cost():
    from datetime import date

    assert abs(llm.cost_usd(HAIKU, 100_000, 100_000) - 0.06) < 1e-9
    assert abs(llm.cost_usd(HAIKU, 200_000, 0) - 0.10) < 1e-9  # 10만 토큰 초과 단가
    assert abs(llm.cost_usd(GEMINI, 1_000_000, 1_000_000) - 2.80) < 1e-9
    flash38 = llm.MODELS["Gemini 3.8 Flash"]
    assert abs(llm.cost_usd(flash38, 1_000_000, 1_000_000, today=date(2026, 12, 31)) - 4.50) < 1e-9
    assert abs(llm.cost_usd(flash38, 1_000_000, 1_000_000, today=date(2027, 1, 1)) - 9.00) < 1e-9
    assert abs(llm.cost_usd(llm.MODELS["Gemini Helium"], 1_000_000, 1_000_000) - 9.00) < 1e-9
    assert abs(llm.cost_usd(llm.MODELS["Gemini 4 Neon (유료 전용)"], 1_000_000, 1_000_000) - 18.00) < 1e-9
    assert abs(llm.cost_usd(llm.MODELS["Gemini 4 Carbon (유료 전용)"], 1_000_000, 1_000_000) - 24.00) < 1e-9


def test_check_key():
    google = llm.PROVIDERS["google"]
    assert llm.check_key(google, "AIzaSyExample123") == (None, None)
    err, _ = llm.check_key(google, "Connection error Is server still running?")
    assert err and "띄어쓰기" in err
    err, warn = llm.check_key(google, "sk-ant-abc")
    assert err is None and "AIza" in warn
