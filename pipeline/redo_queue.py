# -*- coding: utf-8 -*-
"""
Очередь «Перераспознать» для архивных титров и «На титр».
Общий модуль для окна статуса (backlog_gui.py), командной строки (pereraspoznat.bat / backlog.py --redo)
и обработчика (backlog.py). Сам ничего не распознаёт — только кладёт задания в state/redo_queue.json.
Обработчик берёт задания из этой очереди раньше обычного архива.
"""
import os, sys, json, time, difflib, re, msvcrt, ntpath
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import autotitr as at
try:
    import review_guard as rg      # защита титров, которые правили/отсмотрели люди (программа «Отсмотр титров»)
except Exception:
    rg = None

STATE = at.STATE
QUEUE = STATE / "redo_queue.json"
QLOCK = STATE / "redo_queue.lock"
STATUS = STATE / "backlog_status.json"
DURS = STATE / "backlog_durations.json"
GLOSS_SNAP = STATE / "glossary_snapshot.json"
EXCL = BASE / "backlog_exclude.txt"
def roots_from_env(default):
    """Архивные папки. Пример по умолчанию — папки ГАУК «МЭТР»; свои задайте переменной
    METR_ARCHIVE_ROOTS="Название=путь;Название=путь" (если «Название=» не указано, берётся имя папки)."""
    raw = os.environ.get("METR_ARCHIVE_ROOTS", "").strip()
    if not raw:
        return list(default)
    out = []
    for part in raw.split(";"):
        part = part.strip()
        if not part:
            continue
        name, sep, path = part.partition("=")
        if not sep:        # только путь, без названия
            name, path = (ntpath.basename(part.rstrip("\\/")) or part), part
        out.append((name.strip(), path.strip()))
    return out or list(default)


ROOTS = roots_from_env([("Программы МЭТР", r"\\Video\H\Промограммы МЭТР"), ("Новости / Сюжеты", r"\\Video\H\Новости\Сюжеты")])
NA_TITR = Path(os.environ.get("AUTOTITR_WATCH", r"\\video\H\На титр"))
SKIP_DIRS = {"#recycle", "@eadir", "$recycle.bin", "system volume information", ".@__thumb", "готово"}


class _Lock:
    def __enter__(self):
        self.f = open(QLOCK, "a+")
        t0 = time.time()
        while True:
            try:
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
                return self
            except OSError:
                if time.time() - t0 > 30:
                    raise
                time.sleep(0.2)

    def __exit__(self, *a):
        try:
            self.f.seek(0)
            msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
        finally:
            self.f.close()


def jload(p, default):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def jsave(p, obj):
    p = Path(p)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    for _ in range(10):
        try:
            os.replace(tmp, p)
            return
        except OSError:
            time.sleep(0.2)


def load_queue():
    q = jload(QUEUE, {"items": []})
    if not isinstance(q, dict) or not isinstance(q.get("items"), list):
        q = {"items": []}
    return q


def norm(p):
    return os.path.normcase(os.path.normpath(str(p)))


def excl_hit(p, excl):
    lp = "\\" + str(p).lower().replace("/", "\\") + "\\"
    return any(x in lp for x in excl)


def load_excl():
    out = []
    try:
        for line in EXCL.read_text(encoding="utf-8-sig").splitlines():
            s = line.strip()
            if s and not s.startswith("#"):
                out.append(s.lower())
    except OSError:
        pass
    return out


def is_video(p):
    return os.path.splitext(p)[1].lower() in at.VIDEO_EXT


def is_na_titr(p):
    n = norm(p)
    return n.startswith(norm(NA_TITR) + os.sep) or n == norm(NA_TITR)


def srt_for(video):
    v = Path(video)
    if is_na_titr(v):
        return v.parent / "Готово" / (v.stem + ".srt") if v.parent.name.lower() != "готово" else v.with_suffix(".srt")
    return v.with_name(v.stem + ".metrsrt")


def list_videos(folder):
    out = []
    for dp, dn, fn in os.walk(folder):
        dn[:] = [d for d in dn if d.lower() not in SKIP_DIRS]
        for f in fn:
            if not f.startswith(("~", "._")) and is_video(f):
                out.append(os.path.join(dp, f))
    return out


