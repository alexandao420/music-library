@echo off
cd /d "%~dp0"
python -c "import pygame, rapidfuzz, mutagen, requests" >nul 2>nul
if errorlevel 1 (
    echo O musiclib ainda nao foi instalado neste computador.
    echo De duplo clique em Instalar.bat e depois abra este arquivo de novo.
    echo.
    pause
    exit /b 1
)
start "" pythonw -m musiclib.gui
