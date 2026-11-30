@echo off
REM ============================================================
REM  QRE - Installation locale sous Windows (a lancer une fois)
REM  Prerequis : Python 3.10+ installe (cocher "Add python.exe to PATH")
REM ============================================================
chcp 65001 >nul
cd /d "%~dp0\.."

where py >nul 2>nul
if %errorlevel%==0 (set PY=py -3) else (set PY=python)

echo [1/5] Verification de Python...
%PY% --version || (echo Python introuvable. Installez-le depuis https://www.python.org/downloads/ & pause & exit /b 1)

if exist .venv (
  echo [2/5] Environnement virtuel deja present : conserve.
) else (
  echo [2/5] Creation de l'environnement virtuel .venv ...
  %PY% -m venv .venv || (echo Echec creation venv & pause & exit /b 1)
)

echo [3/5] Installation des dependances ...
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip >nul
python -m pip install -r requirements.txt || (echo Echec installation & pause & exit /b 1)
python -m pip install -e . --no-deps >nul

if not exist .env (
  echo [4/5] Creation du fichier .env a partir de .env.example ...
  copy .env.example .env >nul
) else (
  echo [4/5] .env deja present : conserve.
)

echo [5/5] Initialisation de la base et tests...
python -m qre.cli init
python -m pytest -q

echo.
echo Installation terminee.
echo  - Donnees de demo (base separee) : scripts\demo.bat
echo  - Collecte reelle               : scripts\collect.bat
echo  - Dashboard                     : scripts\dashboard.bat
pause
