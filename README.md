# metr-autotitr — автоматические титры для телеархива

Конвейер автоматических русских титров для телеканала и программа **«Отсмотр титров»**, в которой люди проверяют и правят результат. Сделано в ГАУК «МЭТР» (Йошкар-Ола), в декабре 2026 года по этой системе получили титры **7 052 видео** архива.

> **English summary** is at the bottom of this page.

![Программа «Отсмотр титров»](docs/img/reviewer.png)

## Что это делает

1. **«На титр»** (`pipeline/autotitr.py`): кладёте видео в сетевую папку — через несколько минут рядом в `Готово\` лежат `<имя>.srt` и копия ролика со вшитыми титрами (`<имя>_титры.mp4`). Оригинал не меняется.
2. **Архив** (`pipeline/backlog.py`): обходит папки архива, для каждого видео без титров рядом кладёт `<имя>.metrsrt` (внутри обычный SRT), ничего не рендерит и не двигает. Потом следит за новыми файлами.
3. **Окно статуса** (`pipeline/backlog_gui.py`): сколько видео, сколько готово, идут ли запросы к DeepSeek, баланс, скорость и оценка времени, кнопки «Остановить», «Запустить обработчик», «Перераспознать…».
4. **Отсмотр титров** (`reviewer/`): настольная программа для людей. Список видео с титрами, плеер с титрами поверх картинки, редактор реплик, отметки «отсмотрено», блокировки на общем ресурсе, резервные копии. Всё собирается в один `MetrReview.exe` — он лежит в [Releases](../../releases).

## Результат (14.12.2026, один компьютер с RTX A4000)

| | |
|---|---|
| Видео в очереди архива | 7 598 |
| Готово | **7 052** |
| Без речи | 317 |
| Не русская речь | 228 |
| Исключено вручную (марийские передачи) | 1 445 |
| Ошибка | 1 |
| Распознавание | ≈ 20–24× быстрее реального времени (по логам: 1 072 ч звука за 45 ч работы GPU) |
| Вычитка DeepSeek | около 40 юаней на весь архив |

![Окно статуса](docs/img/status-window.png)

## Как это устроено

```
видео ──► ffmpeg (WAV 16 кГц) ──► faster-whisper large-v3 (GPU, пакетный режим, VAD)
                                      │  слова с таймкодами
                                      ▼
              фильтр галлюцинаций + дозаполнение «дыр» в речи (asr_fix.py)
                                      │
                      проверка языка (lang_check.py): русский / не русский
                                      │
                       нарезка на титры (≤ 75 символов, ≤ 2 строк, 1–7 с)
                                      │
                    вычитка DeepSeek (пунктуация, регистр, имена из словаря)
                                      │
            <видео>.metrsrt  (архив)   или   .srt + <видео>_титры.mp4  («На титр»)
