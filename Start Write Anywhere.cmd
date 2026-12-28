@echo off
cd /d "%~dp0"
if not exist ".venv\Lib\site-packages\transcribe_cpp_native" (
  echo Setting up Write Anywhere, this happens once...
  py -3 -m venv .venv || goto :failed
  ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt || goto :failed
)
start "" ".venv\Scripts\pythonw.exe" "%~dp0write_anywhere.py"
exit /b 0
:failed
echo Setup failed. The messages above say why.
pause
exit /b 1
