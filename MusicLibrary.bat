@echo off
cd /d "%~dp0"
set "PYW="
set "PY="
if exist ".venv\Scripts\pythonw.exe" (
    set "PYW=.venv\Scripts\pythonw.exe"
    set "PY=.venv\Scripts\python.exe"
) else (
    set "PYW=pythonw"
    set "PY=python"
)
"%PY%" -c "import pygame, rapidfuzz, mutagen, requests" >nul 2>nul
if errorlevel 1 (
    echo O musiclib ainda nao foi instalado neste computador.
    echo De duplo clique em Instalar.bat e depois abra este arquivo de novo.
    echo.
    pause
    exit /b 1
)
start "" "%PYW%" -m musiclib.gui
