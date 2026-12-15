# METR AutoTitr — автоматические титры для телеканала

**METR AutoTitr 2.0** — готовая система автоматических русских титров для телеканала: распознавание речи на видеокарте, вычитка языковой моделью DeepSeek с региональным словарём имён и названий, проверка титров людьми в программе **«Отсмотр титров»** и показ титров в эфире модулем для титровальной системы **SoftLab FDOnAir**. Сделано в ГАУК «МЭТР» (Йошкар-Ола). В декабре 2026 года по этой системе титры получили **7 093 видео** архива телеканала.

> **English summary** is at the bottom of this page.

![Программа «Отсмотр титров»](docs/img/reviewer.png)

## Состав

| Часть | Что делает |
|---|---|
| **«На титр»** (`pipeline/autotitr.py`) | Видео кладут в сетевую папку — рядом в `Готово\` появляются `<имя>.srt` и копия ролика со вшитыми титрами `<имя>_титры.mp4`. Оригинал не меняется. |
| **Архив** (`pipeline/backlog.py`) | Фоновый обработчик: обходит архивные папки и кладёт рядом с каждым видео `<имя>.metrsrt` (обычный SRT со своим расширением), затем следит за новыми файлами. Ничего не рендерит и не перемещает. |
| **Окно статуса** (`pipeline/backlog_gui.py`) | Сколько видео и сколько готово, что делается сейчас, работа DeepSeek, скорость и оценка времени, «Сегодня обработано», кнопки «Остановить», «Запустить обработчик», «Перераспознать…». |
| **Отсмотр титров** (`reviewer/`) | Настольная программа для редакторов: библиотека, плеер с титрами, редактор реплик, отметки «отсмотрено», блокировки и резервные копии на общем ресурсе. Один файл `MetrReview.exe` — в [Releases](../../releases). |
| **Эфирный модуль SoftLab** (`softlab-module/`) | Скрипт группы «Титры для слепых» для FDOnAir: читает `.metrsrt` рядом с роликом и показывает реплики в эфире одной строкой на плашке рядом с часами. |

## Результаты

| | 14.12.2026 | 15.12.2026 |
|---|---|---|
| Видео в очереди архива | 7 598 | 7 641 |
| Готово с титрами | 7 052 | **7 093** |
| Без речи | 317 | 319 |
| Не русская речь | 228 | 228 |
| Исключено по папкам (передачи на марийском языке) | 1 445 | 1 458 |

- **Скорость распознавания:** в среднем ×23,7 к реальному времени на одной NVIDIA RTX A4000 (по журналам архивного обработчика: 1 076 ч звука за 45,4 ч работы распознавания, 11–15.12.2026).
- **Качество:** доля ошибочных слов (WER) без вычитки — 2,3 % на 4 тестовых роликах (822 слова эталона), последовательный режим large-v3.
- **Региональный словарь:** после его подключения заново обработаны 40 файлов за 14.12, текст изменился в 24 из них.

![Окно статуса](docs/img/status-window.png)

## Как это устроено

```mermaid
flowchart LR
    A["Видео<br/>«На титр» / архив"] --> B["ffmpeg<br/>звук 16 кГц"]
    B --> C["faster-whisper large-v3<br/>GPU, VAD"]
    C --> D["Фильтр галлюцинаций<br/>и дозаполнение пропусков"]
    D --> E{"Русская речь?"}
    E -- нет --> X["Пропуск<br/>(в список)"]
    E -- да --> F["Нарезка на титры<br/>≤ 75 символов"]
    F --> G["Вычитка DeepSeek<br/>+ региональный словарь<br/>+ таблица исправлений"]
    G --> H[".metrsrt рядом с видео<br/>или .srt + _титры.mp4"]
    H --> I["Отсмотр титров<br/>MetrReview.exe"]
    I --> J["Эфир: SoftLab FDOnAir<br/>плашка у часов"]
    K["config.ini"] -.-> A
    K -.-> G
```

Подробнее — [docs/ARCHITECTURE_RU.md](docs/ARCHITECTURE_RU.md).

Основные решения:

- **faster-whisper large-v3 на GPU.** «На титр» — последовательный режим с короткой подсказкой из словаря; архив — пакетный режим (быстрее), без подсказки. Режим архива переключается в `config.ini`.
- **Фильтр галлюцинаций** (`asr_fix.py`): отбрасываются типичные «досочинённые» фразы («Субтитры создавал DimaTorzok», «Продолжение следует»…), а участки, где VAD слышит речь, но слов нет, распознаются заново.
- **Определение нерусской речи** (`lang_check.py`): язык определяется Whisper, текст сверяется со словарём русских слов. Такие видео пропускаются, а не получают мусорные титры.
- **Вычитка DeepSeek** пачками реплик, ответ в JSON. Правка принимается, только если похожа на исходник. До и после вычитки применяется таблица исправлений регионального словаря.
- **Региональный словарь** — подключаемый набор файлов `pipeline/dictionaries/<регион>/`: список имён и названий, подсказка для Whisper и таблица исправлений. Пример — Марий Эл.
- **Лимит 75 символов на весь титр** (`settings.ini`), одна строка для эфирной плашки.
- **Расширение .metrsrt**: внутри обычный SRT, но плееры не подхватывают его сами — архивное видео не получает непроверенные титры «молча».
- **Защита правок людей** (`review_guard.py`): файл, который правил или отсмотрел редактор, конвейер больше не перезаписывает.
- **Замок GPU**: «На титр» и архив делят одну видеокарту, у «На титр» приоритет.

## Быстрый старт

Windows 10/11, Python 3.10+, видеокарта NVIDIA, ffmpeg, ключ DeepSeek API. Подробно: [docs/INSTALL_RU.md](docs/INSTALL_RU.md).

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
notepad pipeline\config.ini          # свои папки, ffmpeg, путь к файлу с ключом
pipeline\venv\Scripts\python.exe pipeline\autotitr.py --check-config
pipeline\venv\Scripts\pythonw.exe pipeline\backlog_gui.py
```

