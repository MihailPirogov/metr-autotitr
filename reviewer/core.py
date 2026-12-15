# -*- coding: utf-8 -*-
"""core.py — модель титров, хранилище статусов/замков/резервных копий, сканирование библиотеки."""
import os, re, sys, json, time, shutil, socket, getpass, threading, configparser
import review_guard as G

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".mxf", ".mpg", ".mpeg", ".ts", ".m2ts", ".m4v", ".wmv", ".webm", ".flv", ".mts"}
SUB_EXTS = (".metrsrt", ".srt")
SKIP_DIRS = {"#recycle", "@eadir", "$recycle.bin", "system volume information", ".@__thumb", "_титры_отсмотр"}
def _pipeline_config():
    """config.ini конвейера (если программа лежит рядом с ним или путь задан METR_AUTOTITR_CONFIG)."""
    here = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
    cands = [os.environ.get("METR_AUTOTITR_CONFIG"), os.path.join(here, "config.ini"),
             os.path.join(here, "pipeline", "config.ini"), os.path.join(os.path.dirname(here), "pipeline", "config.ini")]
    for c in cands:
        if c and os.path.exists(c):
            try:
                cp = configparser.ConfigParser(interpolation=None)
                cp.optionxform = str
                cp.read(c, encoding="utf-8-sig")
                return c, cp
            except Exception:
                pass
    return None, None


def _cfg_get(section, option):
    c, cp = _pipeline_config()
    if cp is None:
        return "", None
    try:
        return cp.get(section, option, fallback="").strip().strip('"'), c
    except Exception:
        return "", c


def _abs(v, base_file):
    v = os.path.expandvars(v)
    if os.path.isabs(v) or v.startswith("\\\\"):
        return v
    return os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(base_file)), v))


def _default_roots():
    """Папки библиотеки по умолчанию: архивные папки и «На титр»\Готово из config.ini. Свои — кнопкой «Добавить папку…»."""
    roots = []
    raw, c = _cfg_get("папки", "архив")
    for part in raw.split(";"):
        part = part.strip()
        if not part:
            continue
        name, sep, p = part.partition("=")
        if not sep or (len(name) == 1 and p[:1] in ("\\", "/")):
            p = part
        roots.append(_abs(p.strip().strip('"'), c))
    watch, c2 = _cfg_get("папки", "на_титр")
    if watch:
        roots.append(os.path.join(_abs(watch, c2), "Готово"))
    return roots


def _default_glossary():
    v = os.environ.get("METR_GLOSSARY", "").strip()
    if v:
        return v
    shared, c = _cfg_get("словарь", "общий_словарь")
    if shared:
        return _abs(shared, c)
    watch, c2 = _cfg_get("папки", "на_титр")
    if watch:
        return os.path.join(_abs(watch, c2), "словарь.txt")
    return ""


DEFAULT_ROOTS = _default_roots()
GLOSSARY = _default_glossary()
# settings.ini конвейера (из него берётся лимит символов); папка — переменной AUTOTITR_DIR, иначе берётся копия в центральной папке
PIPELINE_INI = os.path.join(os.environ["AUTOTITR_DIR"], "settings.ini") if os.environ.get("AUTOTITR_DIR") else ""
STALE_SEC = 180
APPDATA = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "МЭТР_Отсмотр_титров")
LOCAL = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "МЭТР_Отсмотр_титров")
os.makedirs(APPDATA, exist_ok=True)
os.makedirs(LOCAL, exist_ok=True)
DRAFTS = os.path.join(LOCAL, "drafts")
os.makedirs(DRAFTS, exist_ok=True)


def lp(p):
    """Длинные пути (>240 символов) — расширенный префикс Windows."""
    p = os.path.abspath(p)
    if len(p) < 240 or p.startswith("\\\\?\\"):
        return p
    if p.startswith("\\\\"):
        return "\\\\?\\UNC\\" + p[2:]
    return "\\\\?\\" + p


# ───────── время и SRT ─────────
def fmt_ts(t):
    t = max(0.0, t)
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def parse_ts(s):
    s = s.strip().replace(",", ".")
    m = re.fullmatch(r"(?:(\d+):)?(?:(\d+):)?(\d+(?:\.\d+)?)", s)
    if not m:
        return None
    a, b, c = m.groups()
    if a is not None and b is not None:
        return int(a) * 3600 + int(b) * 60 + float(c)
    if a is not None:
        return int(a) * 60 + float(c)
    return float(c)


class Cue:
    __slots__ = ("start", "end", "text")

    def __init__(self, start, end, text):
        self.start, self.end, self.text = float(start), float(end), text

    def copy(self):
        return Cue(self.start, self.end, self.text)

    def length(self):
        return len(self.text.replace("\r", "").replace("\n", " ").strip())


