@echo off
setlocal
rem Runs from wherever you stand; the folder you started in stays the agent's root.
set "JROOT=%~dp0.."
for %%I in ("%~dp0..") do set "JROOT=%%~fI"
if not exist "%JROOT%\jarvis_cat\cli\__main__.py" (
  echo jarvis launcher: jarvis_cat\cli not found under "%JROOT%"
  exit /b 1
)
set "PY=python"
if exist "%JROOT%\.venv\Scripts\python.exe" set "PY=%JROOT%\.venv\Scripts\python.exe"
set "PYTHONPATH=%JROOT%;%PYTHONPATH%"
"%PY%" -m jarvis_cat.cli %*
exit /b %ERRORLEVEL%
