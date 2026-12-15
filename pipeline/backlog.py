# -*- coding: utf-8 -*-
"""
backlog — .srt-титры для архивных папок (БЕЗ рендера видео).
Рядом с каждым видео кладёт <то же имя>.metrsrt (внутри SRT). Разбирает накопившееся (сначала новые) и следит за новыми файлами.
Использует конвейер autotitr: faster-whisper large-v3 (пакетный режим), вычитка DeepSeek со словарями, та же нарезка титров.
Видео не изменяются и не перемещаются. GPU делит с задачей «На титр» через общий замок autotitr.lock;
«На титр» имеет приоритет (между файлами уступаем очередь). Состояние для окна: state/backlog_status.json.
"""
import os, sys, re, json, time, threading, queue, shutil, subprocess, traceback, logging, logging.handlers, ctypes, msvcrt, math
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autotitr as at
import redo_queue as rq
try:
    import review_guard as rg      # защита титров, которые правили/отсмотрели люди (программа «Отсмотр титров»)
except Exception:
    rg = None


def rg_protected(p):
    try:
        return bool(rg and rg.is_protected(p))
    except Exception:
        return True
import lang_check as lc
import asr_fix as af

BASE = at.BASE
STATE = at.STATE
BWORK = BASE / "work_backlog"
BWORK.mkdir(exist_ok=True)
ROOTS = rq.ROOTS      # архивные папки: config.ini [папки] архив или METR_ARCHIVE_ROOTS
STATUS = STATE / "backlog_status.json"
FAILED = STATE / "backlog_failed.json"
DURS = STATE / "backlog_durations.json"
INFLIGHT = STATE / "backlog_inflight.json"
EXCL = at.cfg.exclude_file()
OUT_EXT = at.cfg.out_ext()                 # титры архива: <имя видео>.metrsrt (внутри SRT), чтобы плееры не подхватывали
STOP = STATE / "backlog.stop"        # флаг «Остановить» из окна статуса
NOMONEY_RETRY = 300
SKIP_DIRS = {"#recycle", "@eadir", "$recycle.bin", "system volume information", ".@__thumb"}
MIN_AGE = at.cfg.min_age()    # файл должен «отлежаться» (с последнего изменения/создания), с
RESCAN = at.cfg.rescan()      # период повторного обхода папок, с
DEFAULT_X = 15.0       # предварительная скорость, × реального времени, пока нет статистики
MAX_ATTEMPTS = 3
BATCH_SIZE = at.cfg.batch_size()

# ───────── лог: отдельный файл, чтобы не смешивать с «На титр» ─────────
for _h in list(at.log.handlers):
    at.log.removeHandler(_h)
    try:
        _h.close()
    except Exception:
        pass
