@echo off
chcp 65001 >nul
title Automatizacion Hidrologica - Delimitacion de cuencas
color 0A
cd /d "%~dp0"

rem Lanzador interactivo: el punto de captacion es OPCIONAL.
rem Si faltan librerias (pysheds, geopandas, etc.), el lanzador
rem ofrece instalarlas automaticamente la primera vez.
rem Deja este .bat junto a lanzador_interactivo.py,
rem Motor_hydrologico.py y requirements.txt.

where python >nul 2>nul
if %errorlevel%==0 (
    python "%~dp0lanzador_interactivo.py" %*
    goto fin
)

where py >nul 2>nul
if %errorlevel%==0 (
    py "%~dp0lanzador_interactivo.py" %*
    goto fin
)

echo ==============================================================
echo   NO SE ENCONTRO PYTHON EN ESTE COMPUTADOR
echo ==============================================================
echo.
echo   Este programa necesita Python para funcionar.
echo   1. Descargalo gratis desde https://www.python.org/downloads/
echo   2. Al instalarlo, marca la casilla "Add python.exe to PATH".
echo   3. Vuelve a hacer doble clic en este archivo.
echo.
echo   Las librerias que falten se instalan solas la primera vez.
echo.

:fin
echo.
pause
