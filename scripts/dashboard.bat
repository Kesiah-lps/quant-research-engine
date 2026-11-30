@echo off
REM Lance le dashboard sur http://127.0.0.1:8501 (accessible uniquement depuis ce PC)
chcp 65001 >nul
cd /d "%~dp0\.."
call .venv\Scripts\activate.bat
set PYTHONIOENCODING=utf-8
python -m qre.cli dashboard
