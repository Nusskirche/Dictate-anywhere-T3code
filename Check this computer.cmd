@echo off
cd /d "%~dp0"
set PYTHONDONTWRITEBYTECODE=1
".venv\Scripts\python.exe" -c "" >nul 2>&1 && (".venv\Scripts\python.exe" check.py 2>nul & goto :end)
py -3 -c "" >nul 2>&1 && (py -3 check.py & goto :end)
python -c "" >nul 2>&1 && (python check.py & goto :end)
echo PROBLEM Python was not found. Install the 64-bit version of Python 3.13.
:end
pause
