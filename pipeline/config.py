# -*- coding: utf-8 -*-
r"""
config.py — настройки METR AutoTitr из файла config.ini (v2.0).

Порядок приоритета (от высшего к низшему):
  1. переменная окружения (AUTOTITR_WATCH, METR_ARCHIVE_ROOTS, AUTOTITR_FFMPEG, DEEPSEEK_KEY_FILE, METR_REVIEW_DIR, …);
  2. config.ini рядом с программой (или файл по пути из METR_AUTOTITR_CONFIG);
  3. значение по умолчанию, встроенное в программу.

Модуль ничего не создаёт и не пишет на диск. Если config.ini нет, всё работает на значениях по умолчанию.
Относительные пути считаются от папки программы (pipeline/).
"""
import configparser
import os
from pathlib import Path

BASE = Path(__file__).resolve().parent
CONFIG_FILE = Path(os.environ.get("METR_AUTOTITR_CONFIG") or (BASE / "config.ini"))

# Значения по умолчанию. Пути станций здесь не зашиты: пример для своей станции — в config.example.ini.
DEFAULTS = {
    ("папки", "на_титр"): str(BASE / "На титр"),
    ("папки", "архив"): "",
    ("папки", "исключения"): "backlog_exclude.txt",
    ("папки", "отсмотр"): "",
    ("программы", "ffmpeg"): r"C:\Program Files\FFmpeg\bin\ffmpeg.exe",
    ("программы", "ffprobe"): "",
    ("deepseek", "файл_ключа"): "",
    ("deepseek", "модель"): "deepseek-chat",
    ("deepseek", "адрес"): "https://api.deepseek.com/chat/completions",
    ("словарь", "регион"): "mari-el",
    ("словарь", "папка_региональных_словарей"): "dictionaries",
    ("словарь", "файлы"): "",
    ("словарь", "общий_словарь"): "",
    ("словарь", "подсказка_whisper"): "",
    ("словарь", "таблица_исправлений"): "",
    ("gpu", "устройство"): "cuda",
    ("gpu", "номер"): "0",
    ("gpu", "точность"): "float16",
    ("gpu", "модель"): "large-v3",
    ("gpu", "папка_модели"): "",
    ("архив", "режим_распознавания"): "пакетный",
    ("архив", "размер_пакета"): "16",
    ("архив", "расширение_титров"): ".metrsrt",
    ("архив", "выдержка_файла_с"): "300",
    ("архив", "период_обхода_с"): "120",
}

_cp = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=None)
_cp.optionxform = str
LOADED = None
if CONFIG_FILE.exists():
    try:
        _cp.read(CONFIG_FILE, encoding="utf-8-sig")
        LOADED = str(CONFIG_FILE)
    except Exception:
        LOADED = None


def get(section, option, default=None):
    """Значение из config.ini или значение по умолчанию (строка, без пробелов по краям)."""
    if default is None:
        default = DEFAULTS.get((section, option), "")
    try:
        v = _cp.get(section, option)
    except Exception:
        return default
    v = v.strip()
    return v if v != "" else default


def get_int(section, option, default):
    try:
        return int(str(get(section, option, str(default))).split(";")[0].strip())
    except ValueError:
        return default


def path(value):
    """Путь из настройки: переменные %VAR% и ~ раскрываются, относительный путь — от папки программы."""
    if value is None:
        return None
    v = os.path.expandvars(str(value).strip().strip('"'))
    if not v:
        return None
    p = Path(v).expanduser()
    if not p.is_absolute() and not v.startswith(("\\\\", "//")):
        p = BASE / p
    return p


def env_or(env_name, section, option, default=None):
    v = os.environ.get(env_name, "").strip()
    if v:
        return v
    return get(section, option, default)


def split_list(raw):
    """Список через ; или перевод строки."""
    if not raw:
        return []
    return [x.strip().strip('"') for x in str(raw).replace("\n", ";").split(";") if x.strip()]


# ───────── готовые настройки ─────────
def watch_folder():
    return path(env_or("AUTOTITR_WATCH", "папки", "на_титр"))


def parse_roots(raw):
    out = []
    for part in split_list(raw):
        name, sep, p = part.partition("=")
        if not sep or (len(name) == 1 and p[:1] in ("\\", "/")):   # «D:\архив» без названия
            p = part
            name = os.path.basename(p.rstrip("\\/")) or p
        pp = path(p)
        if pp is not None:
            out.append((name.strip(), str(pp)))
    return out


def archive_roots():
    raw = os.environ.get("METR_ARCHIVE_ROOTS", "").strip() or get("папки", "архив", "")
    return parse_roots(raw)


