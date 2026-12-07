@echo off
title LLM-Konnect Unified DB Inspector (Read-Only)
set "PY=%~dp0backend\venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" "%~dp0scripts\db_inspector.py"
pause
