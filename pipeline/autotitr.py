# -*- coding: utf-8 -*-
"""
autotitr — автоматические русские титры.
Берёт видео из папки WATCH, распознаёт речь (faster-whisper large-v3, GPU),
вычитывает текст через DeepSeek, кладёт в WATCH\Готово:
    <имя>.srt            — файл титров (UTF-8)
    <имя>_титры.mp4      — копия видео со вшитыми титрами
Оригиналы не изменяются и не удаляются.
"""
import os, sys, re, json, time, glob, shutil, difflib, subprocess, logging, argparse, traceback
from pathlib import Path

BASE = Path(__file__).resolve().parent
# Папка «На титр»: сюда кладут видео, сюда же пишутся результаты (Готово\). Пример пути — переопределяется переменной AUTOTITR_WATCH.
WATCH = Path(os.environ.get("AUTOTITR_WATCH", r"\\video\H\На титр"))
OUTDIR_NAME = "Готово"
WORK = BASE / "work"
STATE = BASE / "state"
LOGDIR = BASE / "logs"
MODEL_DIR = BASE / "models" / "large-v3"
FFMPEG = os.environ.get("AUTOTITR_FFMPEG", r"C:\Program Files\FFmpeg\bin\ffmpeg.exe")
FFPROBE = os.environ.get("AUTOTITR_FFPROBE", str(Path(FFMPEG).with_name("ffprobe.exe")))
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".mxf", ".mpg", ".mpeg", ".ts", ".m2ts", ".m4v", ".wmv", ".webm", ".flv", ".mts"}
DEEPSEEK_URL = "https://api.deepseek.com/chat/completions"
DEEPSEEK_MODEL = "deepseek-chat"
BATCH = 40
MAX_LINES = 2
MIN_DUR, MAX_DUR = 1.0, 7.0
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

for d in (WORK, STATE, LOGDIR):
    d.mkdir(parents=True, exist_ok=True)

log = logging.getLogger("autotitr")
log.setLevel(logging.INFO)
_fh = logging.FileHandler(LOGDIR / "autotitr.log", encoding="utf-8")
_fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
log.addHandler(_fh)
if sys.stdout and sys.stdout.isatty() or os.environ.get("AUTOTITR_CONSOLE"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    _sh = logging.StreamHandler(sys.stdout)
    _sh.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    log.addHandler(_sh)


# ───────────────────────── утилиты ─────────────────────────
def run(cmd, **kw):
    return subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          creationflags=NOWIN, **kw)


def load_key():
    k = os.environ.get("DEEPSEEK_API_KEY")
    if k:
        return k.strip()
    envf = BASE / ".env"
    if envf.exists():
        for line in envf.read_text(encoding="utf-8-sig").splitlines():
            m = re.match(r"\s*DEEPSEEK_API_KEY\s*=\s*(.+?)\s*$", line)
            if m:
                return m.group(1).strip().strip('"').strip("'")
    kt = Path(os.environ.get("DEEPSEEK_KEY_FILE", r"C:\deepseek\key.txt"))   # файл с одним ключом, вне репозитория
    if kt.exists():
        v = kt.read_text(encoding="utf-8-sig").strip()
        if v:
            return v
    ct = Path.home() / ".deepseek" / "config.toml"
    if ct.exists():
        txt = ct.read_text(encoding="utf-8-sig")
        m = re.search(r"\[providers\.deepseek\]\s*\r?\napi_key\s*=\s*\"([^\"]+)\"", txt) or re.search(r"^api_key\s*=\s*\"([^\"]+)\"", txt, re.M)
        if m:
            return m.group(1)
    return None

