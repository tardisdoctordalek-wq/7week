import base64
import json
import re
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import keyring
from keyring.backend import KeyringBackend

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app  # noqa: E402
import llm  # noqa: E402
import prompts  # noqa: E402


class _MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        super().__init__()
        self.store = {}

    def get_password(self, service, username):
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def delete_password(self, service, username):
        self.store.pop((service, username), None)


def _api(base_url: str, token: str, path: str, body: dict | None = None):
    headers = {"X-App-Token": token}
    data = None
    method = "GET"
    if body is not None:
        method = "POST"
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(base_url + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=10) as resp:
        raw = resp.read().decode("utf-8")
        ctype = resp.headers.get("Content-Type", "")
        if "application/json" in ctype:
            return resp.status, json.loads(raw)
        return resp.status, raw


def test_server_endpoints_caching_and_plan(tmp_path, monkeypatch):
    old_kr = keyring.get_keyring()
    keyring.set_keyring(_MemoryKeyring())
    server = app.AppServer(("127.0.0.1", 0), state=app.AppState(app_dir=tmp_path))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"

    try:
        # 1) HTML 및 토큰 주입 확인
        with urllib.request.urlopen(base_url + "/", timeout=5) as r:
            html = r.read().decode("utf-8")
        m = re.search(r'<meta name="app-token" content="([0-9a-f]+)">', html)
        assert m, "app-token meta tag missing"
        token = m.group(1)

        # 2) 토큰 없이 API 호출 시 403 거부
        try:
            urllib.request.urlopen(base_url + "/api/config", timeout=5)
            assert False, "Expected 403 without token"
        except urllib.error.HTTPError as e:
            assert e.code == 403

        # 3) 설정 조회 및 키 저장·삭제
        status, cfg = _api(base_url, token, "/api/config")
        assert status == 200 and len(cfg["models"]) == 4

        status, save_res = _api(base_url, token, "/api/key/save", {"providerId": "google", "key": "AIzaValidKey123"})
        assert status == 200 and "암호화" in save_res["message"]
        _, cfg2 = _api(base_url, token, "/api/config")
        assert cfg2["providers"]["google"]["savedKey"] == "AIzaValidKey123"

        # 4) PDF 추출 및 캐시 재사용 (종류 변경 시 바이트 재전송 불필요)
        monkeypatch.setattr(
            app,
            "read_pdf_pages",
            lambda _b: ["2026-09-20 교통사고 후 경추부 통증 VAS 7 및 운동범위 제한 관찰됨.", "짧은글"],
        )
        b64 = base64.b64encode(b"%PDF-fake").decode("ascii")
        _, ext1 = _api(
            base_url,
            token,
            "/api/pdf/extract",
            {"files": [{"id": "f1", "name": "입원기록.pdf", "kind": "입원", "dataBase64": b64}]},
        )
        assert "=== [입원] 입원기록.pdf p.1 ===" in ext1["records"]
        assert ext1["scannedSummary"] == "입원기록.pdf p.2"

        # 바이트 없이 종류만 통원으로 변경
        _, ext2 = _api(
            base_url,
            token,
            "/api/pdf/extract",
            {"files": [{"id": "f1", "name": "입원기록.pdf", "kind": "통원"}]},
        )
        assert "=== [통원] 입원기록.pdf p.1 ===" in ext2["records"]

        # 5) 7번 치료 계획 렌더링 및 근거 제거
        sample_draft = "1) 통증 : VAS 7 [근거: 통원 p.1]\n7) 필요한 치료 : (앱에서 작성)\n8) 검사 : 없음"
        _, plan_res = _api(
            base_url,
            token,
            "/api/plan/render",
            {"draft": sample_draft, "manualAccident": "2026-09-20", "aiAccident": None, "weeks": 8},
        )
        assert plan_res["manualStartDate"] == "2026.11.15"
        assert plan_res["manualEndDate"] == "2027.01.09"
        assert "완화를 위한 6주, 일상생활 복귀를 위한 재활 2주 등 총 8주" in plan_res["finalDraft"]
        assert "[근거:" not in plan_res["submitText"]

        # 6) AI 생성 SSE 스트리밍 및 캐시 재사용 확인
        llm_calls = []

        def fake_generate(model, api_key, system, user, on_text):
            llm_calls.append((model["id"], user))
            out = (
                f"{prompts.ACCIDENT_MARK} 2026-09-20 [근거: 통원 p.1]\n"
                f"{prompts.DRAFT_MARK}\n1) 통증 : 잔존 [근거: 통원 p.1]\n7) 치료 : (앱에서 작성)\n"
                f"{prompts.REVIEW_MARK}\n- ROM 추가 기재 권장"
            )
            on_text(out[:20])
            on_text(out[20:])
            return llm.Result(text=out, input_tokens=500, output_tokens=200, truncated=False)

        monkeypatch.setattr(llm, "generate", fake_generate)

        gen_payload = {
            "modelLabel": "Claude Haiku 5.5",
            "apiKey": "sk-ant-test123",
            "mode": prompts.MODE_PROGNOSIS,
            "records": ext2["records"],
            "memo": "",
            "force": False,
        }
        _, sse1 = _api(base_url, token, "/api/generate", gen_payload)
        events1 = [json.loads(line[5:].strip()) for line in sse1.splitlines() if line.startswith("data:")]
        done1 = [e for e in events1 if e["type"] == "done"][0]["result"]
        assert done1["reused"] is False and done1["aiAccident"] == "2026-09-20"
        assert len(llm_calls) == 1

        # 같은 입력 재요청 → 캐시 재사용 (LLM 추가 호출 없음)
        _, sse2 = _api(base_url, token, "/api/generate", gen_payload)
        done2 = [json.loads(line[5:].strip()) for line in sse2.splitlines() if line.startswith("data:")][-1]["result"]
        assert done2["reused"] is True and len(llm_calls) == 1

        # force=True → 새로 호출
        _, sse3 = _api(base_url, token, "/api/generate", gen_payload | {"force": True})
        done3 = [json.loads(line[5:].strip()) for line in sse3.splitlines() if line.startswith("data:")][-1]["result"]
        assert done3["reused"] is False and len(llm_calls) == 2

        # 동시 요청 잠금(gen_lock) 중일 때 409 반환 확인
        server.state.gen_lock.acquire()
        try:
            try:
                _api(base_url, token, "/api/generate", gen_payload)
                assert False, "Expected 409 when busy"
            except urllib.error.HTTPError as e:
                assert e.code == 409
        finally:
            server.state.gen_lock.release()
    finally:
        server.shutdown()
        server.server_close()
        keyring.set_keyring(old_kr)
