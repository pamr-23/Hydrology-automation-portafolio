@echo off
chcp 65001 >nul
title Automatizacion Hidrologica - Delimitacion de cuencas
color 0A
cd /d "%~dp0"

rem Lanzador interactivo: el punto de captacion es OPCIONAL.
rem Requiere Python con: pysheds geopandas rasterio shapely pyproj matplotlib
rem Deja este .bat junto a lanzador_interactivo.py y Motor_hydrologico.py.

where python >nul 2>nul
if %errorlevel%==0 (
    python "%~dp0lanzador_interactivo.py" %*
) else (
    py "%~dp0lanzador_interactivo.py" %*
)

echo.
pause
