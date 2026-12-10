@echo off
setlocal
set "D=%~dp0.."
if exist "%D%\..\runtime\python\python.exe" (set "PY=%D%\..\runtime\python\python.exe") else (set "PY=python")
"%PY%" "%D%\hub\aio_hub.py" %*
