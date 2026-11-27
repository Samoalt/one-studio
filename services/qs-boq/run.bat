@echo off
rem QS workbook: start the local app (Windows). Opens http://127.0.0.1:8091
cd /d "%~dp0"
where py >nul 2>nul && (set PY=py -3) || (set PY=python)
if not exist .venv (%PY% -m venv .venv)
call .venv\Scripts\activate.bat
python -m pip install -q --upgrade pip >nul
python -m pip install -q -r requirements.txt
if not exist .env (copy .env.example .env >nul & echo Created .env: put your OPENAI_API_KEY in it, then run this again.)
if "%JOBS_DIR%"=="" set JOBS_DIR=%CD%\data\jobs
if "%KNOWLEDGE_DIR%"=="" set KNOWLEDGE_DIR=%CD%\data\knowledge
if "%RATE_LIBRARY_DIR%"=="" set RATE_LIBRARY_DIR=%CD%\data\rate-library
if not exist "%JOBS_DIR%" mkdir "%JOBS_DIR%"
if not exist "%KNOWLEDGE_DIR%" mkdir "%KNOWLEDGE_DIR%"
if not exist "%RATE_LIBRARY_DIR%" mkdir "%RATE_LIBRARY_DIR%"
start "" http://127.0.0.1:8091
echo QS workbook on http://127.0.0.1:8091  (close this window to stop)
python -m uvicorn app.main:app --host 127.0.0.1 --port 8091
