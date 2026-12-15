# -*- coding: utf-8 -*-
"""Окно статуса «Титры для архивов». Читает state/backlog_status.json; кнопки «Запустить»/«Остановить» (флаг state/backlog.stop)."""
import json, os, sys, time, subprocess
import sys
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import redo_queue as rq
import config as cfg


def _initial_dir():
    """Начальная папка диалогов «Перераспознать»: первая архивная папка из config.ini."""
    roots = rq.ROOTS
    return roots[0][1] if roots else str(cfg.watch_folder())
STATUS = BASE / "state" / "backlog_status.json"
STOPF = BASE / "state" / "backlog.stop"
LOG = BASE / "logs" / "backlog.log"
REFRESH_MS = 2000

BG = "#f4f6f8"
FONT = ("Segoe UI", 10)
FONT_B = ("Segoe UI", 10, "bold")
FONT_BIG = ("Segoe UI", 15, "bold")



def second_monitor_geometry(w, h):
    """Окно — на второй монитор (если он есть), иначе как раньше."""
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        mons = []
        CB = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
        def cb(hm, dc, r, l):
            mons.append((r.contents.left, r.contents.top, r.contents.right, r.contents.bottom))
            return 1
        u.EnumDisplayMonitors(0, 0, CB(cb), 0)
        sec = [m for m in mons if not (m[0] == 0 and m[1] == 0)]
        if sec:
            l, t, r, b = sec[0]
            h = min(h, b - t - 50)
            return f"{w}x{h}+{l + 20}+{t + 5}"
    except Exception:
        pass
    return f"{w}x800"

def hms(sec):
    if sec is None:
        return "—"
    sec = int(max(0, sec))
    d, r = divmod(sec, 86400)
    h, r = divmod(r, 3600)
    m = r // 60
    if d:
        return f"{d} д {h} ч"
    if h:
        return f"{h} ч {m:02d} мин"
    if m:
        return f"{m} мин"
    return f"{sec} с"


def ago(ts):
    if not ts:
        return "—"
    d = time.time() - ts
    if d < 3:
        return "только что"
    return hms(d) + " назад"


def clock(ts):
    return time.strftime("%H:%M:%S", time.localtime(ts)) if ts else "—"


def short(s, n=70):
    s = s or ""
    return s if len(s) <= n else s[: n - 1] + "…"


SETTINGS = BASE / "settings.ini"
NEW_KEYS = ("макс_символов_в_титре", "max_chars_per_cue", "cue_max")
OLD_KEYS = ("макс_символов_в_строке", "max_chars_per_line", "line_max")


def _read_settings_text():
    raw = SETTINGS.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    txt = raw[3:].decode("utf-8") if bom else raw.decode("utf-8")
    return txt, bom


def read_line_max(default=75):
    try:
        txt, _ = _read_settings_text()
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
        try:
            n = int(v)
        except ValueError:
            continue
        if not 10 <= n <= 200:
            continue
        if k in NEW_KEYS:
            found.setdefault("new", n)
        elif k in OLD_KEYS:
            found.setdefault("old", n)
    return found.get("new", found.get("old", default))


def write_line_max(n):
    """Меняет только значение лимита (макс_символов_в_титре), комментарии и остальное не трогает. Запись атомарная.
    Если есть только старый ключ макс_символов_в_строке — он переименовывается в макс_символов_в_титре."""
    try:
        txt, bom = _read_settings_text()
    except OSError:
        txt, bom = "[титры]\r\nмакс_символов_в_титре = 75\r\n", True
    nl = "\r\n" if "\r\n" in txt else "\n"
    lines = txt.split(nl)
    done = False
    target = None
    for keys in (NEW_KEYS, OLD_KEYS):
        for i, raw in enumerate(lines):
            s = raw.strip()
            if not s or s[0] in ";#[" or "=" not in s:
                continue
            if raw.split("=", 1)[0].strip().lower().replace(" ", "_") in keys:
                target = i
                break
        if target is not None:
            break
    if target is not None:
        i = target
        raw = lines[i]
        k, v = raw.split("=", 1)
        if True:
            # сохранить хвостовой комментарий, если он есть
            tail = ""
            for mark in (";", "#"):
                if mark in v:
                    tail = "  " + v[v.index(mark):].rstrip()
                    break
            kk = k.rstrip()
            if kk.strip().lower().replace(" ", "_") in OLD_KEYS:
                kk = kk[:len(kk) - len(kk.lstrip())] + "макс_символов_в_титре"
            lines[i] = f"{kk} = {n}{tail}"
            done = True
    if not done:
        if lines and lines[-1] != "":
            lines.append("")
        lines.insert(len(lines) - 1 if lines and lines[-1] == "" else len(lines), f"макс_символов_в_титре = {n}")
    data = nl.join(lines).encode("utf-8")
    if bom:
        data = b"\xef\xbb\xbf" + data
    tmp = SETTINGS.with_name(SETTINGS.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, SETTINGS)



