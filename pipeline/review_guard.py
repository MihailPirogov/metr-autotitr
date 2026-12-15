# -*- coding: utf-8 -*-
r"""
review_guard.py — общий модуль программы «Отсмотр титров» и конвейера автотитров.
Центральное хранилище статусов и правок на общем ресурсе: METR_REVIEW_DIR, иначе config.ini [папки] отсмотр, иначе state\review рядом с программой
  status\<ключ>.json  — отметка «правки сохранены» / «отсмотрено» (такой файл конвейер НЕ перезаписывает)
  locks\<ключ>.json   — кто сейчас правит файл (с «пульсом», устаревает через 3 минуты)
  backups\            — исходные версии титров (до первой правки), по относительному пути
  journal\<имя>.log   — журнал действий
Файл должен быть одинаковым у программы отсмотра (reviewer/) и у конвейера (pipeline/).
"""
import os, re, sys, hashlib, json, ctypes

def _central():
    v = os.environ.get("METR_REVIEW_DIR", "").strip()
    if v:
        return v
    try:    # config.ini конвейера, если модуль лежит рядом с ним (pipeline/)
        sys_path_dir = os.path.dirname(os.path.abspath(__file__))
        cands = [os.environ.get("METR_AUTOTITR_CONFIG")]
        if getattr(sys, "frozen", False):
            exe_dir = os.path.dirname(os.path.abspath(sys.executable))
            cands += [os.path.join(exe_dir, "config.ini"), os.path.join(exe_dir, "pipeline", "config.ini")]
        cands += [os.path.join(sys_path_dir, "config.ini"), os.path.join(os.path.dirname(sys_path_dir), "pipeline", "config.ini")]
        ini = next((c for c in cands if c and os.path.exists(c)), None)
        if ini:
            import configparser
            cp = configparser.ConfigParser(interpolation=None)
            cp.read(ini, encoding="utf-8-sig")
            v = cp.get("папки", "отсмотр", fallback="").strip().strip('"')
            if v:
                v = os.path.expandvars(v)
                return v if os.path.isabs(v) or v.startswith("\\\\") else os.path.join(os.path.dirname(os.path.abspath(ini)), v)
    except Exception:
        pass
    if getattr(sys, "frozen", False):   # MetrReview.exe: папка рядом с exe
        here = os.path.dirname(os.path.abspath(sys.executable))
    else:
        here = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(here, "state", "review")


CENTRAL = _central()
STATUS_DIR = os.path.join(CENTRAL, "status")
LOCK_DIR = os.path.join(CENTRAL, "locks")
BACKUP_DIR = os.path.join(CENTRAL, "backups")
JOURNAL_DIR = os.path.join(CENTRAL, "journal")
PROTECTED = ("edited", "reviewed")


def to_unc(p):
    r"""Диск, подключённый как H:, превращаем в \\сервер\ресурс, чтобы ключ был одинаковый на всех ПК."""
    p = str(p).replace("/", "\\")
    if len(p) >= 2 and p[1] == ":" and p[0].isalpha():
        try:
            buf = ctypes.create_unicode_buffer(1024)
            n = ctypes.c_ulong(1024)
            if ctypes.windll.mpr.WNetGetConnectionW(p[:2], buf, ctypes.byref(n)) == 0 and buf.value:
                return buf.value.rstrip("\\") + p[2:]
        except Exception:
            pass
    return p


def norm_base(path):
    r"""Путь без расширения, в нижнем регистре, без \\сервер\H\ — ключ файла, не зависящий от расширения и способа доступа."""
    p = os.path.normpath(to_unc(path))
    base = os.path.splitext(p)[0].lower()
    m = re.match(r"^\\\\[^\\]+\\h\\(.*)$", base)
    return m.group(1) if m else base


def key_name(path):
    nb = norm_base(path)
    h = hashlib.sha1(nb.encode("utf-8")).hexdigest()[:12]
    short = re.sub(r"[^0-9a-zа-яё]+", "_", os.path.basename(nb))[-40:].strip("_")
    return (short + "_" + h) if short else h


def status_path(path):
    return os.path.join(STATUS_DIR, key_name(path) + ".json")


def lock_path(path):
    return os.path.join(LOCK_DIR, key_name(path) + ".json")


def read_status(path):
    """dict со статусом или None, если отметки нет. Ошибка чтения -> исключение."""
    p = status_path(path)
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def is_protected(path):
    """True, если титры этого видео правили/отсмотрели люди и конвейер не должен их перезаписывать.
    Если хранилище недоступно или файл статуса нечитаем — на всякий случай считаем защищённым."""
    try:
        if not os.path.isdir(STATUS_DIR):
            return False   # папки статусов нет — никто ничего не отсматривал
        p = status_path(path)
        if not os.path.exists(p):
            return False
        try:
            st = read_status(path)
        except Exception:
            return True
        return bool(st) and st.get("status") in PROTECTED
    except Exception:
        return True
