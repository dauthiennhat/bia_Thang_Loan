@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Dang khoi dong Bi a Thang Loan (Multi-Shop & PWA)...
start "" http://127.0.0.1:8000
".venv\Scripts\python.exe" -m uvicorn backend.app:app --host 0.0.0.0 --port 8000
pause
