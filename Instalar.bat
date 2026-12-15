@echo off
setlocal
cd /d "%~dp0"
title musiclib - instalacao
echo.
echo  ==========================================
echo    musiclib - instalacao inicial (.venv)
echo  ==========================================
echo  Isto cria um ambiente Python isolado (.venv) e instala o que o
echo  programa precisa. Pode demorar alguns minutos e precisa de internet.
echo.

rem --- 1. Python -------------------------------------------------------------
set "PY="
python --version >nul 2>nul && set "PY=python"
if not defined PY py -3 --version >nul 2>nul && set "PY=py -3"
if defined PY goto have_python

echo [1/4] Python nao foi encontrado.
where winget >nul 2>nul
if errorlevel 1 goto no_winget
echo       Instalando o Python com o winget...
winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
echo.
echo  Python instalado. FECHE esta janela e de duplo clique em Instalar.bat de novo
echo  (o Windows so enxerga o Python em uma janela nova).
goto end

:no_winget
echo       Instale o Python em https://www.python.org/downloads/
echo       Na primeira tela do instalador, MARQUE "Add python.exe to PATH".
echo       Depois de instalar, de duplo clique em Instalar.bat de novo.
goto end

:have_python
echo [1/4] Python encontrado:
%PY% --version

rem --- 2. Ambiente virtual (.venv) e dependencias ----------------------------
echo.
echo [2/4] Criando ambiente isolado (.venv) e instalando dependencias...
if not exist ".venv\Scripts\python.exe" (
    %PY% -m venv .venv
    if errorlevel 1 goto venv_failed
)
set "VENV_PY=.venv\Scripts\python.exe"
"%VENV_PY%" -m pip install --upgrade pip --quiet
"%VENV_PY%" -m pip install -e ".[art,presence]"
if errorlevel 1 goto pip_failed

rem --- 3. ffmpeg -------------------------------------------------------------
echo.
where ffmpeg >nul 2>nul
if not errorlevel 1 goto have_ffmpeg
echo [3/4] ffmpeg nao encontrado (precisa so para BAIXAR musicas).
where winget >nul 2>nul
if errorlevel 1 goto no_ffmpeg_winget
echo       Instalando o ffmpeg com o winget...
winget install -e --id Gyan.FFmpeg --accept-package-agreements --accept-source-agreements
echo       Se baixar musicas falhar com "ffmpeg", feche e abra o programa de novo.
goto ask_shortcut
:no_ffmpeg_winget
echo       Instale o ffmpeg depois (https://ffmpeg.org/download.html) se quiser baixar musicas.
goto ask_shortcut
:have_ffmpeg
echo [3/4] ffmpeg encontrado.

rem --- 4. atalho -------------------------------------------------------------
:ask_shortcut
echo.
set "ANS=s"
set /p "ANS=[4/4] Criar um atalho do musiclib na Area de Trabalho? (S/n) "
if /i "%ANS%"=="n" goto done
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\musiclib.lnk'); $s.TargetPath='%~dp0MusicLibrary.bat'; $s.WorkingDirectory='%~dp0'; $s.WindowStyle=7; $s.Save()"
if errorlevel 1 (echo       Nao foi possivel criar o atalho.) else (echo       Atalho "musiclib" criado na Area de Trabalho.)

:done
echo.
echo  ==========================================
echo    Pronto! Abra o programa com o atalho
echo    "musiclib" ou com MusicLibrary.bat
echo  ==========================================
goto end

:venv_failed
echo.
echo  Nao foi possivel criar o ambiente virtual (.venv). Confira sua instalacao do Python.
goto end

:pip_failed
echo.
echo  A instalacao das dependencias falhou. Confira a internet e tente de novo.
echo  Se continuar, copie as mensagens vermelhas acima e mande para quem te passou o programa.

:end
echo.
pause
endlocal