def load_glossary():
    """Основной словарь: \\video\\H\\На титр\\словарь.txt (его правят все, кто кладёт видео).
    Дополнительно, если есть, подмешивается glossary.txt рядом со скриптом.
    Пустые строки и строки, начинающиеся с #, пропускаются. Списки объединяются, без повторов.
    Файл словаря не обрабатывается как видео и никогда не перемещается и не удаляется.
    """
    paths = [WATCH / "словарь.txt", BASE / "glossary.txt"]
    seen, out = set(), []
    used = []
    for p in paths:
        if not p.exists():
            continue
        try:
            lines = p.read_text(encoding="utf-8-sig").splitlines()
        except OSError as ex:
            log.warning("не удалось прочитать словарь %s: %s", p, ex)
            continue
        used.append(str(p))
        for raw in lines:
            w = raw.strip()
            if not w or w.startswith("#"):
                continue
            key = w.casefold()
            if key not in seen:
                seen.add(key)
                out.append(w)
    if out:
        log.info("словарь: %d записей (%s)", len(out), "; ".join(used))
    elif used:
        log.info("словарь пуст (только комментарии): %s", "; ".join(used))
    return out


SETTINGS = BASE / "settings.ini"
DEFAULT_LINE_MAX = 75
_settings_warned = set()


NEW_KEYS = ("макс_символов_в_титре", "max_chars_per_cue", "cue_max")
OLD_KEYS = ("макс_символов_в_строке", "max_chars_per_line", "line_max")


def load_line_max(default=DEFAULT_LINE_MAX):
    """settings.ini → [титры] макс_символов_в_титре (по умолчанию 75).
    Лимит — на ВЕСЬ титр (все строки вместе, перенос строки считается пробелом).
    Старый ключ макс_символов_в_строке читается как запасной.
    Читается заново при обработке каждого видео. Если файла или параметра нет — 75.
    Допустимо 10–200, иначе берётся значение по умолчанию."""
    try:
        txt = SETTINGS.read_text(encoding="utf-8-sig")
    except OSError:
        return default
    found = {}
    for raw in txt.splitlines():
        line = raw.strip()
        if not line or line[0] in ";#[" or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip().lower().replace(" ", "_")
        v = v.split(";", 1)[0].split("#", 1)[0].strip()
        if k in NEW_KEYS and "new" not in found:
            found["new"] = v
        elif k in OLD_KEYS and "old" not in found:
            found["old"] = v
    for which in ("new", "old"):
        if which not in found:
            continue
        v = found[which]
        try:
            n = int(v)
        except ValueError:
            n = 0
        if 10 <= n <= 200:
            return n
        if v not in _settings_warned:
            _settings_warned.add(v)
            log.warning("settings.ini: неверное значение лимита символов в титре «%s», используется %d", v, default)
        return default
    return default

