@echo off
title Zerar dados de teste - DM Cell Tech Lab
cd /d "%~dp0"
call "%~dp0preparar.bat"
if errorlevel 1 goto fim
".venv\Scripts\python.exe" app.py --zerar
:fim
pause
