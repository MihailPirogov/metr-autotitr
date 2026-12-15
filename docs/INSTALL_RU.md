# Установка METR AutoTitr 2.0

## Системные требования

См. [SYSTEM_REQUIREMENTS_RU.md](SYSTEM_REQUIREMENTS_RU.md). Кратко: Windows 10/11, Python 3.10+, видеокарта NVIDIA (CUDA 12, от 8 ГБ памяти), ffmpeg, ключ DeepSeek API, доступ к сетевым папкам с видео.

## 1. Распакуйте пакет

Скачайте `METR-AutoTitr-2.0.0.zip` из [Releases](../../../releases) и распакуйте, например, в `D:\METR-AutoTitr`. Или склонируйте репозиторий.

## 2. Запустите установщик

```powershell
cd D:\METR-AutoTitr
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

Установщик:

1. проверяет версию Python и наличие видеокарты NVIDIA;
2. создаёт `pipeline\venv` и ставит зависимости из `pipeline\requirements.txt` (faster-whisper, CTranslate2, библиотеки CUDA);
3. создаёт `config.ini`, `settings.ini`, `glossary.txt`, `backlog_exclude.txt` из образцов, если их ещё нет;
4. скачивает словарь русских слов для проверки языка (`tools\get_ru_words.py`);
5. запускает проверку настроек.

Параметры: `-RegisterTasks` — создать задачи планировщика «На титр» (каждые 5 минут) и архивного обработчика (при входе в систему); `-SkipModels`; `-Python <путь>`.

Установка вручную, если установщик не подходит:

```powershell
cd pipeline
python -m venv venv
venv\Scripts\pip install -r requirements.txt
python ..\tools\get_ru_words.py
copy config.example.ini config.ini
copy settings.example.ini settings.ini
copy glossary.example.txt glossary.txt
copy backlog_exclude.example.txt backlog_exclude.txt
```

## 3. Настройте config.ini

Откройте `pipeline\config.ini` и укажите:

- `[папки] на_титр` — папка, куда кладут видео для режима «На титр»;
- `[папки] архив` — архивные папки в виде `Название=путь;Название=путь`;
- `[папки] отсмотр` — общая папка программы «Отсмотр титров»;
- `[программы] ffmpeg` — путь к `ffmpeg.exe`;
- `[deepseek] файл_ключа` — путь к файлу, в котором лежит только ключ API. Храните его вне папки программы.

Все параметры описаны в [CONFIG_RU.md](CONFIG_RU.md).

## 4. Проверьте

```powershell
pipeline\venv\Scripts\python.exe pipeline\autotitr.py --check-config
```

Команда показывает действующие настройки, доступность папок и ffmpeg, найден ли ключ (сам ключ не выводится) и сколько записей в словаре.

Модель large-v3 (около 3 ГБ) скачивается при первом запуске. Можно заранее положить её в `pipeline\models\large-v3`.

## 5. Запуск

| Что | Команда (из папки `pipeline`) |
|---|---|
| «На титр», один проход | `venv\Scripts\python.exe autotitr.py` |
| Архивный обработчик | `venv\Scripts\pythonw.exe backlog.py` |
| Окно статуса | `venv\Scripts\pythonw.exe backlog_gui.py` |
| Перераспознать | `pereraspoznat.bat --list` и другие параметры |

Чтобы «На титр» проверял папку регулярно, создайте задачу планировщика (установщик делает это с `-RegisterTasks`).

## 6. Программа «Отсмотр титров»

`MetrReview.exe` из Releases — один файл, установка не нужна. Положите рядом с ним (или в папку `pipeline\`) файл `config.ini`, чтобы программа знала папки с видео, общую папку отсмотра и словарь. Можно также задать переменные `METR_REVIEW_DIR`, `METR_REVIEW_ROOTS`, `METR_GLOSSARY` или добавить папки кнопкой «Добавить папку…».

## 7. Эфирный модуль SoftLab FDOnAir

См. раздел «Эфирный модуль SoftLab» в [USER_GUIDE_RU.md](USER_GUIDE_RU.md). Установку в эфирную систему выполняет инженер эфира телеканала.

## Обновление с версии 1.0

Версия 2.0 читает те же переменные окружения, что и 1.0 (`AUTOTITR_WATCH`, `METR_ARCHIVE_ROOTS`, `AUTOTITR_FFMPEG`, `DEEPSEEK_KEY_FILE`, `METR_REVIEW_DIR`), поэтому прежняя настройка продолжает работать. Перенесите пути в `config.ini`, если удобнее хранить их в файле. Формат титров и состояние обработки не изменились.