def probe(path):
    r = run([FFPROBE, "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)])
    j = json.loads(r.stdout.decode("utf-8", "replace") or "{}")
    v = next((s for s in j.get("streams", []) if s.get("codec_type") == "video"), None)
    has_audio = any(s.get("codec_type") == "audio" for s in j.get("streams", []))
    w = h = 0
    if v:
        w, h = int(v.get("width", 0)), int(v.get("height", 0))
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
    return w, h, has_audio


def fmt_ts(t):
    t = max(0.0, t)
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


# ───────────────────────── распознавание ─────────────────────────
HALLU = re.compile(r"(субтитры\s+(сделал|создавал|подогнал|делал)|редактор субтитров|корректор\s+[а-я]\.|"
                   r"продолжение следует|спасибо за просмотр|подписывайтесь на канал|dimatorzok|amara\.org)", re.I)


def setup_cuda_dlls():
    sp = Path(sys.prefix) / "Lib" / "site-packages" / "nvidia"
    for sub in ("cublas", "cudnn", "cuda_nvrtc"):
        b = sp / sub / "bin"
        if b.exists():
            os.environ["PATH"] = str(b) + os.pathsep + os.environ["PATH"]
            try:
                os.add_dll_directory(str(b))
            except Exception:
                pass


_model = None


def get_model():
    global _model
    if _model is None:
        setup_cuda_dlls()
        from faster_whisper import WhisperModel
        t = time.time()
        src = str(MODEL_DIR) if (MODEL_DIR / "model.bin").exists() else "large-v3"
        _model = WhisperModel(src, device="cuda", compute_type="float16")
        log.info("модель large-v3 загружена на GPU за %.1f с", time.time() - t)
    return _model


def transcribe(wav, glossary):
    model = get_model()
    prompt = ("Термины и имена: " + ", ".join(glossary) + ".") if glossary else None
    segs, info = model.transcribe(
        str(wav), language="ru", beam_size=5, vad_filter=True,
        vad_parameters=dict(min_silence_duration_ms=400, speech_pad_ms=200),
        word_timestamps=True, condition_on_previous_text=False, initial_prompt=prompt)
    import asr_fix as af
    words = []
    for s in segs:
        words += af.seg_words(s)
    try:
        words, holes, added = af.refill(model, wav, words, log=log.info)
        if added:
            log.info("дозаполнено слов: %d (дыр в речи: %d)", added, holes)
    except Exception as ex:
        log.warning("дозаполнение не удалось: %s", ex)
    log.info("распознано слов: %d, длительность аудио %.1f с", len(words), info.duration)
    return words


# ───────────────────────── нарезка на титры ─────────────────────────
def build_cues(words, max_chars):
    cues, cur = [], []

    def flush():
        if cur:
            cues.append([cur[0][0], cur[-1][1], " ".join(w[2] for w in cur), list(cur)])
            cur.clear()

    for i, w in enumerate(words):
        if cur:
            text_len = len(" ".join(x[2] for x in cur)) + 1 + len(w[2])
            gap = w[0] - cur[-1][1]
            if text_len > max_chars or gap > 0.8 or (w[1] - cur[0][0]) > MAX_DUR:
                flush()
        cur.append(w)
        txt = " ".join(x[2] for x in cur)
        dur = w[1] - cur[0][0]
        nxt_gap = (words[i + 1][0] - w[1]) if i + 1 < len(words) else 99
        end_sent = bool(re.search(r"[.!?…]$", w[2]))
        end_comma = bool(re.search(r"[,;:—–-]$", w[2]))
        if (end_sent and (len(txt) >= 25 or nxt_gap > 0.4)) or (end_comma and (len(txt) >= int(max_chars * 0.7) or dur >= 5.0)):
            flush()
    flush()
    return cues


def split_text(text, start, end, max_chars):
    """Разбивает слишком длинный текст на несколько титров, время — пропорционально символам."""
    if len(text) <= max_chars:
        return [[start, end, text]]
    n = len(text)
    mid = n / 2
    best, bestscore = None, 1e9
    for m in re.finditer(r" ", text):
        p = m.start()
        score = abs(p - mid) - (n * 0.15 if text[p - 1] in ",.;:!?…" else 0)
        if score < bestscore:
            best, bestscore = p, score
    if best is None:
        return [[start, end, text]]
    a, b = text[:best].strip(), text[best:].strip()
    tm = start + (end - start) * len(a) / max(1, len(a) + len(b))
    return split_text(a, start, tm, max_chars) + split_text(b, tm, end, max_chars)


def _norm(w):
    return re.sub(r"[^\w]", "", w.lower())


def split_text_words(text, start, end, max_chars, words):
    """Как split_text, но место разреза по времени берётся из пословных таймкодов распознавания.
    words — слова исходного (до вычитки) титра: [(начало, конец, слово), ...].
    Если слова не сопоставляются с текстом — время пропорционально символам."""
    import difflib
    text = text.strip()
    if len(text) <= max_chars or " " not in text:
        return [[start, end, text]]
    toks = text.split(" ")
    n = len(text)
    best, bestscore = None, 1e9
    for k in range(1, len(toks)):
        left = " ".join(toks[:k])
        score = abs(len(left) - n / 2) - (n * 0.15 if left[-1:] in ",.;:!?…" else 0)
        if score < bestscore:
            best, bestscore = k, score
    a, b = " ".join(toks[:best]), " ".join(toks[best:])
    tm = None
    la, ra = None, None
    if words and len(words) >= 2:
        ow = [_norm(w[2]) for w in words]
        tt = [_norm(t) for t in toks]
        mp = {}
        for blk in difflib.SequenceMatcher(None, ow, tt, autojunk=False).get_matching_blocks():
            for j in range(blk.size):
                mp[blk.b + j] = blk.a + j
        before = [mp[j] for j in range(best) if j in mp]
        after = [mp[j] for j in range(best, len(toks)) if j in mp]
        if before and after and max(before) < min(after):
            i_last, i_first = max(before), min(after)
            tm = (words[i_last][1] + words[i_first][0]) / 2
            la, ra = words[:i_last + 1], words[i_first:]
        elif before:
            i_last = max(before)
            tm = words[i_last][1]
            la, ra = words[:i_last + 1], words[i_last + 1:]
        elif after:
            i_first = min(after)
            tm = words[i_first][0]
            la, ra = words[:i_first], words[i_first:]
    if tm is None or not (start + 0.05 < tm < end - 0.05):
        tm = start + (end - start) * len(a) / max(1, len(a) + len(b))
        la = ra = None
    return split_text_words(a, start, tm, max_chars, la) + split_text_words(b, tm, end, max_chars, ra)


WRAP_OVER = 42   # титр длиннее этого переносится на 2 примерно равные строки (только для отображения)


def wrap_lines(text, wrap_over=WRAP_OVER):
    """Переносит титр на 2 примерно равные строки, если он длиннее wrap_over символов.
    Перенос только по пробелу; слишком длинное слово не режется."""
    text = text.strip()
    if len(text) <= wrap_over:
        return text
    best, bs = None, 1e9
    for m in re.finditer(r" ", text):
        p = m.start()
        a_, b_ = text[:p], text[p + 1:]
        sc = abs(len(a_) - len(b_))
        # если можно, обе строки не длиннее wrap_over
        if len(a_) > wrap_over or len(b_) > wrap_over:
            sc += 1000
        if text[p - 1] in ",.;:!?…":
            sc -= 6
        if sc < bs:
            best, bs = p, sc
    if best is None:
        return text
    return text[:best].strip() + "\n" + text[best:].strip()


def cue_len(text):
    """Длина титра целиком: все строки вместе, перенос строки считается пробелом."""
    return len(re.sub(r"\s+", " ", text).strip())


def finalize_cues(cues, cue_max):
    """cues: [начало, конец, текст] или [начало, конец, текст, слова].
    Гарантия: весь титр (все строки вместе) не длиннее cue_max символов, в титре не больше MAX_LINES строк.
    Слишком длинные титры делятся на несколько по границам слов, время — по пословным таймкодам."""
    out = []
    for c in cues:
        s, e, t = c[0], c[1], c[2]
        words = c[3] if len(c) > 3 else None
        t = re.sub(r"\s+", " ", t).strip()
        if not t:
            continue
        if len(t) <= cue_max:
            out.append([s, e, t])
            continue
        for ps, pe, pt in split_text_words(t, s, e, cue_max, words):
            if len(pt) <= cue_max:
                out.append([ps, pe, pt])
            else:
                out.extend(split_text(pt, ps, pe, cue_max))
    # тайминги: минимум MIN_DUR, небольшой хвост, без наложений
    for i, c in enumerate(out):
        nxt = out[i + 1][0] if i + 1 < len(out) else c[1] + 10
        c[1] = max(c[1] + 0.15, c[0] + MIN_DUR)
        c[1] = min(c[1], nxt - 0.04)
        if c[1] <= c[0]:
            c[1] = c[0] + 0.3
    # слишком короткие титры (после деления) склеиваем со следующим, только если влезает в лимит титра
    merged = []
    i = 0
    while i < len(out):
        c = out[i]
        if i + 1 < len(out) and c[1] - c[0] < 1.2:
            n = out[i + 1]
            joined = c[2] + " " + n[2]
            if n[0] - c[1] < 0.5 and n[1] - c[0] <= MAX_DUR and len(joined) <= cue_max:
                merged.append([c[0], n[1], joined])
                i += 2
                continue
        merged.append(c)
        i += 1
    return [(s, e, wrap_lines(t)) for s, e, t in merged]

def write_srt(cues, path):
    with open(path, "w", encoding="utf-8", newline="\r\n") as f:
        for i, (s, e, t) in enumerate(cues, 1):
            f.write(f"{i}\n{fmt_ts(s)} --> {fmt_ts(e)}\n{t}\n\n")


# ───────────────────────── вычитка DeepSeek ─────────────────────────
SYSTEM = (
    "Ты — корректор русских субтитров, полученных автоматическим распознаванием речи. "
    "Тебе дают нумерованные фрагменты титров одного ролика по порядку. Исправь ТОЛЬКО: ошибки распознавания "
    "(неверно услышанные слова, если по контексту очевидно, что должно быть), орфографию, пунктуацию, "
    "заглавные/строчные буквы, слитное/раздельное написание. СТРОГО запрещено: перефразировать, менять порядок слов, "
    "добавлять или убирать смысл, переносить слова между фрагментами, объединять или разделять фрагменты. "
    "Не удаляй слова-паразиты и повторы, если они есть в речи (это дословные титры). Числа оставляй как в тексте. "
    "Фрагменты могут обрываться посреди предложения — тогда не ставь точку в конце фрагмента и не начинай следующий "
    "с заглавной, если предложение продолжается. Ответ — только JSON вида "
    '{"items":[{"id":1,"text":"..."}, ...]} с теми же id, в том же порядке, ровно столько же элементов, сколько во входе.'
)


def ds_call(key, items, glossary):
    import requests
    user = {"items": [{"id": i, "text": t} for i, t in items]}
    sys_msg = SYSTEM
    if glossary:
        sys_msg += " Правильное написание терминов и имён: " + ", ".join(glossary) + "."
    body = {"model": DEEPSEEK_MODEL, "temperature": 0.1, "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": sys_msg},
                         {"role": "user", "content": json.dumps(user, ensure_ascii=False)}]}
    r = requests.post(DEEPSEEK_URL, headers={"Authorization": f"Bearer {key}"}, json=body, timeout=180)
    r.raise_for_status()
    data = json.loads(r.json()["choices"][0]["message"]["content"])
    return data["items"]


