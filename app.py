"""자동차보험 경상환자 8주 초과 치료 필요성 소견서 작성 보조 앱 (경량 로컬 웹 서버).

실행: python app.py   (Windows는 실행.bat 더블클릭)
"""

import argparse
import base64
from collections import OrderedDict
from datetime import date
import hashlib
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import re
import secrets
import ssl
import threading
import time
import urllib.error
import urllib.request
import webbrowser

import keystore
import llm
import prompts

APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"
HOST = "127.0.0.1"
DEFAULT_PORT = 8501
APP_VERSION = "2.2.0"
GITHUB_REPO = "tardisdoctordalek-wq/7week"
RELEASES_PAGE_URL = f"https://github.com/{GITHUB_REPO}/releases"
LATEST_RELEASE_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
UPDATE_CHECK_TTL_SEC = 3600
UPDATE_CHECK_FAIL_TTL_SEC = 300
UPDATE_CHECK_TIMEOUT_SEC = 4
KRW_PER_USD = 1400  # 비용 표시용 환율 (추정치)
MIN_CHARS_PER_PAGE = 30  # 이보다 글자가 적으면 스캔(이미지) PDF로 본다
MAX_CACHE_ENTRIES = 30

RECORD_KINDS = ["통원", "입원", "진단서", "영상·검사", "기타"]

_VERSION_RE = re.compile(r"^[vV]?(\d+)\.(\d+)\.(\d+)$")


def parse_version(tag: str) -> tuple[int, int, int] | None:
    """'v2.1.0' 또는 '2.1.0' 형식의 버전 문자열을 숫자 튜플로 변환한다."""
    m = _VERSION_RE.match((tag or "").strip())
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def is_newer_version(latest_tag: str, current_version: str = APP_VERSION) -> bool:
    """latest_tag가 current_version보다 최신 버전인지 숫자 기준으로 비교한다."""
    latest = parse_version(latest_tag)
    current = parse_version(current_version)
    if latest is None or current is None:
        return False
    return latest > current


def fetch_latest_release() -> tuple[str, str] | None:
    """GitHub 최신 릴리즈의 (tag_name, release_url)을 조회한다. 실패 시 None."""
    req = urllib.request.Request(
        LATEST_RELEASE_API_URL,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": llm.USER_AGENT,
        },
        method="GET",
    )
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=UPDATE_CHECK_TIMEOUT_SEC, context=ctx) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
        return None
    tag = str(data.get("tag_name") or "").strip()
    if not tag or parse_version(tag) is None:
        return None
    html_url = str(data.get("html_url") or "").strip()
    if not html_url.startswith(RELEASES_PAGE_URL):
        html_url = RELEASES_PAGE_URL
    return tag, html_url


def guess_kind(filename: str) -> str:
    for word, kind in [
        ("입원", "입원"),
        ("통원", "통원"),
        ("외래", "통원"),
        ("진단", "진단서"),
        ("영상", "영상·검사"),
        ("검사", "영상·검사"),
    ]:
        if word in filename:
            return kind
    return "통원"


def read_pdf_pages(data: bytes) -> list[str]:
    """PDF 바이트에서 쪽별 텍스트 목록을 추출한다."""
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    return [(page.extract_text() or "").strip() for page in reader.pages]


def format_pdf_pages(name: str, kind: str, page_texts: list[str]) -> tuple[str, list[int]]:
    """쪽 표시를 붙인 텍스트와, 글자가 거의 없는(스캔 의심) 쪽 번호 목록을 돌려준다."""
    chunks, empty_pages = [], []
    for i, text in enumerate(page_texts, 1):
        if len(text) < MIN_CHARS_PER_PAGE:
            empty_pages.append(i)
        chunks.append(f"=== [{kind}] {name} p.{i} ===\n{text}")
    return "\n\n".join(chunks), empty_pages


def make_request_id(model_id: str, mode: str, records: str, memo: str) -> str:
    return hashlib.sha256("\x00".join([model_id, mode, records, memo]).encode("utf-8")).hexdigest()


def _parse_iso_date(val: str | None) -> date | None:
    if not val:
        return None
    try:
        return date.fromisoformat(val)
    except ValueError:
        return None


