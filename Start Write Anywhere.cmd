@echo off
cd /d "%~dp0"
rem Set up on the first start, and again when the list of packages changes.
fc /b requirements.txt ".venv\installed.txt" >nul 2>&1 && goto :run
echo Setting up Write Anywhere. This takes a few minutes...
".venv\Scripts\python.exe" -c "" >nul 2>&1 && goto :packages
py -3 -m venv --clear .venv 2>nul || python -m venv --clear .venv || goto :nopython
:packages
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt || goto :failed
copy /y requirements.txt ".venv\installed.txt" >nul
:run
start "" ".venv\Scripts\pythonw.exe" "%~dp0write_anywhere.py"
exit /b 0
:nopython
echo.
echo Python was not found. Install the 64-bit version of Python 3.13 and try again.
pause
exit /b 1
:failed
echo.
echo Setup failed. The messages above say why. "Check this computer" may tell more.
pause
exit /b 1