def sane(raw, fixed):
    if not isinstance(fixed, str) or not fixed.strip():
        return False
    a, b = raw.lower(), fixed.lower()
    if len(b) > len(a) * 1.4 + 10 or len(b) < len(a) * 0.6 - 10:
        return False
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.6


def proofread(texts, glossary):
    """texts: list[str] -> list[str] той же длины. Откат на исходник при любом сбое."""
    key = load_key()
    if not key:
        log.warning("DeepSeek API-ключ не найден — вычитка пропущена")
        return list(texts)
    result = list(texts)
    changed = 0
    for off in range(0, len(texts), BATCH):
        idx = list(range(off, min(off + BATCH, len(texts))))
        items = [(n + 1, texts[i].replace("\n", " ")) for n, i in enumerate(idx)]
        ok = None
        for attempt in range(3):
            try:
                resp = ds_call(key, items, glossary)
                if (len(resp) == len(items) and [int(x["id"]) for x in resp] == [i for i, _ in items]):
                    ok = resp
                    break
                log.warning("DeepSeek: несовпадение числа/порядка (%d≠%d), попытка %d", len(resp), len(items), attempt + 1)
            except Exception as ex:
                log.warning("DeepSeek: ошибка %s, попытка %d", type(ex).__name__, attempt + 1)
                time.sleep(3 * (attempt + 1))
        if ok is None:
            log.warning("DeepSeek: пачка %d–%d оставлена без правок", idx[0] + 1, idx[-1] + 1)
            continue
        for n, i in enumerate(idx):
            f = ok[n]["text"]
            if sane(texts[i], f):
                f = re.sub(r"\s+", " ", f).strip()
                if f != texts[i].replace("\n", " "):
                    changed += 1
                    log.info("  правка: «%s» → «%s»", texts[i].replace("\n", " "), f)
                result[i] = f
            else:
                log.warning("  правка отклонена (слишком сильное отличие): «%s» ⇒ «%s»", texts[i], f)
    log.info("вычитка: изменено титров %d из %d", changed, len(texts))
    return result