TS_RE = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")


def _tsv(h, m, s, ms):
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")[:3]) / 1000.0


def parse_srt(text):
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    cues = []
    for block in re.split(r"\n\s*\n", text.strip("\n")):
        lines = block.split("\n")
        i = 0
        while i < len(lines) and not TS_RE.search(lines[i]):
            i += 1
        if i >= len(lines):
            continue
        m = TS_RE.search(lines[i])
        s = _tsv(*m.groups()[:4])
        e = _tsv(*m.groups()[4:])
        cues.append(Cue(s, e, "\n".join(lines[i + 1:]).strip("\n")))
    return cues


def read_srt(path):
    with open(lp(path), "rb") as f:
        raw = f.read()
    try:
        txt = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        txt = raw.decode("cp1251")
    return parse_srt(txt), raw


def srt_bytes(cues):
    """Тот же формат, что у конвейера (autotitr.write_srt): UTF-8 без BOM, переводы строк CRLF, пустая строка после каждого титра."""
    out = []
    for i, c in enumerate(cues, 1):
        out.append(f"{i}\n{fmt_ts(c.start)} --> {fmt_ts(c.end)}\n{c.text}\n\n")
    return "".join(out).replace("\n", "\r\n").encode("utf-8")


def atomic_write(path, data):
    tmp = path + ".review.tmp"
    with open(lp(tmp), "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(lp(tmp), lp(path))


def validate(cues, limit):
    """Список (уровень, индекс, сообщение). уровень: 'err' | 'warn'."""
    res = []
    for i, c in enumerate(cues):
        if c.end <= c.start:
            res.append(("err", i, f"титр {i + 1}: конец не позже начала"))
        if i + 1 < len(cues) and cues[i + 1].start < c.end - 0.001:
            res.append(("err", i, f"титр {i + 1} заходит на следующий ({fmt_ts(c.end)} > {fmt_ts(cues[i + 1].start)})"))
        if not c.text.strip():
            res.append(("warn", i, f"титр {i + 1}: пустой текст"))
        if c.length() > limit:
            res.append(("warn", i, f"титр {i + 1}: {c.length()} симв. (лимит {limit})"))
        if c.text.count("\n") > 1:
            res.append(("warn", i, f"титр {i + 1}: больше двух строк"))
    return res


def autofix_overlaps(cues):
    n = 0
    for i, c in enumerate(cues):
        if i + 1 < len(cues) and cues[i + 1].start < c.end:
            c.end = max(c.start + 0.2, cues[i + 1].start - 0.04)
            if c.end > cues[i + 1].start:
                c.end = cues[i + 1].start
            n += 1
        if c.end <= c.start:
            c.end = c.start + 0.3
            n += 1
    return n


# ───────── настройки ─────────
def get_limit():
    for p in (os.environ.get("METR_SETTINGS_INI"), PIPELINE_INI, os.path.join(G.CENTRAL, "settings.ini")):
        if not p:
            continue
        try:
            cp = configparser.ConfigParser(interpolation=None)
            cp.read(p, encoding="utf-8-sig")
            v = int(cp.get("титры", "макс_символов_в_титре").split(";")[0].strip())
            if 20 <= v <= 300:
                return v
        except Exception:
            continue
    return 75


class Settings:
    path = os.path.join(APPDATA, "settings.json")

    def __init__(self):
        self.d = {}
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                self.d = json.load(f)
        except Exception:
            self.d = {}

    def get(self, k, default=None):
        return self.d.get(k, default)

    def set(self, k, v):
        self.d[k] = v

    def save(self):
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.d, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except Exception:
            pass


def default_user():
    try:
        return os.environ.get("USERNAME") or getpass.getuser()
    except Exception:
        return "user"


# ───────── центральное хранилище ─────────
def central_ok():
    return os.path.isdir(G.CENTRAL)


def ensure_central():
    for d in (G.CENTRAL, G.STATUS_DIR, G.LOCK_DIR, G.BACKUP_DIR, G.JOURNAL_DIR):
        os.makedirs(d, exist_ok=True)


def _read_json(p):
    try:
        with open(lp(p), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _write_json(p, obj):
    atomic_write(p, json.dumps(obj, ensure_ascii=False, indent=1).encode("utf-8"))


def journal(user, action, path, extra=""):
    try:
        os.makedirs(G.JOURNAL_DIR, exist_ok=True)
        safe = re.sub(r"[^\w.-]+", "_", user)
        with open(os.path.join(G.JOURNAL_DIR, safe + ".log"), "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}\t{user}\t{socket.gethostname()}\t{action}\t{path}\t{extra}\n")
    except Exception:
        pass


def list_dir_json(d, cache):
    """Читает все *.json каталога, перечитывая только изменившиеся. cache: имя -> (mtime, obj)."""
    out = {}
    try:
        with os.scandir(d) as it:
            for e in it:
                if not e.name.endswith(".json"):
                    continue
                try:
                    mt = e.stat().st_mtime
                except OSError:
                    continue
                c = cache.get(e.name)
                if c and c[0] == mt:
                    out[e.name[:-5]] = c[1]
                    continue
                obj = _read_json(e.path)
                cache[e.name] = (mt, obj)
                if obj is not None:
                    out[e.name[:-5]] = obj
    except OSError:
        return None
    return out


def lock_is_stale(info):
    return time.time() - float(info.get("beat", 0)) > STALE_SEC


def acquire_lock(base_path, user):
    """(True, None) или (False, info) — кто держит."""
    os.makedirs(G.LOCK_DIR, exist_ok=True)
    p = G.lock_path(base_path)
    me = dict(user=user, host=socket.gethostname(), pid=os.getpid(), since=time.time(), beat=time.time(), path=base_path)
    data = json.dumps(me, ensure_ascii=False).encode("utf-8")
    try:
        fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        return True, None
    except FileExistsError:
        pass
    info = _read_json(p)
    if info and not lock_is_stale(info) and not (info.get("user") == user and info.get("host") == me["host"]):
        return False, info
    _write_json(p, me)            # устаревший или свой же (после сбоя) — забираем
    time.sleep(0.15)
    chk = _read_json(p)
    if chk and chk.get("user") == user and chk.get("host") == me["host"] and chk.get("pid") == me["pid"]:
        return True, None
    return False, chk


def heartbeat(base_path, user):
    p = G.lock_path(base_path)
    info = _read_json(p)
    if info and info.get("user") == user and info.get("host") == socket.gethostname():
        info["beat"] = time.time()
        _write_json(p, info)
        return True
    return False


def release_lock(base_path, user):
    p = G.lock_path(base_path)
    info = _read_json(p)
    if info and info.get("user") == user and info.get("host") == socket.gethostname():
        try:
            os.remove(p)
        except OSError:
            pass


def backup_original(sub_path):
    r"""Один раз копирует исходный файл титров в центральные backups\ (по относительному пути). Возвращает путь копии."""
    full = G.to_unc(sub_path)
    rel = re.sub(r"^\\\\[^\\]+\\h\\", "", full, flags=re.I)
    if rel == full:
        # папка вне \\Video\H — берём полный путь (сервер и ресурс), чтобы копии не пересекались
        rel = os.path.join("_другие_папки", rel.lstrip('\\\\'))
    rel = rel.replace(":", "")
    dest = os.path.join(G.BACKUP_DIR, rel)
    if os.path.exists(lp(dest)):
        return dest
    os.makedirs(lp(os.path.dirname(dest)), exist_ok=True)
    shutil.copy2(lp(sub_path), lp(dest))
    return dest


def write_status(base_path, video, sub, kind, user, edited=None, extra=None):
    """kind: 'edited' | 'reviewed'. Объединяет с прежней отметкой."""
    os.makedirs(G.STATUS_DIR, exist_ok=True)
    p = G.status_path(base_path)
    st = _read_json(p) or {}
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    st.update(video=video, sub=sub, base=G.norm_base(base_path))
    if kind == "edited":
        st["edited_by"], st["edited_time"] = user, now
        if st.get("status") != "reviewed":
            st["status"] = "edited"
    elif kind == "reviewed":
        st["status"] = "reviewed"
        st["reviewed_by"], st["reviewed_time"] = user, now
    st["user"] = st.get("reviewed_by") if st.get("status") == "reviewed" else st.get("edited_by", user)
    st["time"] = st.get("reviewed_time") if st.get("status") == "reviewed" else st.get("edited_time", now)
    if extra:
        st.update(extra)
    _write_json(p, st)
    return st


def clear_reviewed(base_path, user):
    p = G.status_path(base_path)
    st = _read_json(p)
    if not st:
        return
    for k in ("reviewed_by", "reviewed_time"):
        st.pop(k, None)
    if st.get("edited_by"):
        st["status"] = "edited"
        st["user"], st["time"] = st["edited_by"], st.get("edited_time", "")
        _write_json(p, st)
    else:
        try:
            os.remove(p)
        except OSError:
            pass


def status_text(st, lock):
    if lock and not lock_is_stale(lock):
        return f"в работе у {lock.get('user', '?')}"
    if st:
        t = st.get("status")
        if t == "reviewed":
            d = (st.get("reviewed_time") or st.get("time") or "")[:10]
            try:
                d = time.strftime("%d.%m.%Y", time.strptime(d, "%Y-%m-%d"))
            except Exception:
                pass
            return f"отсмотрено {st.get('reviewed_by') or st.get('user', '?')}, {d}"
        if t == "edited":
            return f"правки сохранены ({st.get('edited_by') or st.get('user', '?')}), не отсмотрено"
    return "не отсмотрено"


def status_kind(st, lock):
    if lock and not lock_is_stale(lock):
        return "lock"
    if st and st.get("status") == "reviewed":
        return "reviewed"
    if st and st.get("status") == "edited":
        return "edited"
    return "none"


# ───────── библиотека ─────────
def _walk(root, counter):
    """Обходит root и возвращает записи. Режим «Готово»: титры лежат в папке Готово, видео — на уровень выше."""
    entries = []
    stack = [root]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                items = list(it)
        except OSError:
            continue
        files = {}
        for e in items:
            try:
                if e.is_dir(follow_symlinks=False):
                    if e.name.lower() not in SKIP_DIRS and not e.name.startswith("."):
                        stack.append(e.path)
                else:
                    files[e.name.lower()] = e
            except OSError:
                pass
        counter[0] += len(items)
        if os.path.basename(d).lower() == "готово":
            parent = os.path.dirname(d)
            try:
                pf = {e.name.lower(): e.name for e in os.scandir(parent) if e.is_file()}
            except OSError:
                pf = {}
            for low, e in files.items():
                if not low.endswith(".srt") or e.name.startswith(("~", "._")):
                    continue
                stem = e.name[:-4]
                vstem = stem[:-6] if stem.lower().endswith("_титры") else stem
                video = None
                for ext in VIDEO_EXT:
                    nm = pf.get((vstem + ext).lower())
                    if nm:
                        video = os.path.join(parent, nm)
                        break
                burned = False
                if not video:
                    cand = os.path.join(d, vstem + "_титры.mp4")
                    video, burned = (cand if (vstem + "_титры.mp4").lower() in files else None), True
                    if not video:
                        continue
                base = os.path.join(parent, vstem)
                entries.append(dict(video=video, sub=e.path, base=base, name=os.path.basename(video), folder=os.path.basename(parent) + "\\Готово",
                                    burned=burned, mtime=_mt(e)))
            continue
        for low, e in files.items():
            ext = os.path.splitext(low)[1]
            if ext not in VIDEO_EXT or e.name.startswith(("~", "._")):
                continue
            stem = e.name[: -len(ext)]
            sub = None
            for se in SUB_EXTS:
                x = files.get((stem + se).lower())
                if x:
                    sub = x.path
                    break
            if not sub:
                continue
            entries.append(dict(video=e.path, sub=sub, base=os.path.splitext(e.path)[0], name=e.name,
                                folder=os.path.relpath(d, os.path.dirname(root)), burned=False, mtime=_mt(e)))
    return entries


def _mt(e):
    try:
        return e.stat().st_mtime
    except OSError:
        return 0


def scan_roots(roots, counter):
    out = []
    seen = set()
    for r in roots:
        if os.path.isdir(r):
            for e in _walk(r, counter):
                e["root"] = r
                e["key"] = G.key_name(e["base"])
                if e["key"] in seen:
                    continue          # одно и то же видео из пересекающихся папок — один раз
                seen.add(e["key"])
                out.append(e)
    return out


def load_durations():
    d = {}
    for p in (os.path.join(G.CENTRAL, "durations.json"), os.path.join(LOCAL, "durations.json")):
        o = _read_json(p)
        if isinstance(o, dict):
            d.update(o)
    return d


def save_local_duration(base, dur):
    p = os.path.join(LOCAL, "durations.json")
    o = _read_json(p) or {}
    o[G.norm_base(base)] = round(dur, 2)
    try:
        _write_json(p, o)
    except Exception:
        pass


# ───────── словарь ─────────
def glossary_words(path=GLOSSARY):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return [l.strip() for l in f if l.strip() and not l.strip().startswith("#")]
    except OSError:
        return []


def glossary_add(word, path=GLOSSARY):
    """Дописывает слово в конец словаря в его формате (UTF-8 с BOM, свои переводы строк). True — добавлено, False — уже есть."""
    word = " ".join(word.split())
    if not word:
        raise ValueError("пустое слово")
    if word.casefold() in {w.casefold() for w in glossary_words(path)}:
        return False
    with open(path, "rb") as f:
        raw = f.read()
    nl = b"\r\n" if b"\r\n" in raw else b"\n"
    add = b"" if (not raw or raw.endswith(b"\n")) else nl
    with open(path, "ab") as f:
        f.write(add + word.encode("utf-8") + nl)
    return True
