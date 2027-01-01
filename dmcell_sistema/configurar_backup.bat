@echo off
title Backup - DM Cell Tech Lab
cd /d "%~dp0"
call "%~dp0preparar.bat"
if errorlevel 1 goto fim
".venv\Scripts\python.exe" backup.py --configurar
:fim
pause
