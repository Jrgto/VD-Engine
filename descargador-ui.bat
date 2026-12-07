@echo off
chcp 65001 >nul
title Descargador de Videos - Interfaz web
cd /d "%~dp0"

set "PY=venv\Scripts\python.exe"
if not exist "%PY%" (
    echo No se encontro venv\Scripts\python.exe
    echo Crea el entorno con:  python -m venv venv
    echo Y luego:              venv\Scripts\pip install -r requirements.txt
    pause
    exit /b 1
)

echo Iniciando la interfaz web local...
echo Se abrira el navegador automaticamente.
echo Pulsa Ctrl+C en esta ventana para detenerla.
echo.

"%PY%" -m vd web
pause
