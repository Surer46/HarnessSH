@echo off
rem Harness de flujo autonomo (copia portatil). Codigo y datos: esta carpeta.
rem Uso: flujo.cmd [tablero|ejecutor|verificar|pruebas|empaquetar] [opciones]   (sin nada abre el tablero)
setlocal
set "FLUJO_DATOS=%~dp0."
set "PY=python"
where python >nul 2>nul || set "PY=py -3"
%PY% "%~dp0flujo.py" %*