# ───────────────────────── видео ─────────────────────────
def burn(src, srt, dst, w, h, line_max):
    jobsrt = WORK / "job.srt"
    shutil.copyfile(srt, jobsrt)
    # размер шрифта в шкале libass (PlayResY=288) так, чтобы строка line_max символов влезала в 90% ширины
    # Подложка как на эталоне METR12 (запрос 09.12.2026): полупрозрачный серый прямоугольник
    # за текстом (BorderStyle=4 — одна рамка на всю реплику, в т.ч. на две строки),
    # белый обычный Arial без обводки букв и без тени. Цвет рамки в BorderStyle=4 задаёт OutlineColour.
    # Титры — ПОД нижней плашкой «НОВОСТИ / ИМЯ»: плашка заканчивается ≈ 90.0% высоты кадра.
    # При прежнем кегле 16 двухстрочная подложка (≈11.5% высоты) налезала бы на плашку,
    # поэтому кегль 12: двухстрочная подложка ≈ 90.9–100% (зазор ~1% под плашкой),
    # однострочная ≈ 95.1–100%. Строчных букв ≈ 1.9% высоты (в эталоне ≈ 1.8%).
    # MarginV маленький, чтобы подложка была у нижнего края.
    frac = min(12 / 288, 0.9 * w / (0.52 * line_max * h)) if w and h else 12 / 288
    fs = max(8, round(288 * frac))
    mv = 1
    box = "&H40767676"  # серый ≈ 118, прозрачность 0x40 → непрозрачность ≈ 75%
    style = (f"FontName=Arial,FontSize={fs},PrimaryColour=&H00FFFFFF,OutlineColour={box},"
             f"BackColour={box},BorderStyle=4,Outline=1,Shadow=0,Bold=0,Alignment=2,MarginV={mv}")
    vf = f"subtitles=job.srt:force_style='{style}'"
    tmp = WORK / "job_out.mp4"
    attempts = [
        ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "21", "-b:v", "0", "-pix_fmt", "yuv420p", "-c:a", "copy"],
        ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "21", "-b:v", "0", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k"],
        ["-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k"],
    ]
    last = ""
    for opts in attempts:
        if tmp.exists():
            tmp.unlink()
        cmd = [FFMPEG, "-nostdin", "-y", "-loglevel", "error", "-i", str(src), "-map", "0:v:0", "-map", "0:a?",
               "-vf", vf] + opts + ["-movflags", "+faststart", str(tmp)]
        r = run(cmd, cwd=str(WORK))
        if r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
            return tmp
        last = r.stderr.decode("utf-8", "replace")[-600:]
        log.warning("ffmpeg (%s) не удалось: %s", opts[1], last.replace("\n", " | "))
    raise RuntimeError("ffmpeg: " + last)


