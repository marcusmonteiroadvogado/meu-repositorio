@echo off
rem Cria o ambiente virtual e instala as dependencias. So trabalha na primeira vez.
cd /d "%~dp0"
".venv\Scripts\python.exe" -c "import flask, waitress" >nul 2>nul
if not errorlevel 1 exit /b 0

rem Procura um Python completo (3.9+, com venv e pip). Alguns vem sem esses modulos.
set "TESTE=import sys, venv, ensurepip; sys.exit(sys.version_info < (3, 9))"
set "PY=py -3"
%PY% -c "%TESTE%" >nul 2>nul
if not errorlevel 1 goto criar
set "PY=python"
%PY% -c "%TESTE%" >nul 2>nul
if not errorlevel 1 goto criar
set PY="%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
%PY% -c "%TESTE%" >nul 2>nul
if not errorlevel 1 goto criar

echo Nao ha um Python completo neste computador.
choice /c SN /m "Instalar o Python agora (precisa de internet)"
if errorlevel 2 goto sempython
rem Limpa a lista de modulos herdada do PowerShell 7, que quebra o PowerShell do Windows.
set "PSModulePath="
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0instalar_python.ps1"
if errorlevel 1 goto sempython
set PY="%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
%PY% -c "%TESTE%" >nul 2>nul
if errorlevel 1 goto sempython

:criar
echo Preparando o sistema. So na primeira vez, precisa de internet...
%PY% -m venv --clear .venv
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto seminternet
exit /b 0

:sempython
echo Instale o Python em https://www.python.org/downloads/ marcando "Add python.exe to PATH".
echo Depois abra este arquivo de novo.
exit /b 1
:seminternet
echo Falha ao baixar as dependencias. Confira a internet e abra de novo.
exit /b 1