```

Основные решения:

- **faster-whisper large-v3 на GPU.** В архиве — `BatchedInferencePipeline` (пакетный режим), в «На титр» — обычный. Звук режется ffmpeg’ом, речь отбирается VAD.
- **Без подсказки (initial_prompt) в пакетном режиме.** С подсказкой из словаря модель пропускала целые реплики. Словарь имён применяется на этапе вычитки DeepSeek.
- **Фильтр галлюцинаций** (`asr_fix.py`). Whisper в паузах «досочиняет» типичное: «Субтитры создавал DimaTorzok», «Продолжение следует», «Спасибо за просмотр». Такие предложения отбрасываются по шаблонам, плюс отсекаются сегменты с низкой уверенностью.
- **Перепроверка тишины.** Если VAD видит речь, а слов в ней нет (дыра ≥ 1,5 с), этот кусок распознаётся заново последовательным режимом и дописывается.
- **Определение марийской и другой нерусской речи** (`lang_check.py`). Язык определяется Whisper по трём 30-секундным окнам речи, а сам текст сверяется со словарём русских слов (доля найденных слов). Нерусские видео пропускаются, а не получают мусорные титры. Марийские передачи дополнительно исключаются по папкам (`backlog_exclude.txt`).
- **Вычитка DeepSeek.** Пачками по 40 реплик, ответ в JSON, температура 0,1. Правка принимается, только если она похожа на исходник (длина и `difflib` ≥ 0,6), иначе остаётся как было. Если у DeepSeek закончились деньги (402), архивный обработчик не пишет титры без вычитки, а встаёт на паузу и показывает сообщение в окне статуса; в «На титр» при отсутствии ключа вычитка просто пропускается.
- **Лимит 75 символов на весь титр** (обе строки вместе), настраивается в `settings.ini`, длинное делится по границам слов. Для показа титр длиннее 42 символов переносится на две примерно равные строки.
- **Расширение .metrsrt.** Внутри обычный SRT, но плееры (VLC, Windows и т. д.) его не подхватывают сами, поэтому архивное видео не получает титры «молча» и без проверки. Программа отсмотра понимает и `.metrsrt`, и `.srt`.
- **Замок GPU** (`autotitr.lock`, `msvcrt.locking`). «На титр» и архив делят видеокарту; у «На титр» приоритет, архив между файлами уступает очередь.
- **Атомарная запись и защита правок.** Титры пишутся во временный файл и переименовываются. Файл, который правил или отсмотрел человек, конвейер больше не перезаписывает, даже при «Перераспознать» (`review_guard.py`).
- **Перераспознавание** (`pereraspoznat.bat`, `redo_queue.py`): после пополнения словаря можно заново сделать папку, файл, всё старше даты или только файлы, где встречаются нужные слова.

## «Отсмотр титров»

- Слева библиотека: поиск, фильтр по статусу и папке, «Следующий неотсмотренный», добавление своих папок. Статусы: ○ не отсмотрено, ◐ правки сохранены, ● отсмотрено / в работе.
- Плеер на libmpv, титры показываются в полосе под картинкой и сразу меняются при правке текста.
- Редактор реплики: разделить, объединить, вставить, удалить, сдвиг начала и конца по 0,1 с или «= позиция видео», поиск и замена по файлу, отмена и повтор, счётчик символов с подсветкой лимита.
- Горячие клавиши (F1 в программе): `Ctrl+Пробел` пауза, `Ctrl+Enter` «сохранить, отсмотрено, дальше», `Ctrl+K` разделить, `Ctrl+J` объединить, `Ctrl+Z / Ctrl+Y` и т. д.
- На общем ресурсе (`METR_REVIEW_DIR`): отметки статуса, блокировки «в работе у …» с пульсом (устаревают за 3 минуты), резервные копии исходных титров перед первой правкой, журнал действий. Если программа вылетела, правки остаются в локальном черновике.
- Один portable-файл: Python и libmpv внутри, на другом компьютере ничего ставить не нужно.

## Требования

**Конвейер** (Windows 10/11): Python 3.10+, видеокарта NVIDIA с ≥ 8 ГБ памяти (проверено на RTX A4000 16 ГБ), CUDA 12, [ffmpeg](https://ffmpeg.org/) (`AUTOTITR_FFMPEG` — путь к ffmpeg.exe, по умолчанию `C:\Program Files\FFmpeg\bin\ffmpeg.exe`), ключ [DeepSeek API](https://platform.deepseek.com/).

**Программа отсмотра**: Windows 10/11; для сборки — Python 3.13, libmpv, PyInstaller.

## Установка конвейера

```powershell
cd pipeline
python -m venv venv
venv\Scripts\pip install -r requirements.txt
python ..\tools\get_ru_words.py          # словарь для проверки языка (≈18 МБ)
copy settings.example.ini settings.ini
copy glossary.example.txt glossary.txt   # необязательно: имена и термины
copy backlog_exclude.example.txt backlog_exclude.txt   # необязательно: что пропускать
```

Модель large-v3 скачивается при первом запуске (или положите её в `pipeline\models\large-v3`).

**Ключ DeepSeek** хранится только вне репозитория. Берётся по порядку из: переменной окружения `DEEPSEEK_API_KEY`, файла `pipeline\.env` (строка `DEEPSEEK_API_KEY=...`), файла по пути из `DEEPSEEK_KEY_FILE` (по умолчанию `C:\deepseek\key.txt`), `~/.deepseek/config.toml`. `.env` и ключи в `.gitignore`.

Запуск:

```powershell
# «На титр»: опрашивает папку AUTOTITR_WATCH, обычно по задаче планировщика раз в несколько минут
venv\Scripts\python.exe autotitr.py
# архив: непрерывно, GPU делится с «На титр»
venv\Scripts\pythonw.exe backlog.py
# окно статуса
venv\Scripts\pythonw.exe backlog_gui.py
```

## Настройка

| Что | Где | Пример |
|---|---|---|
| Папка «На титр» (вход, результаты в `Готово\`) | `AUTOTITR_WATCH` | `\\server\share\На титр` |
| Архивные папки | `METR_ARCHIVE_ROOTS` | `Программы=\\server\share\Prog;Новости=D:\news` |
| ffmpeg / ffprobe | `AUTOTITR_FFMPEG`, `AUTOTITR_FFPROBE` | `C:\ffmpeg\bin\ffmpeg.exe` |
| Лимит символов в титре | `settings.ini`, `макс_символов_в_титре` | `75` |
| Словарь имён | `glossary.txt` рядом со скриптом и `словарь.txt` в папке «На титр» (объединяются) | по слову на строку |
| Исключения архива | `backlog_exclude.txt` | подстрока пути на строку |
| Общее хранилище отсмотра | `METR_REVIEW_DIR` (в обоих модулях) | `\\server\share\_titry_otsmotr` |
| Папки отсмотра по умолчанию | `METR_REVIEW_ROOTS` (через `;`) или кнопка «Добавить папку…» | |
| Где лежит `settings.ini` конвейера для отсмотра | `AUTOTITR_DIR` | `D:\autotitr` |
| Словарь для Ctrl+D | `METR_GLOSSARY` | путь к `словарь.txt` |

В коде в качестве значений по умолчанию остались примеры путей ГАУК «МЭТР» (`\\Video\H\...`) — это просто образцы, замените их своими переменными окружения.

## Сборка программы отсмотра

```powershell
cd reviewer
# положите рядом libmpv-2.dll и vulkan-1.dll (см. комментарий в build.ps1)
powershell -ExecutionPolicy Bypass -File build.ps1
```

Готовый `MetrReview.exe` (≈ 61 МБ) — в [Releases](../../releases). Его можно запускать прямо с сетевой папки или копировать на любой компьютер с Windows 10/11.

## Структура репозитория

```
pipeline/    конвейер: autotitr.py, backlog.py, backlog_gui.py, redo_queue.py,
             asr_fix.py, lang_check.py, review_guard.py, pereraspoznat.bat, примеры настроек