class AppState:
    def __init__(self, app_dir: Path = APP_DIR):
        self.app_dir = app_dir
        self.token = secrets.token_hex(24)
        self.page_cache: OrderedDict[str, list[str]] = OrderedDict()
        self.result_cache: OrderedDict[str, dict] = OrderedDict()
        self.cache_lock = threading.Lock()
        self.gen_lock = threading.Lock()
        self.update_cache: tuple[float, dict] | None = None
        self.update_lock = threading.Lock()

    def put_pages(self, file_id: str, pages: list[str]) -> None:
        with self.cache_lock:
            self.page_cache[file_id] = pages
            self.page_cache.move_to_end(file_id)
            while len(self.page_cache) > MAX_CACHE_ENTRIES:
                self.page_cache.popitem(last=False)

    def get_pages(self, file_id: str) -> list[str] | None:
        with self.cache_lock:
            pages = self.page_cache.get(file_id)
            if pages is not None:
                self.page_cache.move_to_end(file_id)
            return pages

    def put_result(self, req_id: str, result: dict) -> None:
        with self.cache_lock:
            self.result_cache[req_id] = result
            self.result_cache.move_to_end(req_id)
            while len(self.result_cache) > MAX_CACHE_ENTRIES:
                self.result_cache.popitem(last=False)

    def get_result(self, req_id: str) -> dict | None:
        with self.cache_lock:
            res = self.result_cache.get(req_id)
            if res is not None:
                self.result_cache.move_to_end(req_id)
            return res

    def check_update(self) -> dict:
        with self.update_lock:
            now = time.monotonic()
            if self.update_cache is not None and now < self.update_cache[0]:
                return self.update_cache[1]

            try:
                latest = fetch_latest_release()
            except Exception:
                latest = None

            if latest is None:
                payload = {
                    "currentVersion": APP_VERSION,
                    "updateAvailable": False,
                    "latestVersion": None,
                    "releaseUrl": RELEASES_PAGE_URL,
                }
                self.update_cache = (now + UPDATE_CHECK_FAIL_TTL_SEC, payload)
                return payload

            tag, html_url = latest
            payload = {
                "currentVersion": APP_VERSION,
                "updateAvailable": is_newer_version(tag, APP_VERSION),
                "latestVersion": tag,
                "releaseUrl": html_url,
            }
            self.update_cache = (now + UPDATE_CHECK_TTL_SEC, payload)
            return payload


class AppServer(ThreadingHTTPServer):
    def __init__(self, server_address: tuple[str, int], state: AppState | None = None):
        self.state = state or AppState()
        super().__init__(server_address, AppHandler)


