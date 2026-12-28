@echo off
rem Botyard UI Common - offline preview launcher (Windows).
rem Opens preview.html directly via file://. No server, no build, no network required.
setlocal
set "PREVIEW_HTML=%~dp0preview.html"
if not exist "%PREVIEW_HTML%" (
  echo [ERROR] preview.html not found: %PREVIEW_HTML%
  pause
  exit /b 1
)
start "" "%PREVIEW_HTML%"
endlocal
