@echo off
REM orionwarden hook launcher (Windows).
REM Usage: run-hook.cmd PreToolUse
REM 优先用 ORIONWARDEN_PYTHON；否则 py -3 / python / 常见安装路径；找不到就静默退出 0。
setlocal
set "HOOK=%~dp0orionwarden_hook.py"
if not exist "%HOOK%" exit /b 0

if defined ORIONWARDEN_PYTHON goto run_custom
where py >nul 2>nul
if errorlevel 1 goto try_python
py -3 -X utf8 -S "%HOOK%" --event "%~1"
exit /b %ERRORLEVEL%

:try_python
where python >nul 2>nul
if errorlevel 1 goto try_paths
python -X utf8 -S "%HOOK%" --event "%~1"
exit /b %ERRORLEVEL%

:try_paths
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" (
  "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" -X utf8 -S "%HOOK%" --event "%~1"
  exit /b %ERRORLEVEL%
)
if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" (
  "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" -X utf8 -S "%HOOK%" --event "%~1"
  exit /b %ERRORLEVEL%
)
exit /b 0

:run_custom
"%ORIONWARDEN_PYTHON%" -X utf8 -S "%HOOK%" --event "%~1"
exit /b %ERRORLEVEL%