def archive_videos():
    out = []
    for _, root in ROOTS:
        out.extend(list_videos(root))
    return out


def na_titr_videos():
    out = []
    try:
        for p in NA_TITR.iterdir():
            if p.is_file() and p.suffix.lower() in at.VIDEO_EXT:
                out.append(str(p))
    except OSError:
        pass
    return out


# ───────── подбор файлов ─────────
def collect(kind, path=None, since=None, terms=None):
    """kind: file | folder | since | all | terms.
    Возвращает (список видео, сколько пропущено марийских, пояснение)."""
    excl = load_excl()
    skipped_mari = 0

    def ok(p):
        nonlocal skipped_mari
        if excl_hit(p, excl):
            skipped_mari += 1
            return False
        return True

    if kind == "file":
        vids = [str(path)] if is_video(str(path)) else []
        vids = [v for v in vids if ok(v)]
        why = "один файл"
    elif kind == "folder":
        vids = [v for v in list_videos(path) if ok(v)]
        why = "папка " + str(path)
    elif kind == "all":
        vids = [v for v in archive_videos() + na_titr_videos() if ok(v)]
        vids = [v for v in vids if srt_for(v).exists()]
        why = "весь архив (все уже сделанные)"
    elif kind == "since":
        ts = since
        vids = []
        for v in archive_videos() + na_titr_videos():
            s = srt_for(v)
            try:
                if s.exists() and s.stat().st_mtime >= ts and ok(v):
                    vids.append(v)
            except OSError:
                pass
        why = "сделанные с " + time.strftime("%d.%m.%Y %H:%M", time.localtime(ts))
    elif kind == "terms":
        vids = match_terms(terms or [], ok)
        why = "по словам из словаря: " + ", ".join(terms or [])
    else:
        raise ValueError(kind)
    return vids, skipped_mari, why


def _words(text):
    return re.findall(r"[\wёЁ-]+", text.lower())


def match_terms(terms, ok=lambda p: True, threshold=0.8):
    """Уже сделанные .srt, где встречается слово/фраза из terms (точно или похоже, с учётом окончаний)."""
    terms = [t.strip().lower() for t in terms if t.strip()]
    if not terms:
        return []
    res = []
    for v in archive_videos() + na_titr_videos():
        s = srt_for(v)
        if not s.exists() or not ok(v):
            continue
        try:
            text = s.read_text(encoding="utf-8-sig")
        except OSError:
            continue
        body = " ".join(l for l in text.splitlines() if "-->" not in l and not l.strip().isdigit()).lower()
        ws = _words(body)
        hit = False
        for t in terms:
            if t in body:
                hit = True
                break
            tw = _words(t)
            if not tw:
                continue
            k = len(tw)
            tj = " ".join(tw)
            for i in range(0, max(1, len(ws) - k + 1)):
                cand = " ".join(ws[i:i + k])
                if difflib.SequenceMatcher(None, tj, cand).ratio() >= threshold:
                    hit = True
                    break
                # слово с другим окончанием: сравниваем начала
                if k == 1 and len(tj) >= 5 and cand.startswith(tj[:max(4, len(tj) - 2)]):
                    hit = True
                    break
            if hit:
                break
        if hit:
            res.append(v)
    return res


def new_glossary_terms():
    """Слова словаря, которых не было при прошлой проверке «по словам из словаря»."""
    cur = at.load_glossary()
    snap = jload(GLOSS_SNAP, None)
    if snap is None:
        return cur, True
    old = set(x.casefold() for x in snap)
    return [x for x in cur if x.casefold() not in old], False


def save_glossary_snapshot():
    jsave(GLOSS_SNAP, at.load_glossary())


# ───────── оценка времени ─────────
def estimate_seconds(vids):
    durs = jload(DURS, {})
    st = jload(STATUS, {})
    sp = (st.get("speed") or {})
    rate = sp.get("eff_x") or sp.get("default_x") or 15.0
    audio = 0.0
    for v in vids:
        d = durs.get(v)
        if d and len(d) >= 3:
            audio += d[2]
        else:
            try:
                audio += os.path.getsize(v) / 2.0e6
            except OSError:
                audio += 300
    burn = sum(1 for v in vids if is_na_titr(v))
    return audio / max(1.0, rate) + burn * 60 + len(vids) * 2, audio, rate


