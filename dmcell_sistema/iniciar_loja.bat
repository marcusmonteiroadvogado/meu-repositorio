@echo off
setlocal
title DM Cell Tech Lab
cd /d "%~dp0"
set "PYTHONUTF8=1"
call "%~dp0preparar.bat"
if errorlevel 1 goto erro
".venv\Scripts\python.exe" app.py --abrir
if errorlevel 1 goto erro
exit /b 0
:erro
echo.
echo O sistema parou ou nao conseguiu iniciar. Veja a mensagem acima.
pause
exit /b 1
