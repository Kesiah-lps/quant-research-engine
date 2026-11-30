@echo off
REM Routine quotidienne : collecte prix + FX, paper trading, sauvegarde, test de restauration.
REM Peut etre planifiee avec scripts\schedule_task.bat
chcp 65001 >nul
cd /d "%~dp0\.."
call .venv\Scripts\activate.bat
set PYTHONIOENCODING=utf-8
echo === %date% %time% : collecte ===
python -m qre.cli collect
echo === paper trading ===
python -m qre.cli paper
echo === sauvegarde ===
python -m qre.cli backup
python -m qre.cli restore-test >nul && echo Restauration testee : OK || echo ATTENTION : test de restauration en echec
python -m qre.cli status
