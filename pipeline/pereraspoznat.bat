@echo off
chcp 65001 >nul
rem Перераспознать титры (запускать из папки pipeline). Примеры:
rem   pereraspoznat.bat "\\Video\H\Новости\Сюжеты\10.12.2026"      - папка целиком
rem   pereraspoznat.bat "\\Video\H\Новости\Сюжеты\10.12.2026\вечер\Группа_Ильина_Габдулхаев.mp4"  - один файл
rem   pereraspoznat.bat --since 11.12.2026                          - всё, что старше этой даты (титры изменены до неё)
rem   pereraspoznat.bat --all                                       - весь архив
rem   pereraspoznat.bat --terms                                     - по словам из словаря
rem   pereraspoznat.bat --list                                      - показать, что будет перераспознано
"%~dp0venv\Scripts\python.exe" "%~dp0backlog.py" --redo %*
pause
