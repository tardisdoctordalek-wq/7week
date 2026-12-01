@echo off
chcp 65001 > nul
cd /d "%~dp0"

rem 이미 앱이 켜져 있으면 새로 켜지 않고 브라우저만 연다 (중복 실행 방지)
netstat -ano | findstr ":8501" | findstr "LISTENING" > nul
if not errorlevel 1 (
  echo 앱이 이미 켜져 있습니다. 브라우저 창을 엽니다.
  start "" http://localhost:8501
  timeout /t 3 > nul
  exit /b 0
)

where python > nul 2> nul
if errorlevel 1 (
  echo 파이썬이 설치되어 있지 않습니다. README의 설치 방법을 확인해 주세요.
  pause
  exit /b 1
)

rem 이전 버전에서 앱 폴더 안에 생긴 무거운 .venv 폴더가 있으면 정리한다
if exist ".venv" (
  echo 이전 버전의 부품 폴더^(.venv^)를 정리하고 있습니다...
  rmdir /s /q ".venv"
)

rem 앱 폴더에는 파일을 만들지 않고 Windows 로컬 앱 데이터 폴더에 경량 환경을 둔다
set "APP_DATA_DIR=%LOCALAPPDATA%\7week-sogyeonseo"
if "%LOCALAPPDATA%"=="" set "APP_DATA_DIR=%USERPROFILE%\.7week-sogyeonseo"
set "VENV_DIR=%APP_DATA_DIR%\venv"
set "VENV_PY=%VENV_DIR%\Scripts\python.exe"

if not exist "%VENV_PY%" (
  echo 처음 실행: 가벼운 실행 환경을 준비합니다...
  if not exist "%APP_DATA_DIR%" mkdir "%APP_DATA_DIR%"
  python -m venv "%VENV_DIR%"
  if errorlevel 1 (
    echo 실행 환경 준비에 실패했습니다.
    pause
    exit /b 1
  )
)

rem requirements.txt가 바뀌었을 때만 부품을 설치한다
"%VENV_PY%" -c "import hashlib, pathlib, sys; req = hashlib.sha256(pathlib.Path('requirements.txt').read_bytes()).hexdigest(); h = pathlib.Path(sys.argv[1]); sys.exit(0 if h.exists() and h.read_text().strip() == req else 1)" "%APP_DATA_DIR%\req.hash"
if errorlevel 1 (
  echo 필요한 부품을 설치합니다 ^(수 초 내에 완료됩니다^)...
  "%VENV_PY%" -m pip install -q --disable-pip-version-check -r requirements.txt
  if errorlevel 1 (
    echo 부품 설치에 실패했습니다. 인터넷 연결을 확인해 주세요.
    pause
    exit /b 1
  )
  "%VENV_PY%" -c "import hashlib, pathlib, sys; pathlib.Path(sys.argv[1]).write_text(hashlib.sha256(pathlib.Path('requirements.txt').read_bytes()).hexdigest())" "%APP_DATA_DIR%\req.hash"
)

"%VENV_PY%" app.py
pause
