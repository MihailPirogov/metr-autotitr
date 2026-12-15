@echo off
rem Перераспознать титры. Примеры:
rem   pereraspoznat.bat "\\server\share\Новости\10.12.2026"        - папка целиком
rem   pereraspoznat.bat "\\server\share\Новости\10.12.2026\сюжет.mp4" - один файл
rem   pereraspoznat.bat --since 11.12.2026                          - всё, что сделано с даты
rem   pereraspoznat.bat --all                                       - весь архив
rem   pereraspoznat.bat --terms                                     - по новым словам словаря
rem   pereraspoznat.bat --list                                      - показать очередь
chcp 65001 >nul
cd /d "%~dp0"
if exist "venv\Scripts\python.exe" (
  "venv\Scripts\python.exe" "backlog.py" --redo %*
) else (
  python "backlog.py" --redo %*
)
pause