# ───────── очередь ─────────
LAST_PROTECTED = [0]


def is_protected(v):
    """True, если титры этого видео правили или отсмотрели люди — перераспознавание их не трогает."""
    try:
        return bool(rg and rg.is_protected(v))
    except Exception:
        return True


def enqueue(vids, source=""):
    added = 0
    LAST_PROTECTED[0] = 0
    with _Lock():
        q = load_queue()
        have = set(norm(i["path"]) for i in q["items"])
        for v in vids:
            if norm(v) in have:
                continue
            if is_protected(v):
                LAST_PROTECTED[0] += 1
                continue
            q["items"].append({"path": str(v), "added": time.strftime("%Y-%m-%d %H:%M:%S"), "source": source})
            have.add(norm(v))
            added += 1
        jsave(QUEUE, q)
    return added


def pop_next():
    with _Lock():
        q = load_queue()
        if not q["items"]:
            return None
        item = q["items"].pop(0)
        jsave(QUEUE, q)
        return item


def queue_len():
    return len(load_queue()["items"])


def requeue_front(item):
    with _Lock():
        q = load_queue()
        q["items"].insert(0, item)
        jsave(QUEUE, q)


# ───────── командная строка ─────────
def cli(argv):
    import argparse
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="Перераспознать титры (очередь обрабатывается раньше архива)")
    ap.add_argument("path", nargs="?", help="видеофайл или папка")
    ap.add_argument("--since", help="все сделанные начиная с даты: ДД.ММ.ГГГГ или ДД.ММ.ГГГГ ЧЧ:ММ")
    ap.add_argument("--all", action="store_true", help="весь архив (все уже сделанные)")
    ap.add_argument("--terms", nargs="*", help="по словам из словаря: слова через пробел; без слов — новые слова словаря")
    ap.add_argument("--list", action="store_true", help="показать очередь")
    ap.add_argument("--yes", "-y", action="store_true", help="не спрашивать подтверждение")
    a = ap.parse_args(argv)
    if a.list:
        q = load_queue()
        print(f"В очереди перераспознавания: {len(q['items'])}")
        for i in q["items"][:50]:
            print("  ", i["path"])
        return 0
    if a.path:
        p = Path(a.path)
        if p.is_file():
            kind, kw = "file", dict(path=p)
        elif p.is_dir():
            kind, kw = "folder", dict(path=p)
        else:
            print("Не найдено:", p)
            return 2
    elif a.since:
        ts = None
        for fmt in ("%d.%m.%Y %H:%M", "%d.%m.%Y", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                ts = time.mktime(time.strptime(a.since, fmt))
                break
            except ValueError:
                pass
        if ts is None:
            print("Не понял дату:", a.since)
            return 2
        kind, kw = "since", dict(since=ts)
    elif a.all:
        kind, kw = "all", dict()
    elif a.terms is not None:
        terms = a.terms
        if not terms:
            terms, first = new_glossary_terms()
            print("Новые слова словаря:", ", ".join(terms) if terms else "нет")
        kind, kw = "terms", dict(terms=terms)
    else:
        ap.print_help()
        return 1
    vids, mari, why = collect(kind, **kw)
    sec, audio, rate = estimate_seconds(vids)
    print(f"Выбрано: {why}")
    print(f"Файлов: {len(vids)}; звука ≈ {audio / 3600:.1f} ч; примерно {sec / 3600:.1f} ч обработки (при ×{rate:.0f})")
    if mari:
        print(f"Пропущено марийских (исключены): {mari}")
    if not vids:
        return 0
    if not a.yes:
        try:
            ans = input("Поставить в очередь перераспознавания? [y/N] ").strip().lower()
        except EOFError:
            ans = ""
        if ans not in ("y", "yes", "д", "да"):
            print("Отменено")
            return 0
    n = enqueue(vids, source="cli: " + why)
    if kind == "terms":
        save_glossary_snapshot()
    if LAST_PROTECTED[0]:
        print(f"Пропущено (титры уже правили или отсмотрели люди): {LAST_PROTECTED[0]}")
    print(f"Добавлено в очередь: {n}. Обработчик возьмёт их раньше обычного архива.")
    return 0