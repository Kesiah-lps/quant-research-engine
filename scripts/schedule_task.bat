@echo off
REM Cree une tache planifiee Windows qui lance collect.bat chaque jour a 07:15 (heure locale).
REM Les donnees crypto journalieres Binance sont closes a 01:00 (heure de Paris en hiver).
REM Pour supprimer la tache : schtasks /Delete /TN "QRE Collecte quotidienne" /F
chcp 65001 >nul
set SCRIPT=%~dp0collect.bat
schtasks /Create /TN "QRE Collecte quotidienne" /TR "cmd /c \"\"%SCRIPT%\" >> \"%~dp0..\logs\collect.log\" 2>&1\"" /SC DAILY /ST 07:15 /F
if %errorlevel%==0 (echo Tache planifiee creee.) else (echo Echec : lancez ce script en tant qu'utilisateur courant.)
pause