Все пути станции задаются в `pipeline/config.ini` ([образец с пояснениями](pipeline/config.example.ini)); переменные окружения прежних версий продолжают работать. Описание настроек — [docs/CONFIG_RU.md](docs/CONFIG_RU.md).

## Документация

- [Установка](docs/INSTALL_RU.md) и [системные требования](docs/SYSTEM_REQUIREMENTS_RU.md)
- [Настройки config.ini](docs/CONFIG_RU.md)
- [Руководство: окно статуса, «Отсмотр титров», эфирный модуль SoftLab](docs/USER_GUIDE_RU.md)
- [Региональный словарь: как вести и подключать](docs/GLOSSARY_RU.md)
- [Архитектура](docs/ARCHITECTURE_RU.md)
- [Вопросы и ответы](docs/FAQ_RU.md)
- [История изменений](CHANGELOG.md)

## Структура репозитория

```
install.ps1          установка конвейера
pipeline/            конвейер: autotitr.py, backlog.py, backlog_gui.py, redo_queue.py, config.py,
                     asr_fix.py, lang_check.py, review_guard.py, config.example.ini, settings.example.ini
pipeline/dictionaries/mari-el/   образец регионального словаря (terms.txt, prompt.txt, fixes.txt)
reviewer/            «Отсмотр титров»: app.py, core.py, review_guard.py, build.ps1, Инструкция.txt
softlab-module/      эфирный модуль SoftLab FDOnAir: скрипт, плашка, стили
tools/               get_ru_words.py — словарь для проверки языка
docs/                документация и скриншоты
```

`review_guard.py` в `pipeline/` и `reviewer/` должен быть одинаковым.

## Секреты и данные

В репозитории нет ключей, паролей, логов, состояния обработки, титров, видео и текстов сценариев. Ключ DeepSeek хранится только вне папки программы — путь к файлу задаётся в `config.ini`.

## Лицензия, внедрение и автор

Код распространяется по лицензии [MIT](LICENSE). © 2026 **Михаил Пирогов, PirogovLab** — [pirogovlab.ru](https://pirogovlab.ru).

**Коммерческое внедрение и поддержка.** PirogovLab выполняет платную установку и настройку METR AutoTitr на оборудовании телеканала, подключение к архиву и эфирной системе, составление регионального словаря, обучение редакторов и дальнейшую поддержку и доработку под задачи канала. Условия — по запросу через [pirogovlab.ru](https://pirogovlab.ru).

Заметка о проекте: [Автоматические титры для телеархива](https://pirogovlab.ru/blog/2026-12-14-metr-autotitr/).

---

## English summary

**METR AutoTitr 2.0** is an automatic Russian subtitling system for TV stations: a GPU pipeline, a desktop review app and an on-air module for the SoftLab FDOnAir titler.

- **Pipeline (`pipeline/`).** ffmpeg → faster-whisper **large-v3** on an NVIDIA GPU → hallucination filter and gap refill → Russian / non-Russian detection → cue splitting (≤ 75 chars per cue) → **DeepSeek** proofreading with a pluggable **regional dictionary** (names, a short Whisper prompt and a fix-up table; Mari El is included as a sample) → `.metrsrt` sidecar files in the archive, or `.srt` + burned-in MP4 for the “На титр” drop folder. All station paths live in `pipeline/config.ini`; `install.ps1` sets up the environment.
- **Reviewer (`reviewer/`).** Tkinter + libmpv, shipped as a single portable `MetrReview.exe`. Human edits are never overwritten by the pipeline.
- **On-air module (`softlab-module/`).** Shows the `.metrsrt` cues as a single-line subtitle on a plate next to the on-screen clock.
- **Numbers (15 Dec 2026).** 7 093 archive videos subtitled; recognition ≈ 23.7× real time on one RTX A4000; raw WER 2.3 % on 4 test clips.
- **License:** MIT. Commercial deployment, customisation and support by PirogovLab on request. Author: Mikhail Pirogov, PirogovLab — https://pirogovlab.ru