def stable(paths, wait=15):
    s1 = {p: (p.stat().st_size, p.stat().st_mtime) for p in paths}
    time.sleep(wait)
    ok = []
    for p in paths:
        try:
            st = p.stat()
            if (st.st_size, st.st_mtime) == s1[p] and time.time() - st.st_mtime > 30:
                with open(p, "rb") as f:
                    f.read(1024)
                ok.append(p)
        except OSError:
            pass
    return ok


def failed_db():
    p = STATE / "failed.json"
    try:
        return json.loads(p.read_text(encoding="utf-8")), p
    except Exception:
        return {}, p


def sig(p):
    st = p.stat()
    return f"{st.st_size}|{int(st.st_mtime)}"


def process(src, outdir, glossary):
    stem = src.stem
    out_srt = outdir / f"{stem}.srt"
    out_mp4 = outdir / f"{stem}_титры.mp4"
    try:
        import review_guard as _rg      # титры правили/отсмотрели люди — не перезаписываем
        if _rg.is_protected(src):
            raise RuntimeError("титры этого видео правили или отсмотрели люди (программа «Отсмотр титров»), не перезаписываю")
    except ImportError:
        pass
    t0 = time.time()
    log.info("=== начало: %s", src.name)
    w, h, has_audio = probe(src)
    if not has_audio:
        raise RuntimeError("в файле нет звуковой дорожки")
    # лимит символов на весь титр — из settings.ini (по умолчанию 75), перечитывается для каждого видео
    line_max = load_line_max()
    wav = WORK / "job.wav"
    if wav.exists():
        wav.unlink()
    r = run([FFMPEG, "-nostdin", "-y", "-loglevel", "error", "-i", str(src), "-map", "0:a:0", "-vn", "-ac", "1",
             "-ar", "16000", "-c:a", "pcm_s16le", str(wav)])
    if r.returncode != 0:
        raise RuntimeError("не удалось извлечь звук: " + r.stderr.decode("utf-8", "replace")[-300:])
    t1 = time.time()
    words = transcribe(wav, glossary)
    t2 = time.time()
    log.info("распознавание: %.1f с", t2 - t1)
    if not words:
        raise RuntimeError("речь не обнаружена")
    cues = build_cues(words, line_max)
    texts = [c[2] for c in cues]
    fixed = proofread(texts, glossary)
    t3 = time.time()
    cues = finalize_cues([[c[0], c[1], f, c[3] if len(c) > 3 else None] for c, f in zip(cues, fixed)], line_max)
    tmp_srt = WORK / "job_final.srt"
    write_srt(cues, tmp_srt)
    # размер шрифта вшитых титров — как раньше (расчёт от 42/28 символов), стиль не меняется
    mp4 = burn(src, tmp_srt, WORK / "x.mp4", w, h, 42 if w >= h else 28)
    t4 = time.time()
    # публикуем: сначала mp4 (через временное имя), srt последним — наличие mp4 = «обработано»
    srt_part = outdir / (stem + ".srt.part")
    mp4_part = outdir / (stem + "_титры.mp4.part")
    shutil.copyfile(tmp_srt, srt_part)
    shutil.copyfile(mp4, mp4_part)
    os.replace(srt_part, out_srt)
    os.replace(mp4_part, out_mp4)
    mp4.unlink(missing_ok=True)
    log.info("=== готово: %s | титров %d | звук+ASR %.0f с, DeepSeek %.0f с, видео %.0f с, всего %.0f с",
             src.name, len(cues), t2 - t0, t3 - t2, t4 - t3, time.time() - t0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-wait", action="store_true", help="не ждать стабилизации размера (для тестов)")
    args = ap.parse_args()

    import msvcrt
    lockf = open(BASE / "autotitr.lock", "w")
    try:
        msvcrt.locking(lockf.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        return  # уже работает другой экземпляр

    try:
        if not WATCH.exists():
            log.error("папка недоступна: %s", WATCH)
            return
        outdir = WATCH / OUTDIR_NAME
        outdir.mkdir(exist_ok=True)
        fails, fpath = failed_db()
        cand = []
        for p in sorted(WATCH.iterdir()):
            if not p.is_file() or p.suffix.lower() not in VIDEO_EXT:
                continue
            if (outdir / f"{p.stem}_титры.mp4").exists():
                continue
            if fails.get(p.name) == sig(p):
                continue
            cand.append(p)
        if not cand:
            return
        log.info("кандидаты: %s", ", ".join(p.name for p in cand))
        ready = cand if args.no_wait else stable(cand)
        glossary = load_glossary()
        for p in ready:
            try:
                process(p, outdir, glossary)
            except Exception as ex:
                log.error("ОШИБКА %s: %s\n%s", p.name, ex, traceback.format_exc())
                try:
                    fails[p.name] = sig(p)
                    fpath.write_text(json.dumps(fails, ensure_ascii=False, indent=1), encoding="utf-8")
                except Exception:
                    pass
    finally:
        for f in WORK.glob("job*"):
            try:
                f.unlink()
            except Exception:
                pass


if __name__ == "__main__":
    main()