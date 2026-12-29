@echo off
rem ==========================================================================
rem  build-gui offline preview launcher (Windows).
rem  Double-click: calls preview.ps1 in this folder, which first rebuilds the
rem  preview data bundle (webui/js/preview-bundle.js) from labels/config/
rem  pages/dialogs, then starts a local static server on 127.0.0.1
rem  (python -m http.server, free port from 8765) and opens preview.html.
rem  preview.html also works directly via file:// (no server needed) when the
rem  bundle is up to date. No network / backend / build required.
rem  Extra args are passed through, e.g. preview.bat -SelfTest or -Check.
rem ==========================================================================
setlocal
set "HERE=%~dp0"
if not exist "%HERE%preview.html" (
  echo [ERROR] preview.html not found: %HERE%preview.html
  pause
  exit /b 1
)

where powershell >nul 2>nul
if errorlevel 1 goto try_pwsh
powershell -NoProfile -ExecutionPolicy Bypass -File "%HERE%preview.ps1" %*
set "RC=%ERRORLEVEL%"
goto done

:try_pwsh
where pwsh >nul 2>nul
if errorlevel 1 goto no_powershell
pwsh -NoProfile -File "%HERE%preview.ps1" %*
set "RC=%ERRORLEVEL%"
goto done

:no_powershell
echo [ERROR] PowerShell 5.1+ is required to run preview.ps1
set "RC=1"
pause
goto end

:done
if not "%RC%"=="0" pause
:end
endlocal & exit /b %RC%
