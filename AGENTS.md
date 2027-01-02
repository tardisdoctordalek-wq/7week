# AGENTS.md — 7week (8주 초과 치료 필요성 소견서 작성 보조 앱)

이 저장소에서 작업할 때 아래 제약사항과 워크플로우를 따른다.
상세 이력은 [`docs/진행상황.md`](docs/진행상황.md), 아키텍처·배포 표준 패턴은 [`docs/개발_참조_가이드.md`](docs/개발_참조_가이드.md)를 참고한다.

## 핵심 제약사항
- **의존성·아키텍처**: `requirements.txt`는 `keyring`, `pypdf` 2개만 유지한다. 무거운 프레임워크·AI SDK 없이 Python 표준 라이브러리 HTTP 서버(`app.py`) + 표준 라이브러리 REST SSE(`llm.py`, 커스텀 `User-Agent` 필수) + 경량 `static/`(HTML/CSS/JS) 구조를 유지한다.
- **로컬 보안**: `127.0.0.1:8501` 전용 바인딩과 모든 `/api/*`의 `X-App-Token` 검증을 유지한다. API 키는 평문 파일로 저장하지 않고 Windows 자격 증명 관리자(`keystore.py`, 서비스명 `7week-sogyeonseo`)에만 저장한다(암호화 불가 환경에서도 평문 fallback 금지).
- **개인정보·과금 보호**: 자동 개인정보 마스킹 대신 전송 미리보기와 "개인정보 없음" 확인 체크를 유지한다. 요청 중 프론트엔드 입력 잠금, 서버 `gen_lock`(동시 요청 HTTP 409), 동일 입력 결과 캐시 재사용을 유지한다.
- **소견서 서식·7번 고정 문구**: `prompts.py`에서 작성 원칙 10번과 1~8번 전체 항목 제목을 명시하고, 출력 후 `enforce_template()`과 `TreatmentPlan`으로 서두(`OPENING`)·항목 제목·7번 고정 문구 및 날짜(사고일 1일째 기준 57일째 시작)를 강제 복원한다. 종합 소견은 넣지 않는다.
- **업데이트 알림**: `실행.bat`이나 서버 시작 시에는 확인하지 않고, 웹 화면 로딩 완료 후 비동기로 `/api/update-check`를 호출해 새 정식 릴리즈가 있을 때만 최상단 1줄 알림 배너로 표시한다.
- **Windows 실행 (`실행.bat`)**: 가상환경은 `%LOCALAPPDATA%\7week-sogyeonseo\venv`에 두고 포트 `:8501` 중복 실행을 방지한다. `실행.bat`은 UTF-8(BOM 없음) + `CRLF` 줄바꿈(`.gitattributes`의 `*.bat text eol=crlf`)을 유지한다.
- **PR·배포 흐름**: `main` 직접 push는 차단되므로 작업 브랜치 push → `gh pr create` → GitHub Actions(`ubuntu-latest`, `windows-latest`) `pytest tests` 통과 → `gh pr merge --squash --delete-branch` 순서로 반영한다. 배포 릴리즈 발행 시 `.github/workflows/release.yml`이 **`7week vX.Y.Z.zip`** 에셋을 자동 첨부한다.

## 플러그인 활용 규칙
- **설계·TDD·디버깅 (Superpowers)**: 기능 수정 전 핵심 제약(`requirements.txt` 2개 유지, `127.0.0.1` + `X-App-Token`, 평문 키 저장 금지)을 검토하고 계획을 세운다. `prompts.py`(기본 서식 고정·7번 항목 날짜 계산·고정 문구)·`llm.py`(SSE·단가 계산)·`app.py`(중복 과금 방지·캐시·업데이트 확인)·`keystore.py` 변경 시 `pytest tests`에 실패 테스트를 먼저 추가한 뒤 구현한다.
- **웹 UI 검증 (Chrome DevTools)**: `static/` 수정 후 `python app.py --no-browser`로 로컬 서버를 띄워 콘솔 에러 0건, 요청 중 입력 잠금, 전송 미리보기 및 "개인정보 없음" 체크, 사고일·기간 변경 시 즉시 재계산 동작을 확인한다.
- **API 스펙 확인 (Gemini API)**: `llm.py`의 Gemini REST SSE 호출·모델명·출력 상한(`GOOGLE_MAX_OUTPUT_TOKENS`)·토큰 집계 필드를 바꿀 때 최신 공식 스펙을 먼저 확인한다.
- *(해당 플러그인이 연결되지 않은 환경에서는 내장 `pytest`·브라우저 도구·공식 문서 조회로 동일한 검증 원칙을 따른다.)*
