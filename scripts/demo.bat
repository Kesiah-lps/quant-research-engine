@echo off
REM Charge des donnees SYNTHETIQUES dans une base SEPAREE (data\demo.db) puis ouvre le dashboard.
REM Votre base reelle (data\qre.db) n'est pas touchee.
chcp 65001 >nul
cd /d "%~dp0\.."
call .venv\Scripts\activate.bat
set PYTHONIOENCODING=utf-8
set QRE_DB_PATH=data/demo.db
if not exist data\demo.db python -m qre.cli demo
python -m qre.cli dashboard