# ───────── сегодня: обработано файлов и расходы DeepSeek ─────────
import threading

LOGS_DIR = BASE / "logs"
SPEND = BASE / "state" / "deepseek_spend.json"
BAL_POLL_S = 180          # опрос баланса не чаще раза в 3 минуты
_today_cache = {"key": None, "val": (0, 0, 0)}


def _log_files():
    fs = [LOGS_DIR / "backlog.log"] + sorted(LOGS_DIR.glob("backlog.log.*"))
    return [f for f in fs if f.exists()]


def today_counts():
    """(готово, без речи, не русский) с местной полуночи — по строкам logs/backlog*.log.
    «готово» = записаны титры .metrsrt (включая перераспознанные). Пропущенные считаются отдельно."""
    day = time.strftime("%Y-%m-%d")
    files = _log_files()
    try:
        key = (day, tuple((str(f), f.stat().st_size, f.stat().st_mtime) for f in files))
    except OSError:
        key = None
    if key is not None and key == _today_cache["key"]:
        return _today_cache["val"]
    done = nos = nru = 0
    seen_done, seen_skip = set(), set()
    for f in files:
        try:
            with open(f, "rb") as fh:
                for bl in fh:
                    if not bl.startswith(day.encode()):
                        continue
                    line = bl.decode("utf-8", "replace").rstrip("\r\n")
                    if "=== готово: " in line:
                        if line not in seen_done:
                            seen_done.add(line)
                            done += 1
                    elif " нет речи: " in line or " не русский: " in line:
                        if line in seen_skip:
                            continue
                        seen_skip.add(line)
                        if " нет речи: " in line:
                            nos += 1
                        else:
                            nru += 1
        except OSError:
            pass
    _today_cache["key"] = key
    _today_cache["val"] = (done, nos, nru)
    return done, nos, nru


def _midnight(ts):
    lt = time.localtime(ts)
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))


def _fetch_balance():
    """Баланс DeepSeek по валютам. Ключ читается здесь и никуда не выводится."""
    import requests
    import autotitr as _at      # тот же порядок поиска ключа, что у конвейера (config.ini, переменные окружения)
    key = (_at.load_key() or "").strip()
    if not key:
        raise RuntimeError("nokey")
    r = requests.get("https://api.deepseek.com/user/balance", headers={"Authorization": f"Bearer {key}"}, timeout=30)
    r.raise_for_status()
    j = r.json()
    out = {}
    for b in j.get("balance_infos") or []:
        out[b.get("currency") or "?"] = dict(total=float(b.get("total_balance") or 0),
                                             topped=float(b.get("topped_up_balance") or 0),
                                             granted=float(b.get("granted_balance") or 0))
    return out