_fh = logging.handlers.RotatingFileHandler(at.LOGDIR / "backlog.log", maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8")
_fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
at.log.addHandler(_fh)
log = at.log

L = threading.RLock()


def jload(p, default):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def jsave(p, obj):
    p = Path(p)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    for _ in range(5):
        try:
            os.replace(tmp, p)
            return
        except OSError:
            time.sleep(0.2)


# ───────── общее состояние ─────────
inv = {}                       # путь -> {root,size,mtime,ctime,has_srt}
inv_ts = 0.0
scan_info = {"scanning": False, "last": 0.0, "error": None, "took": 0.0}
failed = jload(FAILED, {})     # путь -> {sig,kind,reason,time}   kind: error | nospeech | not_russian
durs = jload(DURS, {})         # путь -> [size, mtime, dur]
claimed = set()
deferred = {}
attempts = {}
done_session = {}              # путь -> (t, audio_sec)
hist = []                      # (t_done, audio_sec, asr_sec)
P = {"extract": None, "asr": None, "ds": None, "state": "starting", "state_text": "Запуск"}
ds = {"calls": 0, "ok": 0, "err": 0, "consec_err": 0, "inflight": False, "inflight_since": 0.0,
      "last_ts": None, "last_ok_ts": None, "last_result": None, "last_error": None, "last_error_ts": None, "state": "none"}
T0 = time.time()
first_asr_t = [None]
q_asr = queue.Queue(maxsize=1)
q_ds = queue.Queue(maxsize=2)
_counter = [0]
_key_cache = [None]


def sig(e):
    return f"{e['size']}|{int(e['mtime'])}"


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


def excl_hit(p, excl):
    """Строки с \\ — по сегменту пути (\\МТВ\\), остальные — подстрока."""
    lp = "\\" + p.lower().replace("/", "\\") + "\\"
    return any(x in lp for x in excl)


def scan():
    new = {}
    excl = load_excl()
    for ri, (_, root) in enumerate(ROOTS):
        for dp, dn, fn in os.walk(root):
            dn[:] = [d for d in dn if d.lower() not in SKIP_DIRS]
            low = {f.lower() for f in fn}
            for f in fn:
                if f.startswith(("~", "._")) or os.path.splitext(f)[1].lower() not in at.VIDEO_EXT:
                    continue
                p = os.path.join(dp, f)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                new[p] = dict(root=ri, size=st.st_size, mtime=st.st_mtime, ctime=st.st_ctime,
                              has_srt=(os.path.splitext(f)[0] + OUT_EXT).lower() in low,
                              excluded=excl_hit(p, excl))
    return new


def scanner():
    global inv, inv_ts
    while True:
        t = time.time()
        with L:
            scan_info["scanning"] = True
        try:
            new = scan()
            if not new and inv:
                raise OSError("обход вернул пустой список — папки недоступны?")
            with L:
                inv = new
                inv_ts = time.time()
                scan_info.update(last=inv_ts, error=None, took=inv_ts - t)
            log.info("обход папок: видео %d, без титров %d, %.0f с", len(new), sum(1 for e in new.values() if not e["has_srt"]), time.time() - t)
        except Exception as ex:
            with L:
                scan_info["error"] = f"{type(ex).__name__}: {ex}"
            log.error("обход папок не удался: %s", ex)
        finally:
            with L:
                scan_info["scanning"] = False
        time.sleep(RESCAN)


def durscan():
    """Фоновое измерение длительностей (только ffprobe format=duration) — для оценки оставшегося времени."""
    last_save = time.time()
    n = 0
    while not inv_ts:
        time.sleep(1)
    while True:
        with L:
            todo = [p for p, e in inv.items() if not e["has_srt"] and not e.get("excluded") and not (p in durs and durs[p][0] == e["size"] and abs(durs[p][1] - e["mtime"]) < 2)]
            todo.sort(key=lambda p: -inv[p]["mtime"])
        for p in todo:
            with L:
                e = inv.get(p)
            if not e or e["has_srt"]:
                continue
            try:
                r = at.run([at.FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p], timeout=120)
                d = float(r.stdout.decode().strip() or 0)
                if d > 0:
                    with L:
                        durs[p] = [e["size"], e["mtime"], d]
            except Exception:
                pass
            n += 1
            time.sleep(0.05)
            if time.time() - last_save > 60:
                with L:
                    snap = dict(durs)
                jsave(DURS, snap)
                last_save = time.time()
        with L:
            snap = dict(durs)
        jsave(DURS, snap)
        time.sleep(300)


def eligible(p, e, now):
    if e["has_srt"] or p in claimed or p in done_session or e.get("excluded"):
        return False
    f = failed.get(p)
    if f and f.get("sig") == sig(e):
        return False
    if deferred.get(p, 0) > now:
        return False
    if now - max(e["mtime"], e["ctime"]) < MIN_AGE:
        return False
    return True


def next_candidate():
    now = time.time()
    with L:
        cands = [(e["mtime"], p) for p, e in inv.items() if eligible(p, e, now)]
        if not cands:
            return None
        cands.sort(reverse=True)           # сначала новые
        p = cands[0][1]
        claimed.add(p)
        return p


def release(p):
    with L:
        claimed.discard(p)


def mark_failed(p, kind, reason):
    with L:
        e = inv.get(p)
        failed[p] = dict(sig=sig(e) if e else "", kind=kind, reason=str(reason)[:300], time=time.strftime("%Y-%m-%d %H:%M:%S"))
        snap = dict(failed)
        claimed.discard(p)
    jsave(FAILED, snap)
    label = {"error": "ОШИБКА", "nospeech": "нет речи", "not_russian": "не русский"}.get(kind, kind)
    log.error("%s: %s — %s (в список пропуска)", label, p, reason)


def retry_or_fail(p, reason, delay=600):
    with L:
        attempts[p] = attempts.get(p, 0) + 1
        n = attempts[p]
    if n >= MAX_ATTEMPTS:
        mark_failed(p, "error", f"{reason} (попыток: {n})")
    else:
        with L:
            deferred[p] = time.time() + delay
            claimed.discard(p)
        log.warning("%s: %s — повтор позже (попытка %d из %d)", p, reason, n, MAX_ATTEMPTS)


# ───────── чтение файла: проверка + звук ─────────
def parse_probe(r):
    j = json.loads(r.stdout.decode("utf-8", "replace") or "{}")
    streams = j.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    w = h = 0
    if v:
        w, h = int(v.get("width", 0) or 0), int(v.get("height", 0) or 0)
        rot = 0
        try:
            rot = int((v.get("tags") or {}).get("rotate", 0))
        except Exception:
            pass
        for sd in v.get("side_data_list", []) or []:
            if "rotation" in sd:
                rot = int(float(sd["rotation"]))
        if abs(rot) % 180 == 90:
            w, h = h, w
    dur = 0.0
    try:
        dur = float((j.get("format") or {}).get("duration") or 0)
    except Exception:
        pass
    return streams, w, h, has_audio, dur


def do_extract(p, redo=False):
    with L:
        e = dict(inv.get(p) or {})
    name = os.path.basename(p)
    P["extract"] = dict(file=name, root=e.get("root"), t0=time.time())
    try:
        st1 = os.stat(p)
        time.sleep(5)
        st2 = os.stat(p)
        if (st1.st_size, st1.st_mtime) != (st2.st_size, st2.st_mtime):
            with L:
                deferred[p] = time.time() + 600
            release(p)
            log.info("файл ещё меняется, пропускаю до следующего круга: %s", name)
            return None
        r = at.run([at.FFPROBE, "-v", "error", "-print_format", "json", "-show_streams", "-show_format", p], timeout=300)
        try:
            streams, w, h, has_audio, dur = parse_probe(r)
        except Exception:
            streams = []
        if r.returncode != 0 or not streams:
            mark_failed(p, "error", "файл не читается (ffprobe): " + r.stderr.decode("utf-8", "replace")[-160:].strip())
            return None
        if not has_audio:
            mark_failed(p, "error", "нет звуковой дорожки")
            return None
        if dur <= 0:
            mark_failed(p, "error", "нулевая длительность")
            return None
        with L:
            durs[p] = [e.get("size", st2.st_size), e.get("mtime", st2.st_mtime), dur]
        with L:
            _counter[0] += 1
            n = _counter[0]
        wav = BWORK / f"{os.getpid()}_{n}.wav"
        r = at.run([at.FFMPEG, "-nostdin", "-y", "-loglevel", "error", "-i", p, "-map", "0:a:0", "-vn", "-ac", "1",
                    "-ar", "16000", "-c:a", "pcm_s16le", str(wav)], timeout=max(1800, int(dur * 3)))
        ok_size = wav.exists() and wav.stat().st_size > 44 + 32000 * dur * 0.5
        if r.returncode != 0 and not ok_size:
            mark_failed(p, "error", "не удалось извлечь звук: " + r.stderr.decode("utf-8", "replace")[-160:].strip())
            try:
                wav.unlink()
            except OSError:
                pass
            return None
        if r.returncode != 0:
            log.warning("ffmpeg вернул ошибку, но звук извлечён (файл повреждён частично): %s", name)
        return dict(path=p, name=name, root=e.get("root"), w=w, h=h, dur=dur, wav=wav, line_max=at.load_line_max(), redo=redo)
    except subprocess.TimeoutExpired:
        retry_or_fail(p, "таймаут чтения файла")
    except Exception as ex:
        log.error("чтение %s: %s\n%s", name, ex, traceback.format_exc())
        retry_or_fail(p, f"{type(ex).__name__}: {ex}")
    finally:
        P["extract"] = None
    return None


def extractor():
    while not inv_ts:
        time.sleep(1)
    while True:
        # 1) очередь «Перераспознать» — раньше обычного архива
        try:
            job = rq.pop_next()
        except Exception as ex:
            log.error("очередь перераспознавания: %s", ex)
            job = None
        if job:
            p = job["path"]
            if not os.path.exists(p):
                log.warning("перераспознать: файл не найден, пропуск: %s", p)
                continue
            if excl_hit(p, load_excl()):
                log.info("перераспознать: марийская передача, пропускаю: %s", p)
                continue
            if rg_protected(p):
                log.info("перераспознать: титры правили/отсмотрели люди, не трогаю: %s", p)
                continue
            if rq.is_na_titr(p):
                redo_na_titr(p)
                continue
            with L:
                claimed.add(p)
            log.info("перераспознать: %s", p)
            item = do_extract(p, redo=True)
            if item:
                with L:
                    redo_active.add(p)
                q_asr.put(item)
            continue
        # 2) обычный архив
        p = next_candidate()
        if not p:
            time.sleep(3)
            continue
        item = do_extract(p)
        if item:
            q_asr.put(item)


redo_active = set()      # архивные файлы, которые сейчас перераспознаются
redo_done = {"n": 0}


def redo_na_titr(p):
    """«На титр»: заново распознать, вычитать, перезаписать .srt и _титры.mp4 в Готово."""
    src = Path(p)
    outdir = at.WATCH / at.OUTDIR_NAME
    if rg_protected(p):
        log.info("перераспознать «На титр»: титры правили/отсмотрели люди, не трогаю: %s", p)
        return
    P["asr"] = dict(file=src.name, root=None, t0=time.time(), progress=0.0, audio=0.0, waiting=True, redo=True)
    try:
        wait_gpu()
        P["asr"]["waiting"] = False
        set_state("running", "Перераспознавание «На титр»")
        try:
            at.process(src, outdir, at.load_glossary())
            redo_done["n"] += 1
            log.info("перераспознать «На титр» готово: %s", src.name)
        finally:
            gpu.release()
    except Exception as ex:
        gpu.release()
        log.error("перераспознать «На титр» %s: %s\n%s", src.name, ex, traceback.format_exc())
    finally:
        P["asr"] = None


# ───────── очередь «На титр» и общий замок GPU ─────────
_na = [0.0, False]


def na_pending():
    if time.time() - _na[0] < 10:
        return _na[1]
    v = False
    try:
        outdir = at.WATCH / at.OUTDIR_NAME
        fails, _ = at.failed_db()
        for p in at.WATCH.iterdir():
            if not p.is_file() or p.suffix.lower() not in at.VIDEO_EXT:
                continue
            if (outdir / f"{p.stem}_титры.mp4").exists():
                continue
            if fails.get(p.name) == at.sig(p):
                continue
            v = True
            break
    except Exception:
        v = False
    _na[0], _na[1] = time.time(), v
    return v


class GpuLock:
    def __init__(self):
        self.f = open(BASE / "autotitr.lock", "a+")
        self.held = False

    def try_acquire(self):
        try:
            self.f.seek(0)
            msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
            self.held = True
            return True
        except OSError:
            return False

    def release(self):
        if self.held:
            try:
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            self.held = False


gpu = GpuLock()


def set_state(s, text):
    P["state"], P["state_text"] = s, text


def wait_gpu():
    t0 = time.time()
    while True:
        if na_pending() and time.time() - t0 < 7200:
            set_state("yield", "Уступаю очередь «На титр»: там есть работа")
            time.sleep(10)
            continue
        if gpu.try_acquire():
            return
        set_state("wait_gpu", "Жду видеокарту (идёт обработка «На титр»)")
        time.sleep(8)


# ───────── распознавание (пакетный режим faster-whisper, те же параметры, что у «На титр») ─────────
_pipe = [None]
_glos = [0.0, []]


def get_glossary():
    if time.time() - _glos[0] > 600:
        _glos[1] = at.load_glossary()
        _glos[0] = time.time()
    return _glos[1]


def _transcribe_seq(model, item):
    glossary = get_glossary()
    pg = at.prompt_glossary(glossary) if glossary else []
    prompt = ("Термины и имена: " + ", ".join(pg) + ".") if pg else None
    segs, info = model.transcribe(
        str(item["wav"]), language="ru", beam_size=5, vad_filter=True,
        vad_parameters=dict(min_silence_duration_ms=400, speech_pad_ms=200),
        word_timestamps=True, condition_on_previous_text=False, initial_prompt=prompt)
    total = float(info.duration or item["dur"] or 1)
    words = []
    for s in segs:
        P["asr"]["progress"] = max(0.0, min(0.97, float(s.end) / total))
        words += af.seg_words(s)
    try:
        words, holes, added = af.refill(model, item["wav"], words, log=log.info)
        if added:
            log.info("дозаполнено слов: %d (дыр в речи: %d) — %s", added, holes, item["name"])
    except Exception as ex:
        log.warning("дозаполнение не удалось (%s): %s", item["name"], ex)
    return words


def transcribe(item):
    model = at.get_model()
    if _pipe[0] is None:
        from faster_whisper import BatchedInferencePipeline
        _pipe[0] = BatchedInferencePipeline(model=model)
    # без initial_prompt: в пакетном режиме подсказка заставляла модель пропускать реплики;
    # словарь применяется на вычитке DeepSeek
    if at.cfg.archive_sequential():
        # config.ini [архив] режим_распознавания = последовательный: как в «На титр», с подсказкой из словаря
        return _transcribe_seq(model, item)
    segs, info = _pipe[0].transcribe(
        str(item["wav"]), language="ru", beam_size=5, batch_size=BATCH_SIZE, vad_filter=True,
        vad_parameters=dict(min_silence_duration_ms=400, speech_pad_ms=200),
        word_timestamps=True, condition_on_previous_text=False)
    total = float(info.duration or item["dur"] or 1)
    words = []
    for s in segs:
        P["asr"]["progress"] = max(0.0, min(0.97, float(s.end) / total))
        words += af.seg_words(s)
    # дозаполнение: речь (VAD) без слов распознаём заново последовательно
    try:
        words, holes, added = af.refill(model, item["wav"], words, log=log.info)
        if added:
            log.info("дозаполнено слов: %d (дыр в речи: %d) — %s", added, holes, item["name"])
    except Exception as ex:
        log.warning("дозаполнение не удалось (%s): %s", item["name"], ex)
    return words


def asr_loop():
    while True:
        item = q_asr.get()
        p = item["path"]
        P["asr"] = dict(file=item["name"], root=item["root"], t0=time.time(), progress=0.0, audio=item["dur"], waiting=True)
        try:
            wait_gpu()
            P["asr"]["waiting"] = False
            P["asr"]["t0"] = time.time()
            set_state("running", "Идёт обработка")
            if first_asr_t[0] is None:
                first_asr_t[0] = time.time()
            try:
                t = time.time()
                words = transcribe(item)
                item["asr_sec"] = time.time() - t
            finally:
                gpu.release()
            log.info("распознано: %s — слов %d, аудио %.0f с, %.0f с (×%.1f)", item["name"], len(words), item["dur"], item["asr_sec"], item["dur"] / max(0.1, item["asr_sec"]))
            item["words"] = words
            item["lang_windows"] = []
            if words:
                try:
                    item["lang_windows"] = lc.audio_lang(at.get_model(), item["wav"])
                except Exception as ex:
                    log.warning("определение языка %s не удалось: %s", item["name"], ex)
            P["asr"] = None
            q_ds.put(item)
        except Exception as ex:
            gpu.release()
            P["asr"] = None
            log.error("распознавание %s: %s\n%s", item["name"], ex, traceback.format_exc())
            try:
                item["wav"].unlink()
            except OSError:
                pass
            retry_or_fail(p, f"сбой распознавания: {type(ex).__name__}: {str(ex)[:120]}", delay=300)
            time.sleep(5)
        finally:
            if not P["asr"]:
                set_state("idle" if q_asr.empty() else "running", "Ожидаю следующий файл")


# ───────── вычитка DeepSeek + запись .srt ─────────
_orig_ds_call = at.ds_call


def _sanitize(s):
    k = _key_cache[0]
    if k:
        s = s.replace(k, "***")
    return re.sub(r"sk-[A-Za-z0-9]{8,}", "sk-***", s)[:300]


class NoMoney(Exception):
    pass


def is_no_money(ex):
    r = getattr(ex, "response", None)
    code = getattr(r, "status_code", None)
    body = ""
    try:
        body = (r.text or "")[:500] if r is not None else ""
    except Exception:
        pass
    t = (str(ex) + " " + body).lower()
    return code == 402 or "insufficient balance" in t or "insufficient_balance" in t


def ds_call(key, items, glossary):
    with L:
        if ds.get("no_money") and time.time() - ds.get("no_money_ts", 0) < NOMONEY_RETRY - 5:
            raise NoMoney("пауза: нет денег")
    _key_cache[0] = key
    t = time.time()
    with L:
        ds["calls"] += 1
        ds["inflight"] = True
        ds["inflight_since"] = t
        ds["last_ts"] = t
    try:
        r = _orig_ds_call(key, items, glossary)
        dt = time.time() - t
        with L:
            ds.update(no_money=False, ok=ds["ok"] + 1, consec_err=0, last_ok_ts=time.time(), last_ts=time.time(),
                      last_result=f"OK · {len(items)} фрагм. · {dt:.1f} с", state="ok")
            if P.get("ds"):
                P["ds"]["done"] = P["ds"].get("done", 0) + 1
        return r
    except Exception as ex:
        if is_no_money(ex):
            with L:
                ds.update(err=ds["err"] + 1, last_ts=time.time(), last_result="НЕТ ДЕНЕГ", state="nomoney", no_money=True,
                          no_money_ts=time.time(), last_error="DeepSeek: закончились деньги на счёте (402 Insufficient Balance)",
                          last_error_ts=time.time())
            raise NoMoney("402")
        with L:
            msg = _sanitize(f"{type(ex).__name__}: {ex}")
            ds.update(err=ds["err"] + 1, consec_err=ds["consec_err"] + 1, last_ts=time.time(),
                      last_result="ОШИБКА", last_error=msg, last_error_ts=time.time(),
                      state="down" if ds["consec_err"] + 1 >= 3 else "error")
        raise
    finally:
        with L:
            ds["inflight"] = False


at.ds_call = ds_call


def write_srt_safely(p, cues, overwrite=False):
    out = Path(p).with_name(Path(p).stem + OUT_EXT)
    if out.exists() and not overwrite:
        log.info("титры уже есть, не трогаю: %s", out)
        return False
    if out.exists() and rg_protected(p):
        log.info("титры правили/отсмотрели люди, не перезаписываю: %s", out)
        return False
    with L:
        _counter[0] += 1
        n = _counter[0]
    local = BWORK / f"{os.getpid()}_{n}.srt"
    at.write_srt(cues, local)
    part = out.with_name(out.name + ".part")
    inflight = jload(INFLIGHT, [])
    inflight.append(str(part))
    jsave(INFLIGHT, inflight)
    try:
        shutil.copyfile(local, part)
        if part.stat().st_size != local.stat().st_size:
            raise OSError("размер .srt после копирования не совпал")
        os.replace(part, out)
    finally:
        try:
            if part.exists():
                part.unlink()
        except OSError:
            pass
        try:
            local.unlink()
        except OSError:
            pass
        inflight = [x for x in jload(INFLIGHT, []) if x != str(part)]
        jsave(INFLIGHT, inflight)
    return True


def finish(item):
    p = item["path"]
    words = item["words"]
    if not words:
        mark_failed(p, "nospeech", "речь не обнаружена")
        return
    try:
        raw_text = " ".join(w[2] for w in words)
        not_ru, desc = lc.judge(raw_text, item.get("lang_windows"))
        log.info("язык: %s — %s", item["name"], desc)
        if not_ru:
            if item.get("redo"):
                with L:
                    redo_active.discard(p)
            mark_failed(p, "not_russian", desc)
            return
    except Exception as ex:
        log.warning("проверка языка %s не удалась, обрабатываю как русский: %s", item["name"], ex)
    glossary = get_glossary()
    cues = at.build_cues(words, item["line_max"])
    texts = [c[2] for c in cues]
    P["ds"] = dict(file=item["name"], root=item["root"], t0=time.time(), done=0, total=math.ceil(len(texts) / at.BATCH), redo=bool(item.get("redo")))
    delay = 30
    while True:
        if not at.load_key():
            with L:
                ds.update(state="down", last_error="API-ключ DeepSeek не найден", last_error_ts=time.time())
            log.error("DeepSeek: ключ не найден, жду %d с", delay)
            time.sleep(delay)
            delay = min(delay * 2, 300)
            continue
        ok0 = ds["ok"]
        P["ds"]["done"] = 0
        t_try = time.time()
        fixed = at.proofread(texts, glossary)
        if ds.get("no_money") or ds.get("no_money_ts", 0) >= t_try:
            log.error("DeepSeek: закончились деньги на счёте — обработка на паузе, повтор через %d с (%s ждёт)", NOMONEY_RETRY, item["name"])
            P["ds"]["waiting"] = True
            P["ds"]["no_money"] = True
            set_state("nomoney", "DeepSeek: закончились деньги — пауза")
            time.sleep(NOMONEY_RETRY)
            with L:
                ds["no_money_ts"] = 0
            continue
        if P["state"] == "nomoney":
            set_state("running", "Идёт обработка")
        P["ds"]["no_money"] = False
        if ds["ok"] - ok0 == 0:
            log.warning("DeepSeek не отвечает — файл %s ждёт вычитки, повтор через %d с", item["name"], delay)
            P["ds"]["waiting"] = True
            time.sleep(delay)
            delay = min(delay * 2, 300)
            continue
        break
    P["ds"]["waiting"] = False
    # лимит символов в титре мог поменяться в settings.ini, пока файл ждал вычитки
    line_max = at.load_line_max()
    cues = at.finalize_cues([[c[0], c[1], f, c[3] if len(c) > 3 else None] for c, f in zip(cues, fixed)], line_max)
    wrote = write_srt_safely(p, cues, overwrite=bool(item.get("redo")))
    now = time.time()
    with L:
        if item.get("redo"):
            redo_active.discard(p)
            redo_done["n"] += 1
            log.info("перераспознать: перезаписан %s", Path(p).stem + OUT_EXT)
        done_session[p] = (now, item["dur"])
        if p in inv:
            inv[p]["has_srt"] = True
        hist.append((now, item["dur"], item.get("asr_sec", 0.0)))
        if len(hist) > 200:
            del hist[:100]
        attempts.pop(p, None)
        claimed.discard(p)
    log.info("=== готово: %s | титров %d | аудио %.0f с", item["name"], len(cues), item["dur"])


def finisher():
    while True:
        item = q_ds.get()
        try:
            finish(item)
        except Exception as ex:
            log.error("запись/вычитка %s: %s\n%s", item["name"], ex, traceback.format_exc())
            retry_or_fail(item["path"], f"сбой записи титров: {type(ex).__name__}: {str(ex)[:120]}", delay=300)
        finally:
            P["ds"] = None
            try:
                item["wav"].unlink()
            except OSError:
                pass


# ───────── статус для окна ─────────
def make_status():
    now = time.time()
    with L:
        folders = []
        rem_audio = 0.0
        known = 0
        remaining_n = 0
        bps = {}
        for ri in range(len(ROOTS)):
            sz = sum(v[0] for p, v in durs.items() if inv.get(p, {}).get("root") == ri)
            dd = sum(v[2] for p, v in durs.items() if inv.get(p, {}).get("root") == ri)
            bps[ri] = (sz / dd) if dd > 0 else 2.0e6
        cnt = [dict(total=0, done=0, errors=0, nospeech=0, not_russian=0, remaining=0, done_session=0, excluded=0) for _ in ROOTS]
        for p, e in inv.items():
            c = cnt[e["root"]]
            if e.get("excluded"):
                c["excluded"] += 1
                continue
            c["total"] += 1
            f = failed.get(p)
            if e["has_srt"]:
                c["done"] += 1
            elif f and f.get("sig") == sig(e):
                c["errors" if f["kind"] == "error" else ("not_russian" if f["kind"] == "not_russian" else "nospeech")] += 1
            else:
                c["remaining"] += 1
                remaining_n += 1
                v = durs.get(p)
                if v and v[0] == e["size"]:
                    rem_audio += v[2]
                    known += 1
                else:
                    rem_audio += e["size"] / bps[e["root"]]
        for p in done_session:
            e = inv.get(p)
            if e:
                cnt[e["root"]]["done_session"] += 1
        for (name, path), c in zip(ROOTS, cnt):
            folders.append(dict(name=name, path=path, **c))
        tot = {k: sum(f[k] for f in folders) for k in ("total", "done", "errors", "nospeech", "not_russian", "remaining", "done_session", "excluded")}
        # скорость и оценка
        win = hist[-20:]
        eff_x = None
        asr_x = None
        files_per_h = None
        if len(win) >= 1 and first_asr_t[0]:
            t_start = hist[-21][0] if len(hist) > 20 else first_asr_t[0]
            span = win[-1][0] - t_start
            if span > 30:
                eff_x = sum(w[1] for w in win) / span
                files_per_h = len(win) / span * 3600
            sec_asr = sum(w[2] for w in win)
            if sec_asr > 0:
                asr_x = sum(w[1] for w in win) / sec_asr
        enough = len(hist) >= 3 and eff_x
        rate = eff_x if enough else DEFAULT_X
        eta_sec = (rem_audio / rate) if rate else None
        ds_c = dict(ds)
        asr = dict(P["asr"]) if P.get("asr") else None
        ext = dict(P["extract"]) if P.get("extract") else None
        dsp = dict(P["ds"]) if P.get("ds") else None
        st = dict(
            ts=now, pid=os.getpid(), started=T0, state=P["state"], state_text=P["state_text"],
            folders=folders, total=tot,
            current=dict(recognizing=asr, reading=ext, proofreading=dsp),
            deepseek=ds_c,
            speed=dict(eff_x=eff_x, asr_x=asr_x, files_per_hour=files_per_h, session_files=len(done_session),
                       session_audio_h=sum(v[1] for v in done_session.values()) / 3600.0, enough=bool(enough), default_x=DEFAULT_X),
            eta=dict(remaining_audio_h=rem_audio / 3600.0, seconds=eta_sec, finish_at=(now + eta_sec) if eta_sec else None,
                     known_files=known, remaining_files=remaining_n, precise=bool(enough)),
            scan=dict(scan_info),
            na_titr=dict(pending=_na[1]),
            redo=dict(queued=redo_q_len(), active=len(redo_active), done=redo_done["n"],
                      current=bool((asr and asr.get("redo")) or (dsp and dsp.get("redo")))),
        )
    return st


def redo_q_len():
    try:
        return rq.queue_len()
    except Exception:
        return 0


def status_writer():
    while True:
        try:
            jsave(STATUS, make_status())
        except Exception as ex:
            log.error("статус: %s", ex)
        time.sleep(2)


# ───────── остановка и баланс ─────────
def stop_watch():
    while True:
        if STOP.exists():
            log.info("=== остановлено из окна статуса (флаг %s) ===", STOP.name)
            try:
                set_state("stopped", "Остановлено")
                jsave(STATUS, make_status())
            except Exception:
                pass
            os._exit(0)
        time.sleep(2)


def balance_watch():
    import requests
    while True:
        try:
            key = at.load_key()
            if key:
                r = requests.get("https://api.deepseek.com/user/balance", headers={"Authorization": f"Bearer {key}"}, timeout=30)
                if r.ok:
                    j = r.json()
                    infos = j.get("balance_infos") or []
                    txt = ", ".join(f'{b.get("total_balance")} {b.get("currency")}' for b in infos) or "—"
                    with L:
                        ds["balance"] = dict(available=bool(j.get("is_available")), total=txt, currency="", ts=time.time())
                        if j.get("is_available") and ds.get("no_money"):
                            ds["no_money_ts"] = 0
        except Exception as ex:
            log.warning("баланс DeepSeek: %s", _sanitize(type(ex).__name__))
        time.sleep(600)


# ───────── запуск ─────────
def set_low_priority():
    try:
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x00004000)  # BELOW_NORMAL
    except Exception:
        pass


def main():
    lockf = open(BASE / "backlog.lock", "a+")
    try:
        lockf.seek(0)
        msvcrt.locking(lockf.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        return                         # уже запущен
    if STOP.exists():
        return                         # остановлено из окна — ждём кнопку «Запустить обработчик»
    set_low_priority()
    log.info("=== backlog запущен, pid %d ===", os.getpid())
    # хвосты прошлого запуска
    for part in jload(INFLIGHT, []):
        try:
            Path(part).unlink()
        except OSError:
            pass
    jsave(INFLIGHT, [])
    for f in BWORK.glob("*"):
        try:
            f.unlink()
        except OSError:
            pass
    for target in (stop_watch, balance_watch, scanner, durscan, status_writer, extractor, finisher):
        threading.Thread(target=target, daemon=True, name=target.__name__).start()
    set_state("running", "Идёт обработка")
    while True:
        try:
            asr_loop()
        except Exception as ex:
            log.error("asr_loop упал: %s\n%s", ex, traceback.format_exc())
            time.sleep(10)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--redo":
        sys.exit(rq.cli(sys.argv[2:]))
    main()