def exclude_file():
    return path(get("папки", "исключения", "backlog_exclude.txt"))


def review_dir():
    """Центральная папка отсмотра; пусто — локальная папка state\\review рядом с программой."""
    v = env_or("METR_REVIEW_DIR", "папки", "отсмотр", "")
    p = path(v) if v else (BASE / "state" / "review")
    return str(p)


def ffmpeg():
    return str(path(env_or("AUTOTITR_FFMPEG", "программы", "ffmpeg")))


def ffprobe():
    v = env_or("AUTOTITR_FFPROBE", "программы", "ffprobe", "")
    if v:
        return str(path(v))
    return str(Path(ffmpeg()).with_name("ffprobe.exe"))


def key_file():
    v = env_or("DEEPSEEK_KEY_FILE", "deepseek", "файл_ключа", "")
    return path(v) if v else None


def region_dir():
    region = get("словарь", "регион", "mari-el").strip()
    root = path(get("словарь", "папка_региональных_словарей", "dictionaries"))
    if not region or region.lower() in ("нет", "none", "-"):
        return None
    return root / region


def glossary_files():
    """Файлы словаря имён и названий в порядке подмешивания (без повторов)."""
    files = []
    shared = get("словарь", "общий_словарь", "")
    files.append(path(shared) if shared else (watch_folder() / "словарь.txt"))
    custom = split_list(get("словарь", "файлы", ""))
    if custom:
        files += [path(x) for x in custom]
    else:
        files.append(BASE / "glossary.txt")
        rd = region_dir()
        if rd is not None:
            files.append(rd / "terms.txt")
            # совместимость с прежним именем файла регионального словаря
            files.append(BASE / "glossary_mariel.txt")
    out, seen = [], set()
    for f in files:
        if f is None:
            continue
        k = str(f).lower()
        if k not in seen:
            seen.add(k)
            out.append(Path(f))
    return out


def prompt_file():
    v = get("словарь", "подсказка_whisper", "")
    if v:
        return path(v)
    rd = region_dir()
    if rd is not None and (rd / "prompt.txt").exists():
        return rd / "prompt.txt"
    return BASE / "glossary_prompt.txt"


def fixes_file():
    v = get("словарь", "таблица_исправлений", "")
    if v:
        return path(v)
    rd = region_dir()
    if rd is not None and (rd / "fixes.txt").exists():
        return rd / "fixes.txt"
    return BASE / "glossary_fixes.txt"


def model_name():
    return get("gpu", "модель", "large-v3")


def model_dir():
    v = get("gpu", "папка_модели", "")
    return path(v) if v else (BASE / "models" / model_name())


def device():
    return get("gpu", "устройство", "cuda")


def device_index():
    return get_int("gpu", "номер", 0)


def compute_type():
    return get("gpu", "точность", "float16")


def archive_sequential():
    return get("архив", "режим_распознавания", "пакетный").strip().lower() in ("последовательный", "sequential", "seq")


def batch_size():
    return max(1, get_int("архив", "размер_пакета", 16))


def out_ext():
    v = get("архив", "расширение_титров", ".metrsrt").strip()
    if not v.startswith("."):
        v = "." + v
    return v.lower()


def min_age():
    return max(0, get_int("архив", "выдержка_файла_с", 300))


def rescan():
    return max(10, get_int("архив", "период_обхода_с", 120))


def summary():
    """Короткое описание действующих настроек для журнала и проверки (--check-config)."""
    lines = [
        f"config.ini: {LOADED or 'нет (значения по умолчанию)'}",
        f"папка «На титр»: {watch_folder()}",
        "архивные папки: " + ("; ".join(f"{n}={p}" for n, p in archive_roots()) or "не заданы"),
        f"исключения: {exclude_file()}",
        f"папка отсмотра: {review_dir()}",
        f"ffmpeg: {ffmpeg()}",
        f"файл ключа DeepSeek: {key_file() or 'не задан (DEEPSEEK_API_KEY, .env, ~/.deepseek/config.toml)'}",
        "словари: " + "; ".join(str(p) for p in glossary_files()),
        f"подсказка Whisper: {prompt_file()}",
        f"таблица исправлений: {fixes_file()}",
        f"модель: {model_name()} ({model_dir()}), устройство {device()}:{device_index()}, {compute_type()}",
        f"архив: режим {'последовательный' if archive_sequential() else 'пакетный'}, пакет {batch_size()}, титры *{out_ext()}",
    ]
    return "\n".join(lines)