reviewer/    программа «Отсмотр титров»: app.py, core.py, review_guard.py, иконка, build.ps1, Инструкция.txt
tools/       get_ru_words.py — загрузка словаря
docs/img/    скриншоты
```

`review_guard.py` в `pipeline/` и `reviewer/` должен быть одинаковым: через него конвейер узнаёт, какие титры уже правили люди.

## Секреты и данные

В репозитории нет ключей, паролей, логов, состояния обработки, титров и видео. Всё это перечислено в `.gitignore`.

## Лицензия и автор

[MIT](LICENSE). © 2026 **Михаил Пирогов, PirogovLab** — [pirogovlab.ru](https://pirogovlab.ru). Заметка о проекте: [pirogovlab.ru/blog/](https://pirogovlab.ru/blog/).

---

## English summary

**metr-autotitr** is an automatic Russian subtitling pipeline for a TV archive plus a desktop review app.

- **Pipeline (`pipeline/`).** ffmpeg → faster-whisper **large-v3** on an NVIDIA GPU (batched inference, VAD) → hallucination filter (“Subtitles by DimaTorzok”, etc.) and re-check of silent gaps where VAD hears speech but no words came out → Russian / non-Russian detection (Whisper language windows + dictionary hit ratio) → cue splitting (≤ 75 chars per cue, ≤ 2 lines) → **DeepSeek** proofreading with a glossary of names → `.metrsrt` sidecar (plain SRT with a custom extension, so players do not pick it up silently). A separate “На титр” folder watcher also burns subtitles into a copy of the video. A GPU lock lets both jobs share one card; a status window shows progress, DeepSeek health/balance and ETA.
- **Reviewer app (`reviewer/`).** Tkinter + libmpv, packaged as a single portable `MetrReview.exe` (see Releases). Library with filters, live subtitle overlay, cue editor, hotkeys, atomic saves, central backups, per-file locks and statuses on a shared folder, and protection so the pipeline never overwrites human-edited files. The UI is in Russian.
- **Numbers.** 7 598 archive videos in the queue, 7 052 subtitled, 317 without speech, 228 non-Russian, 1 445 deliberately excluded (Mari-language programmes); recognition runs about 20–24× real time on one RTX A4000; DeepSeek proofreading of the whole archive cost roughly 40 CNY.
- **Setup.** Windows 10/11, Python 3.10+, CUDA 12 GPU, ffmpeg, DeepSeek API key kept **outside** the repo (`DEEPSEEK_API_KEY` or `DEEPSEEK_KEY_FILE`). Paths are configured through environment variables (`AUTOTITR_WATCH`, `METR_ARCHIVE_ROOTS`, `METR_REVIEW_DIR`, …); the bundled defaults are examples from the author’s network share.
- **License:** MIT. Author: Mikhail Pirogov, PirogovLab — https://pirogovlab.ru