class SpendTracker(threading.Thread):
    """Раз в BAL_POLL_S опрашивает баланс и ведёт историю в state/deepseek_spend.json.
    Потрачено за день = баланс на начало дня − текущий + пополнения (рост topped_up/granted)."""
    daemon = True

    def __init__(self):
        super().__init__(name="spend")
        self.lock = threading.Lock()
        self.data = self._load()
        self.err = None

    def _load(self):
        try:
            return json.loads(SPEND.read_text(encoding="utf-8"))
        except Exception:
            return {"samples": []}

    def _save(self):
        tmp = SPEND.with_name(SPEND.name + ".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, SPEND)

    def run(self):
        while True:
            try:
                bal = _fetch_balance()
                now = time.time()
                with self.lock:
                    s = self.data.setdefault("samples", [])
                    s.append({"ts": now, "bal": bal})
                    cut = now - 8 * 86400
                    self.data["samples"] = [x for x in s if x.get("ts", 0) >= cut]
                    self._save()
                    self.err = None
            except Exception as ex:
                self.err = type(ex).__name__
            time.sleep(BAL_POLL_S)

    def summary(self):
        with self.lock:
            samples = sorted(self.data.get("samples", []), key=lambda x: x.get("ts", 0))
            err = self.err
        if not samples:
            return None
        now = time.time()
        mid = _midnight(now)
        before = [x for x in samples if x["ts"] < mid]
        today = [x for x in samples if x["ts"] >= mid]
        if before:
            start, since = before[-1], None
        elif today:
            start = today[0]
            since = start["ts"] if start["ts"] - mid > 600 else None
        else:
            return None
        cur = samples[-1]
        seq = [start] + [x for x in today if x["ts"] > start["ts"]]
        curs = set()
        for x in seq:
            curs |= set(x["bal"].keys())
        res = {}
        for c in curs:
            top = 0.0
            for a, b in zip(seq, seq[1:]):
                ba, bb = a["bal"].get(c), b["bal"].get(c)
                if not ba or not bb:
                    continue
                dt = (bb["topped"] - ba["topped"]) + (bb["granted"] - ba["granted"])
                if dt > 0.0001:
                    top += dt
                elif bb["total"] - ba["total"] > 0.0001:
                    top += bb["total"] - ba["total"]
            s0 = start["bal"].get(c, {}).get("total", 0.0)
            s1 = cur["bal"].get(c, {}).get("total", 0.0)
            res[c] = dict(spent=max(0.0, s0 - s1 + top), topup=top, now=s1, start=s0)
        return dict(cur=res, since=since, ts=cur["ts"], err=err, stale=now - cur["ts"] > 3 * BAL_POLL_S)


def _money(v, c):
    s = f"{v:.2f}".replace(".", ",")
    return f"{s} {'¥' if c == 'CNY' else '$' if c == 'USD' else c}"


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Титры для архивов — статус обработки")
        self.geometry(second_monitor_geometry(940, 1030))
        self.minsize(820, 700)
        self.configure(bg=BG)
        st = ttk.Style(self)
        try:
            st.theme_use("vista")
        except tk.TclError:
            pass
        st.configure("TLabel", background=BG, font=FONT)
        st.configure("TFrame", background=BG)
        st.configure("TLabelframe", background=BG)
        st.configure("TLabelframe.Label", background=BG, font=FONT_B)
        st.configure("Treeview", font=FONT, rowheight=24)
        st.configure("Treeview.Heading", font=FONT_B)
        st.configure("Big.Horizontal.TProgressbar", thickness=22)

        top = ttk.Frame(self, padding=(14, 10, 14, 4))
        top.pack(fill="x")
        self.dot = tk.Canvas(top, width=22, height=22, bg=BG, highlightthickness=0)
        self.dot.pack(side="left")
        self.dot_id = self.dot.create_oval(3, 3, 19, 19, fill="#999", outline="")
        self.lbl_state = ttk.Label(top, text="Загрузка…", font=FONT_BIG)
        self.lbl_state.pack(side="left", padx=8)
        self.lbl_sub = ttk.Label(top, text="", foreground="#555")
        self.lbl_sub.pack(side="left", padx=6)
        self.lbl_alarm = tk.Label(self, text="", bg=BG, fg="white", font=("Segoe UI", 13, "bold"), wraplength=900, justify="left")
        self.lbl_alarm.pack(fill="x", padx=14)

        # общий прогресс
        box = ttk.LabelFrame(self, text="Файлы", padding=10)
        box.pack(fill="x", padx=14, pady=6)
        self.pb = ttk.Progressbar(box, style="Big.Horizontal.TProgressbar", maximum=100)
        self.pb.pack(fill="x")
        self.lbl_total = ttk.Label(box, text="", font=FONT_B)
        self.lbl_total.pack(anchor="w", pady=(6, 2))
        self.lbl_today = ttk.Label(box, text="", font=FONT_B)
        self.lbl_today.pack(anchor="w", pady=(0, 4))
        cols = ("folder", "total", "done", "remaining", "errors", "nospeech", "notru", "excluded")
        self.tree = ttk.Treeview(box, columns=cols, show="headings", height=3)
        for c, t, w in (("folder", "Папка", 250), ("total", "Видео", 90), ("done", "Готово", 90),
                        ("remaining", "Осталось", 100), ("errors", "Ошибки", 90), ("nospeech", "Без речи", 80), ("notru", "Не русский", 90), ("excluded", "Исключено", 90)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w" if c == "folder" else "e")
        self.tree.pack(fill="x")

        # сейчас
        cur = ttk.LabelFrame(self, text="Сейчас", padding=10)
        cur.pack(fill="x", padx=14, pady=6)
        self.lbl_asr = ttk.Label(cur, text="", font=FONT_B)
        self.lbl_asr.pack(anchor="w")
        self.pb_asr = ttk.Progressbar(cur, maximum=100)
        self.pb_asr.pack(fill="x", pady=(2, 6))
        self.lbl_ds = ttk.Label(cur, text="")
        self.lbl_ds.pack(anchor="w")
        self.lbl_read = ttk.Label(cur, text="")
        self.lbl_read.pack(anchor="w")
        self.lbl_info = ttk.Label(cur, text="", foreground="#7a5200")
        self.lbl_info.pack(anchor="w", pady=(4, 0))

        mid = ttk.Frame(self)
        mid.pack(fill="x", padx=14)
        mid.columnconfigure(0, weight=1, uniform="a")
        mid.columnconfigure(1, weight=1, uniform="a")

        dsf = ttk.LabelFrame(mid, text="DeepSeek (вычитка)", padding=10)
        dsf.grid(row=0, column=0, sticky="nsew", padx=(0, 6), pady=6)
        r = ttk.Frame(dsf)
        r.pack(fill="x")
        self.dsdot = tk.Canvas(r, width=18, height=18, bg=BG, highlightthickness=0)
        self.dsdot.pack(side="left")
        self.dsdot_id = self.dsdot.create_oval(2, 2, 16, 16, fill="#999", outline="")
        self.lbl_dsstate = ttk.Label(r, text="", font=FONT_B)
        self.lbl_dsstate.pack(side="left", padx=6)
        self.lbl_dslast = ttk.Label(dsf, text="", wraplength=400, justify="left")
        self.lbl_dslast.pack(anchor="w", pady=(4, 0))
        self.lbl_dscnt = ttk.Label(dsf, text="")
        self.lbl_dscnt.pack(anchor="w")
        self.lbl_dserr = ttk.Label(dsf, text="", foreground="#b00020", wraplength=400, justify="left")
        self.lbl_dserr.pack(anchor="w")
        self.lbl_spent = ttk.Label(dsf, text="", font=FONT_B, wraplength=400, justify="left")
        self.lbl_spent.pack(anchor="w", pady=(4, 0))

        spf = ttk.LabelFrame(mid, text="Скорость и время", padding=10)
        spf.grid(row=0, column=1, sticky="nsew", padx=(6, 0), pady=6)
        self.lbl_eta = ttk.Label(spf, text="", font=("Segoe UI", 13, "bold"))
        self.lbl_eta.pack(anchor="w")
        self.lbl_fin = ttk.Label(spf, text="", wraplength=400, justify="left")
        self.lbl_fin.pack(anchor="w")
        self.lbl_rem = ttk.Label(spf, text="", wraplength=400, justify="left")
        self.lbl_rem.pack(anchor="w", pady=(4, 0))
        self.lbl_speed = ttk.Label(spf, text="", wraplength=400, justify="left")
        self.lbl_speed.pack(anchor="w")
        self.lbl_sess = ttk.Label(spf, text="", wraplength=400, justify="left")
        self.lbl_sess.pack(anchor="w")
        self.lbl_redo = ttk.Label(spf, text="", font=FONT_B)
        self.lbl_redo.pack(anchor="w", pady=(4, 0))

        lg = ttk.LabelFrame(self, text="Последние события", padding=6)
        lg.pack(fill="both", expand=True, padx=14, pady=6)
        self.txt = tk.Text(lg, height=9, font=("Consolas", 9), bg="white", relief="flat", wrap="none")
        sb = ttk.Scrollbar(lg, command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb.set, state="disabled")
        sb.pack(side="right", fill="y")
        self.txt.pack(fill="both", expand=True)

        stf = ttk.LabelFrame(self, text="Настройки", padding=(10, 6))
        stf.pack(fill="x", padx=14, pady=(0, 6))
        ttk.Label(stf, text="Макс. символов в титре:").pack(side="left")
        self.var_line = tk.StringVar(value=str(read_line_max()))
        self.spin_line = ttk.Spinbox(stf, from_=10, to=200, width=6, textvariable=self.var_line, justify="center")
        self.spin_line.pack(side="left", padx=8)
        ttk.Button(stf, text="Сохранить", command=self.save_line_max).pack(side="left")
        self.lbl_saved = ttk.Label(stf, text="", foreground="#2e7d32")
        self.lbl_saved.pack(side="left", padx=10)

        bt = ttk.Frame(self, padding=(14, 0, 14, 10))
        bt.pack(fill="x")
        ttk.Label(bt, text="Закрытие окна не останавливает обработку.", foreground="#666").pack(side="left")
        ttk.Button(bt, text="Закрыть", command=self.destroy).pack(side="right")
        ttk.Button(bt, text="Перераспознать…", command=self.redo_dialog).pack(side="right", padx=8)
        ttk.Button(bt, text="Запустить обработчик", command=self.start_worker).pack(side="right", padx=8)
        ttk.Button(bt, text="Остановить", command=self.stop_worker).pack(side="right", padx=8)

        self.spend = SpendTracker()
        self.spend.start()

        self.after(100, self.refresh)

    # ───────── перераспознать ─────────
    def redo_dialog(self):
        dlg = tk.Toplevel(self)
        dlg.title("Перераспознать")
        dlg.configure(bg=BG)
        dlg.transient(self)
        dlg.resizable(False, False)
        ttk.Label(dlg, text="Перераспознать заново (распознавание + вычитка DeepSeek\nс текущим словарём). Готовые титры (.metrsrt) будут перезаписаны.",
                  justify="left").pack(anchor="w", padx=16, pady=(14, 8))
        choice = tk.StringVar(value="file")
        for val, txt in (("file", "Один видеофайл…"), ("folder", "Папку целиком (со всеми вложенными папками)…"),
                         ("since", "Всё, что сделано начиная с даты…"), ("all", "Весь архив (все уже сделанные)"),
                         ("terms", "По словам из словаря (новые слова или указанные)")):
            ttk.Radiobutton(dlg, text=txt, value=val, variable=choice).pack(anchor="w", padx=24, pady=2)
        row = ttk.Frame(dlg)
        row.pack(fill="x", padx=16, pady=12)
        ttk.Button(row, text="Отмена", command=dlg.destroy).pack(side="right")
        ttk.Button(row, text="Далее…", command=lambda: self.redo_choose(dlg, choice.get())).pack(side="right", padx=8)
        dlg.grab_set()

    def redo_choose(self, dlg, kind):
        dlg.destroy()
        kw = {}
        if kind == "file":
            p = filedialog.askopenfilename(parent=self, title="Выберите видео",
                                           initialdir=_initial_dir(),
                                           filetypes=[("Видео", "*.mp4 *.mov *.mkv *.avi *.mxf *.mpg *.mpeg *.ts *.m2ts *.m4v *.wmv *.webm"), ("Все файлы", "*.*")])
            if not p:
                return
            kw["path"] = p
        elif kind == "folder":
            p = filedialog.askdirectory(parent=self, title="Выберите папку", initialdir=_initial_dir())
            if not p:
                return
            kw["path"] = p
        elif kind == "since":
            d = simpledialog.askstring("С какой даты", "Перераспознать всё, что сделано начиная с даты\n(ДД.ММ.ГГГГ или ДД.ММ.ГГГГ ЧЧ:ММ):", parent=self,
                                       initialvalue=time.strftime("%d.%m.%Y"))
            if not d:
                return
            ts = None
            for fmt in ("%d.%m.%Y %H:%M", "%d.%m.%Y"):
                try:
                    ts = time.mktime(time.strptime(d.strip(), fmt))
                    break
                except ValueError:
                    pass
            if ts is None:
                messagebox.showerror("Перераспознать", "Не понял дату: " + d, parent=self)
                return
            kw["since"] = ts
        elif kind == "terms":
            new, first = rq.new_glossary_terms()
            hint = ", ".join(new) if new else ""
            t = simpledialog.askstring("По словам из словаря",
                                       "Слова через запятую. Будут перераспознаны уже сделанные титры,\nгде эти слова встречаются (точно или похоже).\n"
                                       + ("Новые слова словаря подставлены." if new else "Новых слов в словаре не найдено — впишите слова."),
                                       parent=self, initialvalue=hint)
            if t is None:
                return
            terms = [x.strip() for x in t.replace(";", ",").split(",") if x.strip()]
            if not terms:
                return
            kw["terms"] = terms
        self.config(cursor="wait")
        self.update()
        try:
            vids, mari, why = rq.collect(kind, **kw)
            sec, audio, rate = rq.estimate_seconds(vids)
        except Exception as ex:
            self.config(cursor="")
            messagebox.showerror("Перераспознать", f"Ошибка: {ex}", parent=self)
            return
        self.config(cursor="")
        if not vids:
            messagebox.showinfo("Перераспознать", f"Подходящих файлов не найдено.\nВыбрано: {why}" + (f"\nПропущено марийских: {mari}" if mari else ""), parent=self)
            return
        na = sum(1 for v in vids if rq.is_na_titr(v))
        msg = (f"Выбрано: {why}\n\nФайлов: {len(vids)}\nЗвука: ≈ {audio / 3600:.1f} ч\n"
               f"Примерно времени: {hms(sec)} (при скорости ×{rate:.0f})")
        if na:
            msg += f"\nИз «На титр»: {na} — будут заново сделаны .srt и видео _титры.mp4"
        if mari:
            msg += f"\nПропущено марийских (исключены): {mari}"
        msg += "\n\nПоставить в очередь? Они будут обработаны раньше обычного архива."
        if not messagebox.askyesno("Перераспознать", msg, parent=self):
            return
        n = rq.enqueue(vids, source="окно: " + why)
        if kind == "terms":
            rq.save_glossary_snapshot()
        messagebox.showinfo("Перераспознать", f"Добавлено в очередь: {n}", parent=self)

    def save_line_max(self):
        v = self.var_line.get().strip()
        try:
            n = int(v)
        except ValueError:
            messagebox.showerror("Настройки", "Введите целое число от 10 до 200.", parent=self)
            self.var_line.set(str(read_line_max()))
            return
        if not 10 <= n <= 200:
            messagebox.showerror("Настройки", "Допустимо от 10 до 200 символов.", parent=self)
            self.var_line.set(str(read_line_max()))
            return
        try:
            write_line_max(n)
        except OSError as ex:
            messagebox.showerror("Настройки", f"Не удалось сохранить: {ex}", parent=self)
            return
        self.var_line.set(str(read_line_max()))
        self.lbl_saved.config(text=f"сохранено ({n}), действует со следующего ролика")
        self.after(8000, lambda: self.lbl_saved.config(text=""))

    def stop_worker(self):
        from tkinter import messagebox
        if not messagebox.askyesno("Остановить", "Остановить обработку архива?\nОна не запустится сама, пока не нажмёте «Запустить обработчик».", parent=self):
            return
        try:
            STOPF.write_text(time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")
        except OSError:
            pass
        s = self.load()
        pid = s.get("pid") if s else None
        def force():
            st = self.load()
            if pid and st and time.time() - st.get("ts", 0) < 10 and st.get("state") != "stopped":
                subprocess.run(["taskkill", "/F", "/PID", str(pid), "/FI", "IMAGENAME eq python*"], creationflags=0x08000000)
        self.after(12000, force)

    def start_worker(self):
        try:
            STOPF.unlink()
        except OSError:
            pass
        try:
            subprocess.Popen(["schtasks", "/run", "/tn", "AutoTitr-Backlog"], creationflags=0x08000000)
        except Exception:
            pass

    def load(self):
        for _ in range(3):
            try:
                return json.loads(STATUS.read_text(encoding="utf-8"))
            except Exception:
                time.sleep(0.2)
        return None

    def read_log(self, n=14):
        try:
            with open(LOG, "rb") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - 60000))
                lines = f.read().decode("utf-8", "replace").splitlines()
        except OSError:
            return []
        lines = [l for l in lines if l.strip() and not l.lstrip()[20:].startswith("INFO   правка") and "правка:" not in l[:60]]
        out = []
        for l in lines[-n:]:
            out.append(short(l, 170))
        return out

    def refresh(self):
        try:
            self.update_view()
        except Exception as ex:
            self.lbl_sub.config(text=f"ошибка окна: {ex}")
        self.after(REFRESH_MS, self.refresh)

    def update_view(self):
        s = self.load()
        if not s:
            self.lbl_state.config(text="Нет данных: обработчик ещё не запускался")
            self.dot.itemconfig(self.dot_id, fill="#c62828")
            return
        age = time.time() - s["ts"]
        alive = age < 15
        if STOPF.exists():
            self.lbl_state.config(text="Остановлено")
            self.lbl_sub.config(text="нажмите «Запустить обработчик», чтобы продолжить")
            self.dot.itemconfig(self.dot_id, fill="#c62828")
        elif not alive:
            self.lbl_state.config(text="Обработчик не запущен")
            self.lbl_sub.config(text=f"последние данные {ago(s['ts'])} — нажмите «Запустить обработчик»")
            self.dot.itemconfig(self.dot_id, fill="#c62828")
        else:
            col = {"running": "#2e7d32", "idle": "#2e7d32", "yield": "#f9a825", "wait_gpu": "#f9a825", "nomoney": "#c62828"}.get(s["state"], "#2e7d32")
            self.dot.itemconfig(self.dot_id, fill=col)
            self.lbl_state.config(text=s["state_text"])
            self.lbl_sub.config(text=f"работает с {clock(s['started'])}")
        t = s["total"]
        pct = 100.0 * t["done"] / t["total"] if t["total"] else 0
        self.pb["value"] = pct
        self.lbl_total.config(text=f"Всего видео: {t['total']}   ·   сделано: {t['done']} ({pct:.1f}%)   ·   осталось: {t['remaining']}   ·   ошибок: {t['errors']}   ·   без речи: {t['nospeech']}   ·   не русский: {t.get('not_russian', 0)}   ·   исключено (марийские): {t.get('excluded', 0)}")
        self.tree.delete(*self.tree.get_children())
        for f in s["folders"]:
            self.tree.insert("", "end", values=(f["name"], f["total"], f["done"], f["remaining"], f["errors"], f["nospeech"], f.get("not_russian", 0), f.get("excluded", 0)))
        self.tree.insert("", "end", values=("ИТОГО", t["total"], t["done"], t["remaining"], t["errors"], t["nospeech"], t.get("not_russian", 0), t.get("excluded", 0)), tags=("tot",))
        self.tree.tag_configure("tot", font=FONT_B)
        try:
            td, tn, tr = today_counts()
            extra = []
            if tn:
                extra.append(f"без речи: {tn}")
            if tr:
                extra.append(f"не русский: {tr}")
            self.lbl_today.config(text=f"Сегодня обработано: {td}" + (f"   (пропущено — {', '.join(extra)})" if extra else ""))
        except Exception as ex:
            self.lbl_today.config(text=f"Сегодня обработано: — ({ex})")

        c = s["current"]
        a, d, rd = c.get("recognizing"), c.get("proofreading"), c.get("reading")
        if a:
            if a.get("waiting"):
                self.lbl_asr.config(text=f"Ждёт очереди на видеокарту: {short(a['file'])}")
                self.pb_asr["value"] = 0
            else:
                self.lbl_asr.config(text=f"Распознавание речи: {short(a['file'])}  ({a['progress'] * 100:.0f}%, {hms(a['audio'])} звука)")
                self.pb_asr["value"] = a["progress"] * 100
        else:
            self.lbl_asr.config(text="Распознавание речи: —")
            self.pb_asr["value"] = 0
        if d:
            w = "  — DeepSeek не отвечает, повтор" if d.get("waiting") else ""
            self.lbl_ds.config(text=f"Вычитка и запись титров: {short(d['file'])}  (пачка {min(d.get('done', 0) + 1, d['total'])} из {d['total']}){w}")
        else:
            self.lbl_ds.config(text="Вычитка и запись титров: —")
        self.lbl_read.config(text=f"Чтение следующего файла с сервера: {short(rd['file'])}" if rd else "Чтение следующего файла с сервера: —")
        info = []
        if s["state"] == "yield":
            info.append("Приоритет у папки «На титр» — архив ждёт.")
        if s["scan"].get("error"):
            info.append("Папки недоступны: " + short(s["scan"]["error"], 90))
        if s["scan"].get("scanning"):
            info.append("Идёт обход папок (поиск новых файлов)…")
        self.lbl_info.config(text="  ".join(info))

        k = s["deepseek"]
        if k.get("no_money") or k.get("state") == "nomoney" or s.get("state") == "nomoney":
            self.lbl_alarm.config(text="  DeepSeek: закончились деньги на счёте — пополните баланс, обработка на паузе (проверяю каждые 5 минут)", bg="#c62828", pady=8)
        else:
            self.lbl_alarm.config(text="", bg=BG, pady=0)
        if k.get("no_money") or k.get("state") == "nomoney":
            col, txt = "#c62828", "Нет денег на счёте"
        elif k["inflight"]:
            col, txt = "#2e7d32", "Запрос отправлен, жду ответ…"
        elif k["state"] == "ok":
            col, txt = "#2e7d32", "Запросы идут нормально"
        elif k["state"] == "error":
            col, txt = "#f9a825", "Были ошибки, повторяю"
        elif k["state"] == "down":
            col, txt = "#c62828", "DeepSeek не отвечает"
        else:
            col, txt = "#999", "Запросов ещё не было"
        self.dsdot.itemconfig(self.dsdot_id, fill=col)
        self.lbl_dsstate.config(text=txt)
        if k["last_ts"]:
            self.lbl_dslast.config(text=f"Последний запрос: {clock(k['last_ts'])} ({ago(k['last_ts'])}) — {k['last_result'] or 'в процессе'}")
        else:
            self.lbl_dslast.config(text="Последний запрос: —")
        bal = k.get("balance")
        btxt = (f"\nБаланс DeepSeek: {bal.get('total')} {bal.get('currency') or ''}" if bal and bal.get("total") is not None else "")
        self.lbl_dscnt.config(text=f"Всего запросов: {k['calls']}   удачных: {k['ok']}   ошибок: {k['err']}{btxt}")
        self.lbl_dserr.config(text=(f"Ошибка ({clock(k['last_error_ts'])}): {short(k['last_error'], 120)}" if k.get("last_error") and (k["state"] != "ok") else ""))

        try:
            sm = self.spend.summary()
            if sm:
                cs = [c for c in ("CNY", "USD") if c in sm["cur"]] + [c for c in sm["cur"] if c not in ("CNY", "USD")]
                used = [c for c in cs if sm["cur"][c]["spent"] > 0 or sm["cur"][c]["now"] > 0 or sm["cur"][c]["start"] > 0] or cs[:1]
                sp_txt = " + ".join(_money(sm["cur"][c]["spent"], c) for c in used)
                tup = [c for c in cs if sm["cur"][c]["topup"] > 0]
                if tup:
                    sp_txt += " (пополнено: " + " + ".join(_money(sm["cur"][c]["topup"], c) for c in tup) + ")"
                if sm["since"]:
                    sp_txt += f" (с {clock(sm['since'])[:5]})"
                self.lbl_spent.config(text=f"Потрачено сегодня: {sp_txt}")
            else:
                self.lbl_spent.config(text="Потрачено сегодня: считаю…" + (f" (баланс недоступен: {self.spend.err})" if self.spend.err else ""))
        except Exception as ex:
            self.lbl_spent.config(text=f"Потрачено сегодня: — ({ex})")

        e, sp = s["eta"], s["speed"]
        if t["remaining"] == 0:
            self.lbl_eta.config(text="Всё готово — слежу за новыми файлами")
            self.lbl_fin.config(text="")
        else:
            pre = "" if e["precise"] else " (предварительно)"
            self.lbl_eta.config(text=f"Осталось примерно: {hms(e['seconds'])}{pre}")
            self.lbl_fin.config(text=f"Ориентировочно закончится: {time.strftime('%d.%m %H:%M', time.localtime(e['finish_at']))}" if e.get("finish_at") else "")
        self.lbl_rem.config(text=f"Осталось звука: ≈ {e['remaining_audio_h']:.0f} ч  (длительность известна у {e['known_files']} из {e['remaining_files']} файлов, остальное оценено по размеру)")
        if sp.get("eff_x"):
            self.lbl_speed.config(text=f"Скорость: ×{sp['eff_x']:.1f} от реального времени, ≈ {sp['files_per_hour']:.0f} файлов/час" + (f"  (распознавание ×{sp['asr_x']:.0f})" if sp.get("asr_x") else ""))
        else:
            self.lbl_speed.config(text="Скорость: считаю…" + (f" распознавание ×{sp['asr_x']:.0f}" if sp.get("asr_x") else ""))
        self.lbl_sess.config(text=f"С момента запуска: {sp['session_files']} файлов, {sp['session_audio_h']:.1f} ч звука")
        rd = s.get("redo") or {}
        qn = rd.get("queued", 0)
        act = rd.get("active", 0)
        self.lbl_redo.config(text=f"Очередь перераспознавания: {qn}" + (f" (+{act} в работе)" if act else "") + (f", сделано: {rd.get('done', 0)}" if rd.get("done") else ""))

        lines = self.read_log()
        self.txt.configure(state="normal")
        self.txt.delete("1.0", "end")
        self.txt.insert("end", "\n".join(lines))
        self.txt.see("end")
        self.txt.configure(state="disabled")


if __name__ == "__main__":
    App().mainloop()