class AppHandler(BaseHTTPRequestHandler):
    server: AppServer

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        # 로컬 앱 실행 창이 지저분해지지 않도록 일반 요청 로그는 출력하지 않는다.
        return

    def _send_json(self, status: int, data: dict) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_bytes(self, status: int, content_type: str, raw: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _check_token(self) -> bool:
        got = self.headers.get("X-App-Token", "")
        if not secrets.compare_digest(got, self.server.state.token):
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "권한이 없는 요청입니다. 화면을 새로고침해 주세요."})
            return False
        return True

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path == "/":
            html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
            html = html.replace("__APP_TOKEN__", self.server.state.token)
            self._send_bytes(HTTPStatus.OK, "text/html; charset=utf-8", html.encode("utf-8"))
            return
        if path == "/styles.css":
            self._send_bytes(HTTPStatus.OK, "text/css; charset=utf-8", (STATIC_DIR / "styles.css").read_bytes())
            return
        if path == "/app.js":
            self._send_bytes(
                HTTPStatus.OK, "application/javascript; charset=utf-8", (STATIC_DIR / "app.js").read_bytes()
            )
            return
        if path == "/api/config":
            if not self._check_token():
                return
            providers_out = {}
            for pid, pinfo in llm.PROVIDERS.items():
                saved_key, notice = keystore.load(pid, pinfo, self.server.state.app_dir)
                providers_out[pid] = {
                    "name": pinfo["name"],
                    "prefix": pinfo["prefix"],
                    "savedKey": saved_key,
                    "notice": notice,
                }
            models_out = [
                {
                    "label": label,
                    "id": m["id"],
                    "provider": m["provider"],
                    "paidOnly": bool(m.get("paid_only")),
                }
                for label, m in llm.MODELS.items()
            ]
            weeks_out = [
                {"weeks": w, "relief": prompts.PHASE_WEEKS[w][0], "rehab": prompts.PHASE_WEEKS[w][1]}
                for w in prompts.WEEK_OPTIONS
            ]
            self._send_json(
                HTTPStatus.OK,
                {
                    "version": APP_VERSION,
                    "models": models_out,
                    "providers": providers_out,
                    "recordKinds": RECORD_KINDS,
                    "modes": prompts.MODES,
                    "weekOptions": weeks_out,
                    "template": prompts.TEMPLATE,
                    "krwPerUsd": KRW_PER_USD,
                },
            )
            return
        if path == "/api/update-check":
            if not self._check_token():
                return
            self._send_json(HTTPStatus.OK, self.server.state.check_update())
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "찾을 수 없는 경로입니다."})

    def do_POST(self) -> None:
        if not self._check_token():
            return
        path = self.path.split("?", 1)[0]
        try:
            body = self._read_json()
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "잘못된 요청 형식입니다."})
            return

        if path == "/api/key/save":
            self._handle_key_save(body)
        elif path == "/api/key/delete":
            self._handle_key_delete(body)
        elif path == "/api/pdf/extract":
            self._handle_pdf_extract(body)
        elif path == "/api/plan/render":
            self._handle_plan_render(body)
        elif path == "/api/generate":
            self._handle_generate(body)
        else:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "찾을 수 없는 경로입니다."})

    def _handle_key_save(self, body: dict) -> None:
        pid = str(body.get("providerId", ""))
        key = str(body.get("key", "")).strip()
        provider = llm.PROVIDERS.get(pid)
        if not provider or not key:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "저장할 키 정보가 올바르지 않습니다."})
            return
        err, _ = llm.check_key(provider, key)
        if err:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": err})
            return
        try:
            keystore.save(pid, key)
        except keystore.KeyStoreError as e:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
            return
        self._send_json(HTTPStatus.OK, {"message": "Windows 자격 증명 관리자에 암호화해 저장했습니다."})

    def _handle_key_delete(self, body: dict) -> None:
        pid = str(body.get("providerId", ""))
        if pid in llm.PROVIDERS:
            keystore.delete(pid)
        self._send_json(HTTPStatus.OK, {"ok": True})

    def _handle_pdf_extract(self, body: dict) -> None:
        files = body.get("files") or []
        texts: list[str] = []
        files_meta: list[dict] = []
        scanned_parts: list[str] = []

        for item in files:
            fid = str(item.get("id", ""))
            name = str(item.get("name", "문서.pdf"))
            kind = str(item.get("kind", "통원"))
            if kind not in RECORD_KINDS:
                kind = "통원"

            pages = self.server.state.get_pages(fid)
            if pages is None:
                b64 = item.get("dataBase64")
                if not b64:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"{name}: 파일 데이터를 다시 올려 주세요."})
                    return
                try:
                    raw_pdf = base64.b64decode(b64)
                    pages = read_pdf_pages(raw_pdf)
                except Exception as e:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"{name}: PDF를 읽지 못했습니다 ({e})"})
                    return
                self.server.state.put_pages(fid, pages)

            text, empty_pages = format_pdf_pages(name, kind, pages)
            texts.append(text)
            files_meta.append({"id": fid, "name": name, "kind": kind, "pageCount": len(pages), "emptyPages": empty_pages})
            if empty_pages:
                scanned_parts.append(f"{name} p.{','.join(map(str, empty_pages))}")

        self._send_json(
            HTTPStatus.OK,
            {
                "records": "\n\n".join(texts),
                "files": files_meta,
                "scannedSummary": ", ".join(scanned_parts),
            },
        )

    def _handle_plan_render(self, body: dict) -> None:
        draft = str(body.get("draft", ""))
        manual_acc = _parse_iso_date(body.get("manualAccident"))
        ai_acc = _parse_iso_date(body.get("aiAccident"))
        weeks = int(body.get("weeks", 4))
        if weeks not in prompts.WEEK_OPTIONS:
            weeks = prompts.WEEK_OPTIONS[0]

        manual_start, manual_end = None, None
        if manual_acc:
            ms, me = prompts.TreatmentPlan(manual_acc, weeks).dates()
            manual_start, manual_end = f"{ms:%Y.%m.%d}", f"{me:%Y.%m.%d}"

        accident = manual_acc or ai_acc
        plan = prompts.TreatmentPlan(accident, weeks) if accident else None
        final_draft = prompts.enforce_template(draft, plan) if draft else ""
        submit_text = prompts.strip_citations(final_draft) if final_draft else ""

        self._send_json(
            HTTPStatus.OK,
            {
                "finalDraft": final_draft,
                "submitText": submit_text,
                "manualStartDate": manual_start,
                "manualEndDate": manual_end,
            },
        )

    def _send_sse_event(self, payload: dict) -> bool:
        try:
            data = f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
            self.wfile.write(data)
            self.wfile.flush()
            return True
        except (BrokenPipeError, ConnectionResetError, OSError):
            return False

    def _handle_generate(self, body: dict) -> None:
        model_label = str(body.get("modelLabel", ""))
        api_key = str(body.get("apiKey", "")).strip()
        mode = str(body.get("mode", ""))
        records = str(body.get("records", ""))
        memo = str(body.get("memo", ""))
        force = bool(body.get("force", False))

        model = llm.MODELS.get(model_label)
        if not model or mode not in prompts.MODES or not records.strip():
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "모델·작성 방식·진료기록을 확인해 주세요."})
            return

        provider = llm.PROVIDERS[model["provider"]]
        key_err, _ = llm.check_key(provider, api_key)
        if not api_key or key_err:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": key_err or "API 키를 입력해 주세요."})
            return

        if not self.server.state.gen_lock.acquire(blocking=False):
            self._send_json(HTTPStatus.CONFLICT, {"error": "이미 초안을 작성 중입니다. 잠시만 기다려 주세요."})
            return

        try:
            req_id = make_request_id(model["id"], mode, records, memo)
            cached = None if force else self.server.state.get_result(req_id)

            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()

            if cached is not None:
                self._send_sse_event({"type": "done", "result": cached | {"reused": True}})
                return

            try:
                res = llm.generate(
                    model,
                    api_key,
                    prompts.build_system_prompt(mode),
                    prompts.build_user_message(records, memo),
                    lambda chunk: self._send_sse_event({"type": "chunk", "text": chunk}),
                )
            except llm.LLMError as e:
                self._send_sse_event({"type": "error", "error": str(e)})
                return

            draft, review = prompts.split_output(res.text)
            ai_accident, ai_evidence = prompts.parse_accident(res.text)
            result = {
                "requestId": req_id,
                "draft": draft,
                "aiAccident": ai_accident.isoformat() if ai_accident else None,
                "aiEvidence": ai_evidence,
                "review": review,
                "truncated": res.truncated,
                "inputTokens": res.input_tokens,
                "outputTokens": res.output_tokens,
                "cost": llm.cost_usd(model, res.input_tokens, res.output_tokens),
                "model": model_label,
                "mode": mode,
                "provider": model["provider"],
                "paidOnly": bool(model.get("paid_only")),
            }
            self.server.state.put_result(req_id, result)
            self._send_sse_event({"type": "done", "result": result | {"reused": False}})
        finally:
            self.server.state.gen_lock.release()


def main() -> None:
    parser = argparse.ArgumentParser(description="8주 초과 치료 소견서 보조 로컬 웹 서버")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    url = f"http://localhost:{args.port}"
    server = AppServer((HOST, args.port))
    print(f"앱이 실행되었습니다: {url}")
    print("종료하려면 이 창을 닫거나 Ctrl+C를 누르세요.")
    if not args.no_browser:
        threading.Timer(0.3, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
