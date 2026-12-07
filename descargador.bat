@echo off
chcp 65001 >nul
title Descargador de Videos
cd /d "%~dp0"

set "PY=venv\Scripts\python.exe"
if not exist "%PY%" (
    echo No se encontro venv\Scripts\python.exe
    echo Crea el entorno con:  python -m venv venv
    echo Y luego:              venv\Scripts\pip install -r requirements.txt
    pause
    exit /b 1
)

rem Si se pasa una URL como argumento (o se arrastra el enlace), descargar directo.
if not "%~1"=="" (
    "%PY%" -m vd download "%~1"
    pause
    exit /b
)

:menu
cls
echo ====================================
echo   DESCARGADOR DE VIDEOS
echo ====================================
echo.
echo   1. Descargar video/audio
echo   2. Descarga rapida (mejor calidad)
echo   3. Convertir video
echo   4. Comprobar herramientas
echo   5. Ver resoluciones disponibles
echo   6. Ver resoluciones en JSON
echo   7. Abrir interfaz web
echo   0. Salir
echo.
set /p op="Seleccione una opcion: "

if "%op%"=="1" goto download
if "%op%"=="2" goto quick
if "%op%"=="3" goto converter
if "%op%"=="4" goto check
if "%op%"=="5" goto formats
if "%op%"=="6" goto formatsjson
if "%op%"=="7" goto webui
if "%op%"=="0" exit
goto menu

:download
"%PY%" -m vd download
pause
goto menu

:quick
"%PY%" -m vd download -y
pause
goto menu

:converter
"%PY%" -m vd convert
pause
goto menu

:check
"%PY%" -m vd check
pause
goto menu

:formats
"%PY%" -m vd download --list-formats
pause
goto menu

:formatsjson
set /p url="URL del video: "
if not "%url%"=="" "%PY%" -m vd probe "%url%" --json
pause
goto menu

:webui
"%PY%" -m vd web
pause
goto menu
