# -*- coding: utf-8 -*-
"""Отсмотр титров — программа для отсматривающих ГАУК «МЭТР»."""
import os, sys, time, json, threading, queue, bisect, ctypes, traceback, locale, socket

APP_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
os.environ["PATH"] = APP_DIR + os.pathsep + os.environ.get("PATH", "")
try:
    os.add_dll_directory(APP_DIR)
except Exception:
    pass
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    pass

try:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("GAUK.METR.MetrReview")
except Exception:
    pass

import tkinter as tk
from tkinter import ttk, messagebox, simpledialog, filedialog
import tkinter.font as tkfont

import review_guard as G

# ───────── оформление: светлая тема в стиле iOS ─────────
C = dict(bg="#F2F2F7", panel="#FFFFFF", panel2="#F2F2F7", border="#E5E5EA", fg="#1C1C1E", muted="#8E8E93",
         accent="#007AFF", accent_h="#0A84FF", accent_p="#0062CC", btn="#E9E9EE", btn_h="#DEDEE5", btn_p="#D1D1D8",
         danger="#FFEBEA", danger_h="#FFDAD8", danger_fg="#FF3B30", field="#FFFFFF", sel="#D6E8FF",
         row_a="#FFFFFF", row_b="#FAFAFC", cur="#D6E8FF", bad="#FFE8CC", over="#FF3B30",
         grey="#8E8E93", amber="#FF9500", green="#34C759", blue="#007AFF", red="#FF3B30")


def _round_rect(cv, x0, y0, x1, y1, r, **kw):
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return cv.create_polygon(pts, smooth=True, **kw)


class RButton(tk.Canvas):
    """Кнопка со скруглёнными углами. kind: normal | accent | danger."""
    def __init__(self, master, text, command=None, kind="normal", width=None, font=None, padx=14, pady=6, **kw):
        self.text = text
        self.command = command
        self.kind = kind
        self.font = font or tkfont.nametofont("TkDefaultFont")
        self.hover = False
        self.pressed = False
        tw = self.font.measure(text)
        th = self.font.metrics("linespace")
        w = (width * self.font.measure("0") + 2 * padx) if width else (tw + 2 * padx)
        h = th + 2 * pady
        super().__init__(master, width=w, height=h, highlightthickness=0, bd=0, bg=C["bg"], cursor="hand2", takefocus=0)
        self._minw = w
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Enter>", lambda e: (setattr(self, "hover", True), self._draw()))
        self.bind("<Leave>", lambda e: (setattr(self, "hover", False), setattr(self, "pressed", False), self._draw()))
        self.bind("<ButtonPress-1>", lambda e: (setattr(self, "pressed", True), self._draw()))
        self.bind("<ButtonRelease-1>", self._release)
        self._draw()

    def _colors(self):
        if self.kind == "accent":
            fill = C["accent_p"] if self.pressed else (C["accent_h"] if self.hover else C["accent"])
            return fill, "#ffffff"
        if self.kind == "danger":
            fill = C["danger_h"] if self.hover else C["danger"]
            return fill, C["danger_fg"]
        fill = C["btn_p"] if self.pressed else (C["btn_h"] if self.hover else C["btn"])
        return fill, C["fg"]

    def _draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4:
            w, h = self._minw, int(self["height"])
        fill, fg = self._colors()
        _round_rect(self, 1, 1, w - 1, h - 1, min(9, h // 2), fill=fill, outline=fill)
        self.create_text(w / 2, h / 2, text=self.text, fill=fg, font=self.font)

    def _release(self, e):
        was = self.pressed
        self.pressed = False
        self._draw()
        if was and 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height() and self.command:
            self.command()


import core
from core import Cue

try:
    locale.setlocale(locale.LC_NUMERIC, "C")
    import mpv
    MPV_ERR = None
except Exception as _ex:      # noqa
    mpv = None
    MPV_ERR = str(_ex)

VERSION = "2.0.0"
APP_TITLE = "Отсмотр титров — МЭТР"
LOGF = os.path.join(core.LOCAL, "error.log")

HELP = """ГОРЯЧИЕ КЛАВИШИ (работают в любом поле, в том числе при правке текста)

Воспроизведение
  Ctrl+Пробел  или  F8        пауза / воспроизведение
  Пробел                      то же, когда курсор не в поле ввода
  Ctrl+←  /  Ctrl+→           назад / вперёд на 2 секунды
  Ctrl+Shift+←  /  →          назад / вперёд на 10 секунд
  Ctrl+↑  /  Ctrl+↓           предыдущий / следующий титр
  F6  /  F7                   медленнее / быстрее (0,75× … 2×)
  Esc                         вернуть курсор в таблицу титров

Правка
  Enter (в тексте)            перенос строки (в титре не больше двух строк)
  Ctrl+Z  /  Ctrl+Y           отменить / повторить
  Ctrl+K                      разделить титр (по курсору в тексте или по позиции видео)
  Ctrl+J                      объединить со следующим
  Ctrl+I                      вставить новый титр с текущей позиции
  Ctrl+Delete                 удалить титр
  Ctrl+[   /  Ctrl+]          начало / конец титра = позиция видео
  [   и   ]                   то же, если курсор не в тексте
  Alt+←  /  Alt+→             начало титра −0,1 с / +0,1 с
  Alt+Shift+←  /  →           конец титра −0,1 с / +0,1 с
  Ctrl+F                      найти и заменить
  Ctrl+D                      добавить выделенное слово в словарь

Файл
  Ctrl+S                      сохранить
  Ctrl+Enter                  сохранить, отметить «отсмотрено» и открыть следующий неотсмотренный
  Ctrl+N                      следующий неотсмотренный (без отметки)
  F1                          эта подсказка

Мышь: клик по титру в таблице — перемотка на него; клик по полосе под видео — перемотка;
двойной клик по файлу в списке — открыть.
"""

# (ctrl, alt, shift, виртуальный код клавиши)
VK = dict(space=32, enter=13, left=37, up=38, right=39, down=40, delete=46, esc=27, f1=112, f3=114, f6=117, f7=118, f8=119,
          lb=219, rb=221, S=83, Z=90, Y=89, F=70, K=75, J=74, I=73, D=68, N=78)


def log_error(msg):
    try:
        with open(LOGF, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S") + " " + msg + "\n")
    except Exception:
        pass


def fmt_dur(s):
    if not s:
        return ""
    s = int(round(s))
    h, r = divmod(s, 3600)
    m, s = divmod(r, 60)
    return f"{h}:{m:02}:{s:02}" if h else f"{m}:{s:02}"


def fmt_clock(t):
    t = max(0.0, t or 0.0)
    m, s = divmod(t, 60)
    h, m = divmod(int(m), 60)
    return (f"{h}:{m:02}:{s:04.1f}" if h else f"{m:02}:{s:04.1f}").replace(".", ",")


def rewrap(text, width=42):
    flat = " ".join(text.split())
    if len(flat) <= width:
        return flat
    mid = len(flat) // 2
    best = None
    for i, ch in enumerate(flat):
        if ch == " " and (best is None or abs(i - mid) < abs(best - mid)):
            best = i
    if best is None:
        return flat
    return flat[:best] + "\n" + flat[best + 1:]


def ass_escape(t):
    t = t.replace("\\", "\\\\").replace("{", "(").replace("}", ")")
    return t.replace("\r", "").replace("\n", "\\N")


def apply_dark_theme(root):
    st = ttk.Style(root)
    st.theme_use("clam")
    f = ("Segoe UI", 10)
    root.configure(bg=C["bg"])
    st.configure(".", background=C["bg"], foreground=C["fg"], font=f, bordercolor=C["border"], lightcolor=C["panel"], darkcolor=C["panel"],
                 troughcolor=C["panel"], focuscolor=C["accent"], fieldbackground=C["field"])
    st.configure("TFrame", background=C["bg"])
    st.configure("TLabel", background=C["bg"], foreground=C["fg"])
    st.configure("Muted.TLabel", foreground=C["muted"])
    st.configure("Header.TLabel", foreground=C["fg"], font=("Segoe UI", 12, "bold"))
    st.configure("Bad.TLabel", foreground=C["red"])
    st.configure("Warn.TLabel", foreground=C["amber"])
    st.configure("Ok.TLabel", foreground=C["green"])
    st.configure("TLabelframe", background=C["bg"], bordercolor=C["border"], relief="solid", borderwidth=1)
    st.configure("TLabelframe.Label", background=C["bg"], foreground=C["muted"], font=("Segoe UI", 10, "bold"))
    st.configure("TButton", background=C["btn"], foreground=C["fg"], borderwidth=0, padding=(12, 5), relief="flat")
    st.map("TButton", background=[("active", C["btn_h"]), ("pressed", C["btn_p"])])
    st.configure("TEntry", fieldbackground=C["field"], foreground=C["fg"], insertcolor=C["fg"], bordercolor=C["border"], lightcolor=C["border"],
                 darkcolor=C["border"], padding=4)
    st.map("TEntry", bordercolor=[("focus", C["accent"])])
    st.configure("TCombobox", fieldbackground=C["field"], background=C["btn"], foreground=C["fg"], arrowcolor=C["fg"], bordercolor=C["border"],
                 lightcolor=C["border"], darkcolor=C["border"], padding=3, selectbackground=C["field"], selectforeground=C["fg"])
    st.map("TCombobox", fieldbackground=[("readonly", C["field"])], foreground=[("readonly", C["fg"])], background=[("active", C["btn_h"])])
    root.option_add("*TCombobox*Listbox.background", C["panel"])
    root.option_add("*TCombobox*Listbox.foreground", C["fg"])
    root.option_add("*TCombobox*Listbox.selectBackground", C["sel"])
    root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
    st.configure("Treeview", background=C["row_a"], fieldbackground=C["row_a"], foreground=C["fg"], rowheight=28, borderwidth=0, relief="flat", font=("Segoe UI", 11))
    st.map("Treeview", background=[("selected", "#007AFF")], foreground=[("selected", "#FFFFFF")])
    st.configure("Treeview.Heading", background=C["panel2"], foreground=C["muted"], relief="flat", padding=(6, 6), font=("Segoe UI", 10, "bold"))
    st.map("Treeview.Heading", background=[("active", C["btn_h"])])
    st.configure("Vertical.TScrollbar", background=C["btn"], troughcolor=C["bg"], bordercolor=C["bg"], arrowcolor=C["muted"], relief="flat", width=12)
    st.map("Vertical.TScrollbar", background=[("active", C["btn_h"])])
    st.configure("Horizontal.TScale", background=C["bg"], troughcolor=C["btn"], bordercolor=C["bg"], lightcolor=C["accent"], darkcolor=C["accent"])
    st.configure("TCheckbutton", background=C["bg"], foreground=C["fg"], indicatorbackground=C["field"], indicatorforeground="#ffffff", focuscolor=C["bg"])
    st.map("TCheckbutton", indicatorbackground=[("selected", C["accent"])], background=[("active", C["bg"])])
    st.configure("TPanedwindow", background=C["bg"])
    st.configure("Sash", sashthickness=6, gripcount=0)
    root.option_add("*Listbox.background", C["field"])
    root.option_add("*Listbox.foreground", C["fg"])
    root.option_add("*Listbox.selectBackground", C["sel"])
    root.option_add("*Menu.background", C["panel"])
    root.option_add("*Menu.foreground", C["fg"])
    root.option_add("*Menu.activeBackground", C["sel"])
    root.option_add("*Menu.activeForeground", "#ffffff")
    root.option_add("*Text.background", C["field"])
    root.option_add("*Text.foreground", C["fg"])
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        val = ctypes.c_int(0)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        pass


def resource(name):
    for d in (APP_DIR, os.path.dirname(os.path.abspath(__file__))):
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
    return None


class App:
    def __init__(self):
        self.settings = core.Settings()
        self.user = self.settings.get("user") or core.default_user()
        self.limit = core.get_limit()
        self.roots = [x for x in os.environ.get("METR_REVIEW_ROOTS", "").split(";") if x] or list(self.settings.get("roots") or core.DEFAULT_ROOTS)
        self.root = tk.Tk()
        self.root.report_callback_exception = self.on_exc
        self.root.title(APP_TITLE)
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w, h = min(1500, sw - 40), min(880, sh - 80)
        self.root.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 2 - 20)}")
        self.root.minsize(1000, 600)
        self.q = queue.Queue()
        self.stop_ev = threading.Event()
        # модель
        self.entries, self.view, self.by_key = [], [], {}
        self.stat, self.lockd = {}, {}
        self.cur = None
        self.cues = []
        self.orig_raw = b""
        self.open_mtime = 0
        self.dirty = False
        self.readonly = False
        self.undo_stack, self.redo_stack = [], []
        self._undo_kind = (None, -1, 0.0)
        self.sel = -1
        self.hl = -1
        self.starts = []
        self.duration = 0.0
        self._loading = False
        self._prog = False
        self._ov_key = None
        self._seek_to = (None, 0.0)
        self._was_playing = False
        self._last_edit = 0.0
        self._last_draft = time.time()
        self._scan_busy = False
        self.sort_col, self.sort_rev = "date", True
        self.durs = core.load_durations()
        self.p = None
        self.find_win = None
        self.build_ui()
        self.init_player()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(200, self.start_background)
        self.root.after(50, self.tick)
        if os.environ.get("METR_TEST_KEYLOG"):
            def _kl(e):
                try:
                    with open(os.environ["METR_TEST_KEYLOG"], "a", encoding="utf-8") as f:
                        f.write(f"key vk={e.keycode} state={e.state:#x} w={e.widget} focus={self.root.focus_get()}\n")
                except Exception:
                    pass
            self.root.bind_all("<KeyPress>", _kl, add="+")
        ts = os.environ.get("METR_TEST_SCRIPT")
        if ts:
            def _run():
                try:
                    exec(compile(open(ts, encoding="utf-8").read(), ts, "exec"), {"app": self, "tk": tk, "core": core, "G": G, "time": time, "os": os})
                except Exception:
                    log_error("testscript: " + traceback.format_exc())
            self.root.after(1500, _run)

    # ───────────────────────── интерфейс ─────────────────────────
    def build_ui(self):
        r = self.root
        apply_dark_theme(r)
        try:
            ico = resource("metrreview.ico")
            if ico:
                r.iconbitmap(ico)
        except Exception:
            pass
        base = tkfont.nametofont("TkDefaultFont")
        base.configure(family="Segoe UI", size=10)
        tkfont.nametofont("TkTextFont").configure(family="Segoe UI", size=10)
        ttk.Style().configure("Treeview", rowheight=28)
        self.f_text = tkfont.Font(family="Segoe UI", size=16)
        # меню
        m = tk.Menu(r)
        fm = tk.Menu(m, tearoff=0)
        fm.add_command(label="Следующий неотсмотренный\tCtrl+N", command=self.open_next_unreviewed)
        fm.add_command(label="Сохранить\tCtrl+S", command=self.save)
        fm.add_command(label="Отсмотрено и далее\tCtrl+Enter", command=self.mark_reviewed)
        fm.add_command(label="Снять отметку «отсмотрено»", command=self.unmark_reviewed)
        fm.add_separator()
        fm.add_command(label="Обновить список", command=self.rescan)
        fm.add_command(label="Настройки…", command=self.settings_dialog)
        fm.add_separator()
        fm.add_command(label="Выход", command=self.on_close)
        m.add_cascade(label="Файл", menu=fm)
        em = tk.Menu(m, tearoff=0)
        em.add_command(label="Отменить\tCtrl+Z", command=self.do_undo)
        em.add_command(label="Повторить\tCtrl+Y", command=self.do_redo)
        em.add_separator()
        em.add_command(label="Разделить титр\tCtrl+K", command=self.split_cue)
        em.add_command(label="Объединить со следующим\tCtrl+J", command=self.merge_cue)
        em.add_command(label="Вставить титр\tCtrl+I", command=self.insert_cue)
        em.add_command(label="Удалить титр\tCtrl+Delete", command=self.delete_cue)
        em.add_separator()
        em.add_command(label="Найти и заменить…\tCtrl+F", command=self.find_dialog)
        em.add_command(label="Добавить слово в словарь…\tCtrl+D", command=self.add_to_glossary)
        m.add_cascade(label="Правка", menu=em)
        hm = tk.Menu(m, tearoff=0)
        hm.add_command(label="Горячие клавиши\tF1", command=self.show_help)
        hm.add_command(label="О программе", command=self.show_about)
        m.add_cascade(label="Справка", menu=hm)
        r.config(menu=m)
        self.status = tk.StringVar(value="")
        sbar = ttk.Frame(r)
        sbar.pack(side="bottom", fill="x")
        bar = ttk.Label(sbar, textvariable=self.status, anchor="w", padding=(8, 4), style="Muted.TLabel")
        bar.pack(side="left", fill="x", expand=True)
        ttk.Label(sbar, text="© Михаил Пирогов · PirogovLab", anchor="e", padding=(8, 4), style="Muted.TLabel").pack(side="right")
        self.banner = tk.Label(r, text="", bg="#FFF4E0", fg="#9A5B00", anchor="w", padx=8)
        pw = ttk.PanedWindow(r, orient="horizontal")
        pw.pack(side="top", fill="both", expand=True)
        self.pw = pw
        # левая панель: библиотека
        lib = ttk.Frame(pw)
        pw.add(lib, weight=2)
        top = ttk.Frame(lib)
        top.pack(fill="x", padx=4, pady=(4, 2))
        ttk.Label(top, text="Поиск:").pack(side="left")
        self.search = tk.StringVar()
        self.search.trace_add("write", lambda *a: self.schedule_filter())
        se = ttk.Entry(top, textvariable=self.search)
        se.pack(side="left", fill="x", expand=True, padx=4)
        top2 = ttk.Frame(lib)
        top2.pack(fill="x", padx=4, pady=2)
        self.flt = tk.StringVar(value="Не отсмотрено")
        cb = ttk.Combobox(top2, textvariable=self.flt, state="readonly", width=18,
                          values=["Все", "Не отсмотрено", "В работе (заняты)", "Правки без отметки", "Отсмотрено"])
        cb.pack(side="left")
        cb.bind("<<ComboboxSelected>>", lambda e: self.apply_filter())
        self.rootflt = tk.StringVar(value="Все папки")
        self.cb_root = ttk.Combobox(top2, textvariable=self.rootflt, state="readonly", width=20, values=["Все папки"])
        self.cb_root.pack(side="left", padx=4)
        self.cb_root.bind("<<ComboboxSelected>>", lambda e: self.apply_filter())
        top3 = ttk.Frame(lib)
        top3.pack(fill="x", padx=4, pady=2)
        RButton(top3, text="Следующий неотсмотренный", command=self.open_next_unreviewed, takefocus=False).pack(side="left")
        RButton(top3, text="Обновить", command=self.rescan, takefocus=False).pack(side="left", padx=4)
        top4 = ttk.Frame(lib)
        top4.pack(fill="x", padx=4, pady=(0, 2))
        RButton(top4, text="Добавить папку…", command=self.add_folder, takefocus=False).pack(side="left")
        RButton(top4, text="Убрать папку", command=self.remove_folder, takefocus=False).pack(side="left", padx=4)
        self.cnt = tk.StringVar(value="")
        ttk.Label(top3, textvariable=self.cnt).pack(side="right")
        cols = ("name", "folder", "dur", "status", "date")
        self.lib = ttk.Treeview(lib, columns=cols, show="headings", selectmode="browse")
        for c, t, w in (("name", "Видео", 330), ("folder", "Папка", 120), ("dur", "Длит.", 56), ("status", "Статус", 210), ("date", "Титры от", 76)):
            self.lib.heading(c, text=t, command=lambda c=c: self.sort_by(c))
            self.lib.column(c, width=w, anchor="w", stretch=(c in ("name", "folder", "status")))
        vs = ttk.Scrollbar(lib, orient="vertical", command=self.lib.yview)
        self.lib.configure(yscrollcommand=vs.set)
        vs.pack(side="right", fill="y")
        self.lib.pack(fill="both", expand=True, padx=(4, 0), pady=(2, 4))
        self.lib.tag_configure("odd", background=C["row_b"])
        self.lib.tag_configure("current", background="#E8F8EE")
        self.lib.bind("<Double-1>", self.on_lib_open)
        self.lib.bind("<Motion>", self.on_lib_motion, add="+")
        self.lib.bind("<Leave>", lambda e: self.hide_tip(), add="+")
        self.lib.bind("<<TreeviewSelect>>", self.on_lib_select, add="+")
        self._tip = None
        self._tip_iid = None
        self.lib.bind("<Return>", self.on_lib_open)
        self.lib.bind("<Configure>", self.fit_lib_columns, add="+")
        # средняя панель: видео + редактор
        mid = ttk.Frame(pw)
        pw.add(mid, weight=4)
        hdr = ttk.Frame(mid)
        hdr.pack(side="top", fill="x", padx=8, pady=(6, 0))
        self.hdr_name = tk.StringVar(value="Файл не открыт")
        self.hdr_folder = tk.StringVar(value="Выберите видео в списке слева")
        ttk.Label(hdr, textvariable=self.hdr_name, style="Header.TLabel").pack(side="left", anchor="s")
        ttk.Label(hdr, textvariable=self.hdr_folder, style="Muted.TLabel").pack(side="left", padx=12)
        self.video = tk.Frame(mid, bg="black", height=300)
        self.video.pack(side="top", fill="both", expand=True)
        self.video.bind("<Configure>", lambda e: self.draw_bar())
        # полоса для титров под картинкой (титры не перекрывают видео)
        self.substrip = tk.Frame(mid, bg="#000000", height=84)
        self.substrip.pack(side="top", fill="x")
        self.substrip.pack_propagate(False)
        self.sublbl = tk.Label(self.substrip, text="", bg="#000000", fg="#ffffff", font=("Segoe UI", 17, "bold"), justify="center", anchor="center")
        self.sublbl.pack(fill="both", expand=True, padx=10, pady=4)
        self.substrip.bind("<Configure>", lambda e: self.sublbl.config(wraplength=max(200, e.width - 30)))
        # управление
        ctl = ttk.Frame(mid)
        ctl.pack(side="top", fill="x")
        self.bar = tk.Canvas(ctl, height=12, bg=C["bg"], highlightthickness=0)
        self.bar.pack(fill="x", padx=4, pady=(4, 2))
        self.bar.bind("<Button-1>", self.on_bar)
        self.bar.bind("<B1-Motion>", self.on_bar)
        self.bar.bind("<Configure>", lambda e: self.draw_bar())
        row = ttk.Frame(ctl)
        row.pack(fill="x", padx=4, pady=2)
        self.btn_play = RButton(row, text="▶ / ❚❚", width=7, command=self.toggle_play, takefocus=False)
        self.btn_play.pack(side="left")
        RButton(row, text="⏪ −2 с", width=6, command=lambda: self.seek_rel(-2), takefocus=False).pack(side="left", padx=(4, 0))
        RButton(row, text="+2 с ⏩", width=6, command=lambda: self.seek_rel(2), takefocus=False).pack(side="left", padx=(2, 0))
        self.timelbl = ttk.Label(row, text="00:00,0 / 00:00,0", width=20)
        self.timelbl.pack(side="left", padx=8)
        ttk.Label(row, text="Скорость:").pack(side="left")
        self.speed = tk.StringVar(value="1×")
        sp = ttk.Combobox(row, textvariable=self.speed, width=5, state="readonly", values=["0,75×", "1×", "1,25×", "1,5×", "1,75×", "2×"])
        sp.pack(side="left", padx=2)
        sp.bind("<<ComboboxSelected>>", lambda e: (self.apply_speed(), self.root.focus_set()))
        row2 = ttk.Frame(ctl)
        row2.pack(fill="x", padx=4, pady=(0, 2))
        ttk.Label(row2, text="Громкость:").pack(side="left")
        self.vol = tk.DoubleVar(value=float((os.environ.get("METR_TEST_VOLUME") if os.environ.get("METR_TEST_SCRIPT") else None) or self.settings.get("volume", 80)))
        vs2 = ttk.Scale(row2, from_=0, to=100, variable=self.vol, length=90, command=lambda v: self.apply_volume(), takefocus=False)
        vs2.pack(side="left", padx=2)
        self.vol_lbl = ttk.Label(row2, text="%d%%" % int(self.vol.get()), width=5)
        self.vol_lbl.pack(side="left")
        self.mute = tk.BooleanVar(value=False)
        ttk.Checkbutton(row2, text="Без звука", variable=self.mute, takefocus=False, command=self.apply_volume).pack(side="left", padx=4)
        row3 = ttk.Frame(ctl)
        row3.pack(fill="x", padx=4, pady=(0, 2))
        self.show_sub = tk.BooleanVar(value=True)
        ttk.Checkbutton(row3, text="Показывать титры", variable=self.show_sub, takefocus=False, command=lambda: setattr(self, "_ov_key", None)).pack(side="left")
        self.follow = tk.BooleanVar(value=True)
        ttk.Checkbutton(row3, text="Редактор следует за видео", variable=self.follow, takefocus=False).pack(side="left", padx=12)
        # редактор
        ed = ttk.LabelFrame(mid, text=" Титр ")
        ed.pack(side="top", fill="x", padx=4, pady=4)
        self.ed_frame = ed
        r1 = ttk.Frame(ed)
        r1.pack(fill="x", padx=4, pady=2)
        self.lbl_n = ttk.Label(r1, text="—", width=14)
        self.lbl_n.pack(side="left")
        self.lbl_cnt = ttk.Label(r1, text="0 / 75")
        self.lbl_cnt.pack(side="left", padx=6)
        self.lbl_warn = ttk.Label(r1, text="", style="Bad.TLabel")
        self.lbl_warn.pack(side="left", padx=6)
        self.text = tk.Text(ed, height=3, bg=C["field"], fg=C["fg"], insertbackground=C["fg"], highlightthickness=1, highlightbackground=C["border"], highlightcolor=C["accent"], wrap="word", font=self.f_text, undo=False, relief="solid", borderwidth=1, padx=4, pady=3)
        self.text.pack(fill="x", padx=4, pady=2)
        self.text.tag_configure("find", background="#ffe066")
        self.text.bind("<KeyRelease>", lambda e: self.on_text_edit())
        self.text.bind("<<Paste>>", lambda e: self.root.after_idle(self.on_text_edit))
        self.text.bind("<<Cut>>", lambda e: self.root.after_idle(self.on_text_edit))
        self.text.bind("<Return>", self.on_text_return)
        self.v_start, self.v_end = tk.StringVar(), tk.StringVar()
        ents = {}
        for which, label in (("start", "Начало"), ("end", "Конец  ")):
            rr = ttk.Frame(ed)
            rr.pack(fill="x", padx=4, pady=1)
            ttk.Label(rr, text=label, width=7).pack(side="left")
            en = ttk.Entry(rr, textvariable=self.v_start if which == "start" else self.v_end, width=13)
            en.pack(side="left", padx=2)
            RButton(rr, text="−0,1 с", width=6, takefocus=False, command=lambda w=which: self.nudge(w, -0.1)).pack(side="left")
            RButton(rr, text="+0,1 с", width=6, takefocus=False, command=lambda w=which: self.nudge(w, 0.1)).pack(side="left", padx=(2, 8))
            RButton(rr, text="= позиция видео", takefocus=False, command=lambda w=which: self.set_to_playhead(w)).pack(side="left")
            en.bind("<Return>", lambda ev, w=which: (self.apply_time_entry(w), "break")[1])
            en.bind("<FocusOut>", lambda ev, w=which: self.apply_time_entry(w))
            ents[which] = en
        e1, e2 = ents["start"], ents["end"]
        r3 = ttk.Frame(ed)
        r3.pack(fill="x", padx=4, pady=(2, 2))
        for t, cmd in (("Разделить", self.split_cue), ("Объединить со след.", self.merge_cue), ("Вставить", self.insert_cue), ("Удалить", self.delete_cue)):
            RButton(r3, text=t, kind="danger" if t == "Удалить" else "normal", command=cmd, takefocus=False).pack(side="left", padx=(0, 4))
        RButton(r3, text="Отменить", command=self.do_undo, takefocus=False).pack(side="left", padx=(12, 4))
        RButton(r3, text="Повторить", command=self.do_redo, takefocus=False).pack(side="left", padx=(0, 4))
        r4 = ttk.Frame(ed)
        r4.pack(fill="x", padx=4, pady=(2, 6))
        RButton(r4, text="Найти/заменить", command=self.find_dialog, takefocus=False).pack(side="left", padx=(0, 4))
        RButton(r4, text="В словарь", command=self.add_to_glossary, takefocus=False).pack(side="left", padx=(0, 4))
        RButton(r4, text="Отсмотрено и далее ▶", kind="accent", command=self.mark_reviewed, takefocus=False).pack(side="right")
        RButton(r4, text="Сохранить", command=self.save, takefocus=False).pack(side="right", padx=4)
        # правая панель: титры
        right = ttk.Frame(pw)
        pw.add(right, weight=3)
        ttk.Label(right, text="Титры файла (клик — перемотка)").pack(side="top", anchor="w", padx=4, pady=(4, 0))
        cols = ("n", "start", "end", "text", "len")
        self.tree = ttk.Treeview(right, columns=cols, show="headings", selectmode="browse")
        for c, t, w in (("n", "№", 40), ("start", "Начало", 92), ("end", "Конец", 92), ("text", "Текст", 260), ("len", "Симв.", 46)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w" if c == "text" else "center", stretch=(c == "text"))
        vs3 = ttk.Scrollbar(right, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vs3.set)
        vs3.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True, padx=(4, 0), pady=(2, 4))
        self.tree.tag_configure("odd", background=C["row_b"])
        self.tree.tag_configure("over", foreground=C["over"])
        self.tree.tag_configure("bad", background=C["bad"])
        self.tree.tag_configure("cur", background="#B8D9FF")
        self.tree.bind("<ButtonRelease-1>", self.on_tree_click)
        self.tree.bind("<KeyRelease>", self.on_tree_key)
        self.keymap = {}
        self.build_keys()
        for w in (r, self.text, e1, e2, self.tree, self.lib, se, cb, self.cb_root, sp):
            w.bind("<KeyPress>", self.on_key)
        self.root.after(300, self.set_sashes)
        self._sash_auto = None
        self.pw.bind("<Configure>", self.on_pw_configure, add="+")
        self.pw.bind("<ButtonRelease-1>", self.on_pw_release, add="+")

    def set_sashes(self):
        try:
            W = self.pw.winfo_width()
            if W > 900:
                self.pw.sashpos(0, int(W * 0.34))
                self.pw.sashpos(1, W - 400)
                self._sash_auto = (self.pw.sashpos(0), W)
        except Exception:
            pass

    def on_pw_configure(self, ev=None):
        try:
            W = self.pw.winfo_width()
            if W <= 900 or self._sash_auto is None:
                return
            if W != self._sash_auto[1] and abs(self.pw.sashpos(0) - self._sash_auto[0]) <= 3:
                self.set_sashes()
        except Exception:
            pass

    def on_pw_release(self, ev=None):
        try:
            if self._sash_auto is not None and abs(self.pw.sashpos(0) - self._sash_auto[0]) > 3:
                self._sash_auto = (-10**6, self._sash_auto[1])
        except Exception:
            pass

    # ───────────────────────── клавиши ─────────────────────────
    def build_keys(self):
        k = {}
        def add(ctrl, alt, shift, vk, fn):
            k[(ctrl, alt, shift, vk)] = fn
        add(True, False, False, VK["space"], self.toggle_play)
        add(False, False, False, VK["f8"], self.toggle_play)
        add(True, False, False, VK["left"], lambda: self.seek_rel(-2))
        add(True, False, False, VK["right"], lambda: self.seek_rel(2))
        add(True, False, True, VK["left"], lambda: self.seek_rel(-10))
        add(True, False, True, VK["right"], lambda: self.seek_rel(10))
        add(True, False, False, VK["up"], lambda: self.goto_cue(-1))
        add(True, False, False, VK["down"], lambda: self.goto_cue(1))
        add(False, False, False, VK["f6"], lambda: self.change_speed(-1))
        add(False, False, False, VK["f7"], lambda: self.change_speed(1))
        add(False, False, False, VK["f1"], self.show_help)
        add(False, False, False, VK["esc"], lambda: self.tree.focus_set())
        add(True, False, False, VK["S"], self.save)
        add(True, False, False, VK["enter"], self.mark_reviewed)
        add(True, False, False, VK["N"], self.open_next_unreviewed)
        add(True, False, False, VK["Z"], self.do_undo)
        add(True, False, False, VK["Y"], self.do_redo)
        add(True, False, False, VK["K"], self.split_cue)
        add(True, False, False, VK["J"], self.merge_cue)
        add(True, False, False, VK["I"], self.insert_cue)
        add(True, False, False, VK["delete"], self.delete_cue)
        add(True, False, False, VK["F"], self.find_dialog)
        add(True, False, False, VK["D"], self.add_to_glossary)
        add(True, False, False, VK["lb"], lambda: self.set_to_playhead("start"))
        add(True, False, False, VK["rb"], lambda: self.set_to_playhead("end"))
        add(False, True, False, VK["left"], lambda: self.nudge("start", -0.1))
        add(False, True, False, VK["right"], lambda: self.nudge("start", 0.1))
        add(False, True, True, VK["left"], lambda: self.nudge("end", -0.1))
        add(False, True, True, VK["right"], lambda: self.nudge("end", 0.1))
        self.keymap = k
        self.plain = {(False, VK["space"]): self.toggle_play, (False, VK["lb"]): lambda: self.set_to_playhead("start"),
                      (False, VK["rb"]): lambda: self.set_to_playhead("end")}

    def on_key(self, e):
        st = e.state
        ctrl, shift, alt = bool(st & 0x4), bool(st & 0x1), bool(st & 0x20000)
        fn = self.keymap.get((ctrl, alt, shift, e.keycode))
        if fn is None and not ctrl and not alt:
            if isinstance(e.widget, (tk.Text, tk.Entry, ttk.Entry, ttk.Combobox)):
                return None
            fn = self.plain.get((shift, e.keycode))
        if fn is None:
            return None
        try:
            fn()
        except Exception as ex:
            self.on_exc(type(ex), ex, ex.__traceback__)
        return "break"

    def on_exc(self, et, ev, tb):
        msg = "".join(traceback.format_exception(et, ev, tb))
        log_error(msg)
        try:
            self.flash("Ошибка: " + str(ev))
        except Exception:
            pass

    def flash(self, msg):
        self.status.set(msg)

    # ───────────────────────── плеер ─────────────────────────
    def init_player(self):
        self.root.update()
        if mpv is None:
            messagebox.showerror(APP_TITLE, "Не удалось загрузить видеоплеер (libmpv):\n" + str(MPV_ERR))
            return
        try:
            self.p = mpv.MPV(wid=str(int(self.video.winfo_id())), vo="gpu", video_align_y=-1, hwdec="auto-safe", keep_open="yes", idle="yes", osc="no",
                             input_default_bindings="no", input_vo_keyboard="no", input_cursor="no", cursor_autohide="no",
                             sub_auto="no", audio_display="no", hr_seek="yes", ytdl="no", config="no", load_scripts="no",
                             osd_level=0, volume_max=100, force_window="yes", volume=int(self.vol.get()), screenshot_directory=core.LOCAL)
            self.pv = {}
            for _n in ("time-pos", "duration", "pause", "eof-reached"):
                self.p.observe_property(_n, lambda n, v: self.pv.__setitem__(n, v))

            @self.p.event_callback("end-file")
            def _eof(ev):
                try:
                    d = ev.as_dict()
                    if str(d.get("reason", b"")).lower().find("error") >= 0 or d.get("reason") in (b"error", "error"):
                        self.q.put(("playerr", str(d)))
                except Exception:
                    pass
        except Exception as ex:
            self.p = None
            log_error("mpv init: " + traceback.format_exc())
            messagebox.showerror(APP_TITLE, "Не удалось запустить видеоплеер:\n" + str(ex))

    def pget(self, name):
        """Значения свойств плеера берём из кэша наблюдателей: синхронные вызовы mpv из потока Tk при встроенном окне могут зависнуть."""
        return getattr(self, "pv", {}).get(name.replace("_", "-"))

    def pcmd(self, *args):
        if not self.p:
            return
        try:
            self.p.command_async(*args)
        except Exception:
            log_error("mpv cmd " + str(args[:2]) + ": " + traceback.format_exc())

    def pset(self, name, value):
        if isinstance(value, bool):
            value = "yes" if value else "no"
        self.pcmd("set", name, str(value))

    def pos(self):
        if not self.p:
            return None
        tgt, ts = self._seek_to
        if tgt is not None and time.time() - ts < 0.35:
            return tgt
        return self.pget("time_pos")

    def seek(self, t):
        if not self.p or not self.cur:
            return
        t = max(0.0, t)
        if self.duration:
            t = min(t, max(0.0, self.duration - 0.05))
        self.pcmd("seek", f"{t:.3f}", "absolute+exact")
        self._seek_to = (t, time.time())
        self._ov_key = None
        self.sync_to(t, force=True)

    def seek_rel(self, d):
        t = self.pos()
        if t is not None:
            self.seek(t + d)

    def toggle_play(self):
        if not self.p or not self.cur:
            return
        if self.pget("eof_reached"):
            self.seek(0)
            self.pset("pause", False)
        else:
            self.pset("pause", not bool(self.pget("pause")))
            self.pv["pause"] = not bool(self.pget("pause"))

    def apply_speed(self):
        try:
            v = float(self.speed.get().replace("×", "").replace(",", "."))
            if self.p:
                self.pset("speed", v)
        except Exception:
            pass

    def change_speed(self, d):
        vals = ["0,75×", "1×", "1,25×", "1,5×", "1,75×", "2×"]
        i = max(0, min(len(vals) - 1, vals.index(self.speed.get()) + d if self.speed.get() in vals else 1))
        self.speed.set(vals[i])
        self.apply_speed()

    def apply_volume(self):
        try:
            self.vol_lbl.config(text="%d%%" % int(float(self.vol.get())))
        except Exception:
            pass
        if self.p:
            self.pset("mute", bool(self.mute.get()))
            self.pset("volume", int(float(self.vol.get())))

    def set_overlay(self, text):
        if not self.p:
            return
        if not text:
            self.sublbl.config(text="")
            return
        self.sublbl.config(text=text)
        return
        ass = "{\\an2\\pos(640,690)\\fnArial\\fs40\\b1\\bord5\\shad0\\1c&HFFFFFF&\\3c&H2A2A2A&\\3a&H40&}" + ass_escape(text)
        self.pcmd("osd-overlay", 1, "ass-events", ass, 1280, 720)

    # ───────────────────────── индекс титров ─────────────────────────
    def reindex(self):
        self.starts = [c.start for c in self.cues]

    def cue_at(self, t):
        if t is None or not self.cues:
            return -1
        i = bisect.bisect_right(self.starts, t + 1e-6) - 1
        for j in range(i, max(-1, i - 4), -1):
            if j >= 0 and self.cues[j].start - 1e-6 <= t < self.cues[j].end:
                return j
        return -1

    def sync_to(self, t, force=False):
        """Подсветка текущего титра по позиции t; редактор следует за видео."""
        idx = self.cue_at(t)
        if idx != self.hl:
            old = self.hl
            self.hl = idx
            for j in (old, idx):
                if 0 <= j < len(self.cues):
                    self.refresh_row(j, text_only=False)
        if idx >= 0 and idx != self.sel and (force or self.follow.get()):
            busy = self.root.focus_get() is self.text and time.time() - self._last_edit < 3.0
            if not busy:
                self.select_cue(idx, seek=False)

    def tick(self):
        try:
            self._tick()
        except Exception:
            log_error("tick: " + traceback.format_exc())
        self.root.after(50, self.tick)

    def _tick(self):
        try:
            while True:
                self.handle_msg(self.q.get_nowait())
        except queue.Empty:
            pass
        if not self.p or not self.cur:
            return
        t = self.pos()
        dur = self.pget("duration") or 0.0
        if dur and abs(dur - self.duration) > 0.01:
            self.duration = dur
            self.draw_bar()
            if self.cur.get("dur") != round(dur, 2):
                self.cur["dur"] = round(dur, 2)
                core.save_local_duration(self.cur["base"], dur)
                self.update_lib_row(self.cur)
        if t is None:
            return
        paused = bool(self.pget("pause")) or bool(self.pget("eof_reached"))
        self.timelbl.config(text=f"{fmt_clock(t)} / {fmt_clock(self.duration)}")
        self.move_playhead(t)
        self.sync_to(t, force=(paused and self._was_playing))
        self._was_playing = not paused
        idx = self.hl
        txt = self.cues[idx].text if (0 <= idx < len(self.cues) and self.show_sub.get() and not self.cur.get("burned")) else ""
        key = (idx, txt)
        if key != self._ov_key:
            self._ov_key = key
            self.set_overlay(txt)
        now = time.time()
        if self.dirty and now - self._last_draft > 30:
            self._last_draft = now
            self.save_draft()

    # ───────────────────────── полоса перемотки ─────────────────────────
    def draw_bar(self):
        c = self.bar
        c.delete("all")
        w, h = c.winfo_width(), c.winfo_height()
        if w < 10:
            return
        _round_rect(c, 1, 2, w - 1, h - 2, (h - 4) / 2, fill="#E5E5EA", outline="#E5E5EA")
        if self.duration and self.cues:
            for cu in self.cues:
                x0 = 2 + (w - 4) * cu.start / self.duration
                x1 = 2 + (w - 4) * cu.end / self.duration
                col = C["over"] if cu.length() > self.limit else C["accent"]
                c.create_rectangle(x0, 4, max(x1, x0 + 1), h - 4, fill=col, outline="")
        c.create_line(2, 0, 2, h, fill="#1C1C1E", width=2, tags="ph")

    def move_playhead(self, t):
        w, h = self.bar.winfo_width(), self.bar.winfo_height()
        if not self.duration:
            return
        x = 2 + (w - 4) * min(1.0, max(0.0, t / self.duration))
        self.bar.coords("ph", x, 2, x, h - 2)

    def on_bar(self, e):
        if not self.duration:
            return
        w = self.bar.winfo_width()
        self.seek(self.duration * min(1.0, max(0.0, (e.x - 2) / max(1, w - 4))))
        return "break"

    # ───────────────────────── фоновые потоки ─────────────────────────
    def start_background(self):
        self.load_cache()
        self.rescan()
        threading.Thread(target=self.status_loop, daemon=True).start()
        threading.Thread(target=self.beat_loop, daemon=True).start()
        if not core.central_ok():
            self.flash("Нет доступа к " + G.CENTRAL + " — статусы и замки недоступны (только просмотр).")

    def cache_path(self):
        return os.path.join(core.LOCAL, "library_cache.json")

    def load_cache(self):
        try:
            with open(self.cache_path(), "r", encoding="utf-8") as f:
                d = json.load(f)
            if d.get("roots") == self.roots:
                self.set_entries(d["entries"])
                self.flash(f"Список из кэша: {len(self.entries)} файлов; обновляю…")
        except Exception:
            pass

    def rescan(self):
        if self._scan_busy:
            return
        self._scan_busy = True
        self.counter = [0]
        roots = list(self.roots)

        def work():
            try:
                res = core.scan_roots(roots, self.counter)
                self.q.put(("scan", roots, res))
            except Exception:
                log_error("scan: " + traceback.format_exc())
                self.q.put(("scan", roots, None))

        threading.Thread(target=work, daemon=True).start()
        self.flash("Сканирую папки…")
        self.root.after(500, self.scan_progress)

    def scan_progress(self):
        if self._scan_busy:
            self.flash(f"Сканирую папки… просмотрено {self.counter[0]} объектов")
            self.root.after(500, self.scan_progress)

    def status_loop(self):
        cs, cl = {}, {}
        while not self.stop_ev.is_set():
            try:
                st = core.list_dir_json(G.STATUS_DIR, cs)
                lk = core.list_dir_json(G.LOCK_DIR, cl)
                self.q.put(("status", st, lk))
            except Exception:
                log_error("status_loop: " + traceback.format_exc())
            self.stop_ev.wait(15)

    def beat_loop(self):
        while not self.stop_ev.wait(30):
            c = self.cur
            if c and not self.readonly:
                try:
                    core.heartbeat(c["base"], self.user)
                except Exception:
                    pass

    def handle_msg(self, m):
        k = m[0]
        if k == "scan":
            self._scan_busy = False
            if m[2] is None:
                self.flash("Не удалось просканировать папки (см. журнал).")
                return
            if m[1] != self.roots:
                return
            self.set_entries(m[2])
            try:
                with open(self.cache_path(), "w", encoding="utf-8") as f:
                    json.dump(dict(roots=self.roots, entries=m[2]), f, ensure_ascii=False)
            except Exception:
                pass
            self.flash(f"Найдено файлов с титрами: {len(self.entries)}")
        elif k == "status":
            if m[1] is not None:
                self.stat = m[1]
            if m[2] is not None:
                self.lockd = m[2]
            self.apply_status()
        elif k == "playerr":
            self.flash("Видео не воспроизводится: " + m[1][:150])
            messagebox.showwarning(APP_TITLE, "Не удалось воспроизвести это видео.\nТитры можно править без картинки, но проверить их по видео не получится.\n\n" + m[1][:300])

    # ───────────────────────── библиотека ─────────────────────────
    def set_entries(self, entries):
        self.entries = entries
        self.by_key = {e["key"]: e for e in entries}
        for e in entries:
            e["dur"] = self.durs.get(G.norm_base(e["base"]))
        if self.cur:
            n = self.by_key.get(self.cur["key"])
            if n:
                self.cur = n
        roots = ["Все папки"] + [os.path.basename(r.rstrip("\\")) or r for r in self.roots]
        self.cb_root.config(values=roots)
        self.apply_status(rebuild=True)

    def entry_status(self, e):
        st = self.stat.get(e["key"])
        lk = self.lockd.get(e["key"])
        return core.status_text(st, lk), core.status_kind(st, lk)

    def apply_status(self, rebuild=False):
        changed = False
        for e in self.entries:
            s = self.entry_status(e)
            if e.get("_s") != s:
                e["_s"] = s
                changed = True
        if rebuild or (changed and self.flt.get() != "Все"):
            self.apply_filter()
        elif changed:
            for e in self.view:
                self.update_lib_row(e)

    def schedule_filter(self):
        if getattr(self, "_flt_job", None):
            self.root.after_cancel(self._flt_job)
        self._flt_job = self.root.after(250, self.apply_filter)

    def apply_filter(self):
        self._flt_job = None
        q = self.search.get().lower().split()
        f = self.flt.get()
        rsel = self.rootflt.get()
        rootpath = None
        if rsel != "Все папки":
            for r in self.roots:
                if (os.path.basename(r.rstrip("\\")) or r) == rsel:
                    rootpath = r
        res = []
        for e in self.entries:
            kind = e.get("_s", ("", "none"))[1]
            if f == "Не отсмотрено" and kind in ("reviewed",):
                continue
            if f == "В работе (заняты)" and kind != "lock":
                continue
            if f == "Правки без отметки" and kind != "edited":
                continue
            if f == "Отсмотрено" and kind != "reviewed":
                continue
            if rootpath and e["root"] != rootpath:
                continue
            if q:
                hay = (e["name"] + " " + e["folder"]).lower()
                if not all(w in hay for w in q):
                    continue
            res.append(e)
        keyf = {"name": lambda e: e["name"].lower(), "folder": lambda e: e["folder"].lower(), "dur": lambda e: e.get("dur") or 0,
                "status": lambda e: e.get("_s", ("", ""))[0], "date": lambda e: e.get("mtime", 0)}[self.sort_col]
        res.sort(key=keyf, reverse=self.sort_rev)
        self.view = res
        yv = self.lib.yview()[0]
        self.lib.delete(*self.lib.get_children())
        for i, e in enumerate(res):
            e["_iid"] = str(i)
            self.lib.insert("", "end", iid=str(i), values=self.lib_values(e), tags=self.lib_tags(e))
        if yv:
            self.lib.yview_moveto(yv)
        self.cnt.set(f"Показано {len(res)} из {len(self.entries)}")

    def lib_values(self, e):
        d = ""
        if e.get("mtime"):
            d = time.strftime("%d.%m.%y", time.localtime(e["mtime"]))
        folder = e["folder"].rstrip("\\").replace("/", "\\").split("\\")[-1]
        kind = e.get("_s", ("", "none"))[1]
        mark = {"reviewed": "● ", "lock": "● ", "edited": "◐ "}.get(kind, "○ ")
        return (e["name"], folder, fmt_dur(e.get("dur")), mark + e.get("_s", ("не отсмотрено", ""))[0], d)

    def lib_tags(self, e):
        t = []
        try:
            if self.view.index(e) % 2:
                t.append("odd")
        except ValueError:
            pass
        if self.cur is e:
            t.append("current")
        return tuple(t)

    def update_lib_row(self, e):
        iid = e.get("_iid")
        if iid is not None and self.lib.exists(iid) and 0 <= int(iid) < len(self.view) and self.view[int(iid)] is e:
            self.lib.item(iid, values=self.lib_values(e), tags=self.lib_tags(e))

    def sort_by(self, col):
        if self.sort_col == col:
            self.sort_rev = not self.sort_rev
        else:
            self.sort_col, self.sort_rev = col, (col == "date")
        self.apply_filter()

    def on_lib_open(self, e=None):
        sel = self.lib.selection()
        if sel:
            self.open_entry(self.view[int(sel[0])])
        return "break"

    def open_next_unreviewed(self):
        if not self.view:
            self.flash("В списке нет файлов (проверьте фильтр).")
            return
        start = 0
        if self.cur is not None and self.cur in self.view:
            start = self.view.index(self.cur) + 1
        n = len(self.view)
        for k in range(n):
            e = self.view[(start + k) % n]
            if e is self.cur:
                continue
            kind = e.get("_s", ("", "none"))[1]
            if kind in ("none", "edited"):
                self.open_entry(e)
                self.lib.selection_set(e["_iid"])
                self.lib.see(e["_iid"])
                return
        messagebox.showinfo(APP_TITLE, "Неотсмотренных файлов в текущем списке больше нет.")

    # ───────────────────────── таблица титров ─────────────────────────
    def row_values(self, i):
        c = self.cues[i]
        return (i + 1, core.fmt_ts(c.start), core.fmt_ts(c.end), c.text.replace("\n", " ↵ "), c.length())

    def row_tags(self, i):
        c = self.cues[i]
        t = ["odd"] if i % 2 else []
        if c.length() > self.limit:
            t.append("over")
        if c.end <= c.start or (i + 1 < len(self.cues) and self.cues[i + 1].start < c.end - 0.001):
            t.append("bad")
        if i == self.hl:
            t.append("cur")
        return tuple(t)

    def fill_cues(self):
        self.tree.delete(*self.tree.get_children())
        for i in range(len(self.cues)):
            self.tree.insert("", "end", iid=str(i), values=self.row_values(i), tags=self.row_tags(i))
        self.reindex()
        self.draw_bar()

    def refresh_row(self, i, text_only=True):
        if 0 <= i < len(self.cues) and self.tree.exists(str(i)):
            self.tree.item(str(i), values=self.row_values(i), tags=self.row_tags(i))
        if i - 1 >= 0 and self.tree.exists(str(i - 1)):
            self.tree.item(str(i - 1), tags=self.row_tags(i - 1))

    def on_tree_click(self, e):
        row = self.tree.identify_row(e.y)
        if row:
            self.select_cue(int(row), seek=True)

    def on_tree_key(self, e):
        if e.keysym in ("Up", "Down", "Prior", "Next", "Home", "End") and not (e.state & 0x4):
            sel = self.tree.selection()
            if sel and int(sel[0]) != self.sel:
                self.select_cue(int(sel[0]), seek=True)

    def select_cue(self, i, seek=False):
        if not (0 <= i < len(self.cues)):
            return
        self.sel = i
        if self.tree.selection() != (str(i),):
            self.tree.selection_set(str(i))
        self.tree.see(str(i))
        self.load_editor()
        if seek:
            self.seek(self.cues[i].start + 0.02)

    def goto_cue(self, d):
        if not self.cues:
            return
        t = self.pos() or 0.0
        cur = self.cue_at(t)
        if d < 0:
            if cur >= 0 and t - self.cues[cur].start > 0.6:
                j = cur
            else:
                j = (cur if cur >= 0 else bisect.bisect_right(self.starts, t) - 1) - 1
                if cur < 0:
                    j = bisect.bisect_left(self.starts, t - 0.6) - 1
        else:
            j = (cur if cur >= 0 else bisect.bisect_right(self.starts, t) - 1) + 1
        j = max(0, min(len(self.cues) - 1, j))
        self.select_cue(j, seek=True)

    # ───────────────────────── редактор ─────────────────────────
    def load_editor(self):
        self._loading = True
        try:
            self.text.delete("1.0", "end")
            self.text.tag_remove("find", "1.0", "end")
            if 0 <= self.sel < len(self.cues):
                c = self.cues[self.sel]
                self.text.insert("1.0", c.text)
                self.v_start.set(core.fmt_ts(c.start))
                self.v_end.set(core.fmt_ts(c.end))
                self.lbl_n.config(text=f"№ {self.sel + 1} из {len(self.cues)}")
            else:
                self.v_start.set("")
                self.v_end.set("")
                self.lbl_n.config(text="—")
        finally:
            self._loading = False
        self.update_counter()

    def update_counter(self):
        if not (0 <= self.sel < len(self.cues)):
            self.lbl_cnt.config(text="")
            self.lbl_warn.config(text="")
            return
        c = self.cues[self.sel]
        n = c.length()
        self.lbl_cnt.config(text=f"{n} / {self.limit}", style="Bad.TLabel" if n > self.limit else ("Warn.TLabel" if n > self.limit * 0.9 else "Ok.TLabel"))
        w = []
        if n > self.limit:
            w.append(f"превышение на {n - self.limit}")
        if c.end <= c.start:
            w.append("конец не позже начала")
        elif self.sel + 1 < len(self.cues) and self.cues[self.sel + 1].start < c.end - 0.001:
            w.append("заходит на следующий титр")
        self.lbl_warn.config(text="; ".join(w))
        bad = n > self.limit
        self.text.config(background="#3b2226" if bad else C["field"])

    def on_text_return(self, e):
        if self.readonly:
            return "break"
        if self.text.get("1.0", "end-1c").count("\n") >= 1:
            return "break"     # не больше двух строк

    def on_text_edit(self):
        if self._loading or self.readonly or not (0 <= self.sel < len(self.cues)):
            return
        new = self.text.get("1.0", "end-1c").replace("\r", "")
        c = self.cues[self.sel]
        if new == c.text:
            return
        if new.count("\n") >= 2:
            ls = new.split("\n")
            new = ls[0] + "\n" + " ".join(x.strip() for x in ls[1:])
            ins = self.text.index("insert")
            self._loading = True
            self.text.delete("1.0", "end")
            self.text.insert("1.0", new)
            self._loading = False
            try:
                self.text.mark_set("insert", ins)
            except tk.TclError:
                pass
        self.push_undo("text", self.sel)
        c.text = new
        self._last_edit = time.time()
        self.mark_dirty()
        self.refresh_row(self.sel)
        self.update_counter()
        self.draw_bar_soft()
        self._ov_key = None

    def draw_bar_soft(self):
        if getattr(self, "_bar_job", None):
            return
        self._bar_job = self.root.after(500, lambda: (setattr(self, "_bar_job", None), self.draw_bar()))

    def apply_time_entry(self, which):
        if self.readonly or not (0 <= self.sel < len(self.cues)):
            return
        c = self.cues[self.sel]
        var = self.v_start if which == "start" else self.v_end
        v = core.parse_ts(var.get())
        old = c.start if which == "start" else c.end
        if v is None:
            var.set(core.fmt_ts(old))
            return
        if abs(v - old) < 0.0005:
            return
        self.push_undo("time", self.sel)
        setattr(c, which, v)
        self.after_time_change()

    def after_time_change(self):
        c = self.cues[self.sel]
        self.v_start.set(core.fmt_ts(c.start))
        self.v_end.set(core.fmt_ts(c.end))
        self.mark_dirty()
        self.reindex()
        self.refresh_row(self.sel)
        self.update_counter()
        self.draw_bar_soft()
        self._ov_key = None

    def nudge(self, which, d):
        if not self.guard_edit() or not (0 <= self.sel < len(self.cues)):
            return
        c = self.cues[self.sel]
        self.push_undo("time", self.sel)
        setattr(c, which, max(0.0, getattr(c, which) + d))
        self.after_time_change()
        t = getattr(c, which)
        self.seek(t if which == "start" else max(c.start, t - 0.3))

    def set_to_playhead(self, which):
        if not self.guard_edit() or not (0 <= self.sel < len(self.cues)):
            return
        t = self.pos()
        if t is None:
            return
        c = self.cues[self.sel]
        self.push_undo("time", self.sel)
        setattr(c, which, round(t, 3))
        self.after_time_change()

    def guard_edit(self):
        if not self.cur:
            return False
        if self.readonly:
            self.flash("Файл открыт только для просмотра — правка недоступна.")
            return False
        return True

    # ───────────────────────── правка: отмена, операции ─────────────────────────
    def snapshot(self):
        return ([c.copy() for c in self.cues], self.sel)

    def push_undo(self, kind, idx):
        k0, i0, t0 = self._undo_kind
        now = time.time()
        if kind == "text" and k0 == "text" and i0 == idx and now - t0 < 1.5:
            self._undo_kind = (kind, idx, now)
            return
        self.undo_stack.append(self.snapshot())
        if len(self.undo_stack) > 300:
            del self.undo_stack[:100]
        self.redo_stack.clear()
        self._undo_kind = (kind, idx, now)

    def restore(self, snap):
        self.cues = [c.copy() for c in snap[0]]
        self.sel = min(snap[1], len(self.cues) - 1)
        self.hl = -1
        self.fill_cues()
        if self.sel >= 0:
            self.select_cue(self.sel)
        else:
            self.load_editor()
        self.mark_dirty()
        self._ov_key = None

    def do_undo(self):
        if not self.guard_edit():
            return
        if not self.undo_stack:
            self.flash("Нечего отменять.")
            return
        self.redo_stack.append(self.snapshot())
        self.restore(self.undo_stack.pop())
        self._undo_kind = (None, -1, 0)

    def do_redo(self):
        if not self.guard_edit() or not self.redo_stack:
            return
        self.undo_stack.append(self.snapshot())
        self.restore(self.redo_stack.pop())
        self._undo_kind = (None, -1, 0)

    def mark_dirty(self):
        if not self.dirty:
            self.dirty = True
        self.update_title()

    def update_title(self):
        try:
            if self.cur:
                self.hdr_name.set(self.cur["name"] + (" ● изменено" if self.dirty else "") + (" [только просмотр]" if self.readonly else ""))
                self.hdr_folder.set(self.cur.get("folder", ""))
            else:
                self.hdr_name.set("Файл не открыт")
                self.hdr_folder.set("Выберите видео в списке слева")
        except Exception:
            pass
        if self.cur:
            mark = " ● изменено" if self.dirty else ""
            ro = " [только просмотр]" if self.readonly else ""
            self.root.title(f"{self.cur['name']}{mark}{ro} — {APP_TITLE}")
        else:
            self.root.title(APP_TITLE)

    def split_cue(self):
        if not self.guard_edit() or not (0 <= self.sel < len(self.cues)):
            return
        c = self.cues[self.sel]
        flat = c.text.replace("\n", " ")
        t = self.pos()
        in_cue = t is not None and c.start + 0.2 < t < c.end - 0.2
        if self.root.focus_get() is self.text:
            off = len(self.text.get("1.0", "insert").replace("\n", " "))
        else:
            off = int(len(flat) * (t - c.start) / (c.end - c.start)) if in_cue else len(flat) // 2
            sp = [i for i, ch in enumerate(flat) if ch == " "]
            if sp:
                off = min(sp, key=lambda i: abs(i - off))
        a, b = flat[:off].strip(), flat[off:].strip()
        if not a or not b:
            sp = [i for i, ch in enumerate(flat) if ch == " "]
            if not sp:
                self.flash("Титр нельзя разделить: в нём одно слово.")
                return
            m = min(sp, key=lambda i: abs(i - len(flat) // 2))
            a, b = flat[:m].strip(), flat[m:].strip()
        if in_cue:
            T = t
        else:
            T = c.start + (c.end - c.start) * len(a) / max(1, len(a) + len(b))
        self.push_undo("split", self.sel)
        c2 = Cue(T, c.end, rewrap(b))
        c.end = T
        c.text = rewrap(a)
        self.cues.insert(self.sel + 1, c2)
        self.struct_changed(self.sel + 1)

    def merge_cue(self):
        if not self.guard_edit() or not (0 <= self.sel < len(self.cues) - 1):
            self.flash("Нет следующего титра для объединения.")
            return
        a, b = self.cues[self.sel], self.cues[self.sel + 1]
        self.push_undo("merge", self.sel)
        a.text = rewrap(a.text + " " + b.text)
        a.end = max(a.end, b.end)
        del self.cues[self.sel + 1]
        self.struct_changed(self.sel)

    def delete_cue(self):
        if not self.guard_edit() or not (0 <= self.sel < len(self.cues)):
            return
        self.push_undo("delete", self.sel)
        del self.cues[self.sel]
        self.struct_changed(min(self.sel, len(self.cues) - 1))

    def insert_cue(self):
        if not self.guard_edit():
            return
        t = self.pos() or 0.0
        i = bisect.bisect_right(self.starts, t)
        end = t + 2.0
        if i < len(self.cues):
            end = min(end, self.cues[i].start - 0.04)
        if i > 0 and self.cues[i - 1].end > t:
            t = self.cues[i - 1].end + 0.04
            end = max(end, t + 0.5)
        if end <= t:
            end = t + 0.5
        self.push_undo("insert", i)
        self.cues.insert(i, Cue(t, end, ""))
        self.struct_changed(i)
        self.text.focus_set()

    def struct_changed(self, new_sel):
        self.hl = -1
        self.fill_cues()
        self.sel = new_sel
        if new_sel >= 0:
            self.select_cue(new_sel)
        else:
            self.load_editor()
        self.mark_dirty()
        self._ov_key = None

    # ───────────────────────── файл: открыть / сохранить ─────────────────────────
    def draft_path(self, e):
        return os.path.join(core.DRAFTS, G.key_name(e["base"]) + ".json")

    def save_draft(self):
        if not (self.cur and self.dirty):
            return
        try:
            d = dict(sub=self.cur["sub"], sub_mtime=self.open_mtime, time=time.time(), cues=[[c.start, c.end, c.text] for c in self.cues])
            with open(self.draft_path(self.cur), "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False)
            self.flash("Черновик сохранён локально " + time.strftime("%H:%M:%S"))
        except Exception:
            pass

    def drop_draft(self, e):
        try:
            os.remove(self.draft_path(e))
        except OSError:
            pass

    def confirm_leave(self):
        """True — можно закрывать текущий файл."""
        if not (self.cur and self.dirty):
            return True
        a = messagebox.askyesnocancel(APP_TITLE, "В этом файле есть несохранённые правки.\nСохранить их?", icon="warning")
        if a is None:
            return False
        if a:
            return self.save()
        self.drop_draft(self.cur)
        return True

    def close_current(self):
        c = self.cur
        if c and not self.readonly:
            try:
                core.release_lock(c["base"], self.user)
            except Exception:
                pass
        self.cur = None
        self.dirty = False
        self.readonly = False
        try:
            self.sublbl.config(text="")
        except Exception:
            pass
        self._ov_key = None
        if c:
            self.update_lib_row(c)

    def open_entry(self, e):
        if e is self.cur:
            return
        if not self.confirm_leave():
            return
        old = self.cur
        self.close_current()
        ro = False
        if core.central_ok() or True:
            try:
                core.ensure_central()
                ok, info = core.acquire_lock(e["base"], self.user)
                if not ok:
                    who = (info or {}).get("user", "?")
                    host = (info or {}).get("host", "")
                    ro = messagebox.askyesno(APP_TITLE, f"Этот файл сейчас правит {who} (компьютер {host}).\n\nОткрыть только для просмотра?")
                    if not ro:
                        return
                    ro = True
            except Exception as ex:
                log_error("lock: " + traceback.format_exc())
                if not messagebox.askyesno(APP_TITLE, f"Не удалось поставить отметку «в работе» (нет доступа к {G.CENTRAL}):\n{ex}\n\nОткрыть только для просмотра?"):
                    return
                ro = True
        try:
            cues, raw = core.read_srt(e["sub"])
            self.open_mtime = os.stat(core.lp(e["sub"])).st_mtime
        except Exception as ex:
            if not ro:
                core.release_lock(e["base"], self.user)
            messagebox.showerror(APP_TITLE, f"Не удалось прочитать файл титров:\n{e['sub']}\n\n{ex}")
            return
        self.cur = e
        self.readonly = ro
        self.cues, self.orig_raw = cues, raw
        self.undo_stack, self.redo_stack, self._undo_kind = [], [], (None, -1, 0)
        self.dirty = False
        self.sel, self.hl = -1, -1
        self.duration = float(e.get("dur") or 0)
        # черновик
        try:
            dp = self.draft_path(e)
            if os.path.exists(dp) and not ro:
                with open(dp, "r", encoding="utf-8") as f:
                    d = json.load(f)
                if abs(d.get("sub_mtime", 0) - self.open_mtime) < 1 and messagebox.askyesno(APP_TITLE, "Найден несохранённый черновик правок этого файла (после сбоя или закрытия без сохранения).\nВосстановить?"):
                    self.cues = [Cue(*x) for x in d["cues"]]
                    self.dirty = True
                else:
                    self.drop_draft(e)
        except Exception:
            pass
        self.fill_cues()
        self.text.config(state="disabled" if ro else "normal")
        if ro:
            self.banner.config(text="  Только просмотр: файл занят другим человеком — правка и сохранение отключены.")
            self.banner.pack(side="top", fill="x", before=self.pw)
        else:
            self.banner.pack_forget()
        if e.get("burned"):
            self.flash("Оригинала видео нет — открыт ролик с вшитыми титрами; наложение титров отключено.")
        if self.cues:
            self.select_cue(0)
        else:
            self.load_editor()
        self.update_title()
        self._ov_key = None
        self._was_playing = False
        self.update_lib_row(e)
        if old:
            self.update_lib_row(old)
        self.lib_select(e)
        if self.p:
            self.pv["time-pos"] = None
            self.pv["duration"] = None
            self.pv["eof-reached"] = False
            self.speed.set("1×")
            self.pset("speed", 1.0)
            self.pset("pause", False)
            self.pcmd("loadfile", e["video"], "replace")
            self.apply_volume()
        self.text.focus_set() if not ro else self.tree.focus_set()
        self.tree.focus_set()

    def fit_lib_columns(self, ev=None):
        try:
            W = self.lib.winfo_width() - 4
            if W < 200:
                return
            dur = 58
            date = 80
            folder = max(80, min(150, int(W * 0.15)))
            status = max(150, min(220, int(W * 0.24)))
            show_date = W >= 760
            avail = W - dur - folder - status - (date if show_date else 0)
            if avail < 200 and show_date:
                show_date = False
                avail = W - dur - folder - status
            name = max(160, avail)
            cols = ("name", "folder", "dur", "status", "date") if show_date else ("name", "folder", "dur", "status")
            if tuple(self.lib.cget("displaycolumns")) not in (cols, ("#all",)) or not show_date:
                self.lib.configure(displaycolumns=cols)
            if show_date and tuple(self.lib.cget("displaycolumns")) != cols:
                self.lib.configure(displaycolumns=cols)
            for c, w in (("name", name), ("folder", folder), ("dur", dur), ("status", status), ("date", date)):
                self.lib.column(c, width=w, stretch=False)
        except Exception:
            pass

    def on_lib_select(self, ev=None):
        sel = self.lib.selection()
        if sel and sel[0].isdigit() and int(sel[0]) < len(self.view):
            e = self.view[int(sel[0])]
            self.flash(e["video"])

    def on_lib_motion(self, ev):
        iid = self.lib.identify_row(ev.y)
        if not iid or not iid.isdigit() or int(iid) >= len(self.view):
            self.hide_tip()
            return
        if iid == self._tip_iid and self._tip:
            return
        self.hide_tip()
        e = self.view[int(iid)]
        txt = e["name"] + "\n" + os.path.dirname(e["video"])
        t = tk.Toplevel(self.root)
        t.wm_overrideredirect(True)
        t.attributes("-topmost", True)
        tk.Label(t, text=txt, bg="#FFFFFF", fg="#1C1C1E", justify="left", font=("Segoe UI", 10),
                 highlightthickness=1, highlightbackground="#D1D1D6", padx=8, pady=4).pack()
        t.wm_geometry(f"+{ev.x_root + 16}+{ev.y_root + 18}")
        self._tip, self._tip_iid = t, iid

    def hide_tip(self):
        if self._tip is not None:
            try:
                self._tip.destroy()
            except Exception:
                pass
        self._tip, self._tip_iid = None, None

    def lib_select(self, e):
        iid = e.get("_iid")
        if iid is not None and self.lib.exists(iid):
            self.lib.selection_set(iid)
            self.lib.see(iid)

    def save(self):
        """True — сохранено (или сохранять нечего)."""
        if not self.cur:
            return False
        if self.readonly:
            messagebox.showinfo(APP_TITLE, "Файл открыт только для просмотра — сохранять нельзя.")
            return False
        if self.text.winfo_exists():
            self.on_text_edit()
        issues = core.validate(self.cues, self.limit)
        errs = [x for x in issues if x[0] == "err"]
        if errs:
            lst = "\n".join(x[2] for x in errs[:8]) + (f"\n… и ещё {len(errs) - 8}" if len(errs) > 8 else "")
            a = messagebox.askyesnocancel(APP_TITLE, "В титрах есть ошибки в таймингах:\n\n" + lst +
                                          "\n\nДа — исправить автоматически (подрезать конец) и сохранить\nНет — сохранить как есть\nОтмена — вернуться к правке",
                                          icon="warning")
            if a is None:
                return False
            if a:
                self.push_undo("autofix", self.sel)
                core.autofix_overlaps(self.cues)
                self.fill_cues()
                if self.sel >= 0:
                    self.select_cue(self.sel)
        data = core.srt_bytes(self.cues)
        try:
            cur_m = os.stat(core.lp(self.cur["sub"])).st_mtime
        except OSError:
            cur_m = None
        if cur_m is not None and abs(cur_m - self.open_mtime) > 1:
            if not messagebox.askyesno(APP_TITLE, "Файл титров изменили на диске после того, как вы его открыли (другой человек или программа).\nПерезаписать вашей версией?", icon="warning"):
                return False
        if data == self.orig_raw and not self.dirty:
            self.flash("Изменений нет — сохранять нечего.")
            return True
        try:
            core.ensure_central()
            bk = core.backup_original(self.cur["sub"])
            core.atomic_write(self.cur["sub"], data)
            self.open_mtime = os.stat(core.lp(self.cur["sub"])).st_mtime
            core.write_status(self.cur["base"], self.cur["video"], self.cur["sub"], "edited", self.user)
            core.journal(self.user, "save", self.cur["sub"], f"cues={len(self.cues)}")
        except Exception as ex:
            log_error("save: " + traceback.format_exc())
            messagebox.showerror(APP_TITLE, f"Не удалось сохранить:\n{ex}\n\nПравки остаются в программе и в локальном черновике.")
            self.save_draft()
            return False
        self.orig_raw = data
        self.dirty = False
        self.drop_draft(self.cur)
        self.update_title()
        k = self.cur["key"]
        self.stat[k] = core._read_json(G.status_path(self.cur["base"])) or self.stat.get(k)
        self.cur["_s"] = self.entry_status(self.cur)
        self.update_lib_row(self.cur)
        warns = [x for x in core.validate(self.cues, self.limit) if x[0] == "warn"]
        self.flash(f"Сохранено {time.strftime('%H:%M:%S')}." + (f" Предупреждений: {len(warns)} (длинные/пустые титры)." if warns else ""))
        return True

    def mark_reviewed(self):
        if not self.cur:
            return
        if self.readonly:
            messagebox.showinfo(APP_TITLE, "Файл открыт только для просмотра — отметить нельзя.")
            return
        warns = [x for x in core.validate(self.cues, self.limit) if x[0] == "warn"]
        if warns:
            lst = "\n".join(x[2] for x in warns[:6]) + (f"\n… и ещё {len(warns) - 6}" if len(warns) > 6 else "")
            if not messagebox.askyesno(APP_TITLE, "Остались замечания:\n\n" + lst + "\n\nВсё равно отметить «отсмотрено»?", icon="warning"):
                return
        if not self.save():
            return
        e = self.cur
        try:
            core.write_status(e["base"], e["video"], e["sub"], "reviewed", self.user)
            core.journal(self.user, "reviewed", e["sub"])
        except Exception as ex:
            messagebox.showerror(APP_TITLE, f"Не удалось записать отметку:\n{ex}")
            return
        k = e["key"]
        self.stat[k] = core._read_json(G.status_path(e["base"]))
        core.release_lock(e["base"], self.user)
        self.lockd.pop(k, None)
        e["_s"] = self.entry_status(e)
        self.update_lib_row(e)
        self.flash(f"Отсмотрено: {e['name']}")
        # к следующему
        self.cur = None
        self.dirty = False
        nxt_view = self.view
        start = nxt_view.index(e) + 1 if e in nxt_view else 0
        found = None
        for k2 in range(len(nxt_view)):
            c = nxt_view[(start + k2) % len(nxt_view)]
            if c is not e and c.get("_s", ("", "none"))[1] in ("none", "edited"):
                found = c
                break
        self.cur = e
        if found:
            self.open_entry(found)
            self.apply_filter()
            self.lib_select(found)
        else:
            self.close_current()
            self.pcmd("stop")
            self.cues = []
            self.sel = -1
            self.fill_cues()
            self.load_editor()
            self.update_title()
            self.apply_filter()
            messagebox.showinfo(APP_TITLE, "Готово. Неотсмотренных файлов в текущем списке больше нет.")

    def unmark_reviewed(self):
        sel = self.lib.selection()
        e = self.view[int(sel[0])] if sel else self.cur
        if not e:
            return
        if (e.get("_s") or ("", ""))[1] != "reviewed":
            messagebox.showinfo(APP_TITLE, "У этого файла нет отметки «отсмотрено».")
            return
        if not messagebox.askyesno(APP_TITLE, f"Снять отметку «отсмотрено» с файла\n{e['name']}?\n\nЕсли в титры вносили правки, защита от перезаписи конвейером сохранится."):
            return
        core.clear_reviewed(e["base"], self.user)
        core.journal(self.user, "unreviewed", e["sub"])
        self.stat[e["key"]] = core._read_json(G.status_path(e["base"]))
        e["_s"] = self.entry_status(e)
        self.update_lib_row(e)

    # ───────────────────────── диалоги ─────────────────────────
    def show_about(self):
        messagebox.showinfo("О программе", f"Отсмотр титров МЭТР\nВерсия {VERSION}\nГАУК «МЭТР»\n\nАвтор: Михаил Пирогов, PirogovLab\n© 2026 Михаил Пирогов\n\nЖурнал ошибок: {LOGF}")

    def show_help(self):
        w = tk.Toplevel(self.root)
        w.title("Горячие клавиши")
        w.geometry("720x640")
        t = tk.Text(w, wrap="word", font=("Consolas", 10), padx=10, pady=8)
        t.insert("1.0", HELP)
        t.config(state="disabled")
        t.pack(fill="both", expand=True)

    def add_folder(self):
        d = filedialog.askdirectory(parent=self.root, title="Папка с видео и титрами (.metrsrt или .srt рядом с видео)", mustexist=True)
        if not d:
            return
        d = os.path.normpath(d)
        if any(os.path.normcase(os.path.normpath(x)) == os.path.normcase(d) for x in self.roots):
            messagebox.showinfo(APP_TITLE, "Эта папка уже есть в списке.")
            return
        self.roots.append(d)
        self.settings.set("roots", self.roots)
        self.settings.save()
        self.rootflt.set("Все папки")
        self.rescan()
        self.flash("Папка добавлена: " + d)

    def remove_folder(self):
        if not self.roots:
            return
        w = tk.Toplevel(self.root)
        w.title("Убрать папку из списка")
        w.transient(self.root)
        ttk.Label(w, text="Выберите папку, которую убрать из списка\n(сами файлы на диске не удаляются):").pack(anchor="w", padx=12, pady=(12, 4))
        lb = tk.Listbox(w, height=min(10, len(self.roots) + 1), width=80, exportselection=False)
        for r in self.roots:
            lb.insert("end", r)
        lb.pack(padx=12, pady=4)
        sel = self.rootflt.get()
        for i, r in enumerate(self.roots):
            if (os.path.basename(r.rstrip("\\")) or r) == sel:
                lb.selection_set(i)

        def do():
            idx = list(lb.curselection())
            if not idx:
                return
            gone = [self.roots[i] for i in idx]
            self.roots = [r for i, r in enumerate(self.roots) if i not in idx]
            if not self.roots:
                self.roots = list(core.DEFAULT_ROOTS)
            self.settings.set("roots", self.roots)
            self.settings.save()
            self.rootflt.set("Все папки")
            w.destroy()
            self.rescan()
            self.flash("Убрано из списка: " + "; ".join(gone))

        bf = ttk.Frame(w)
        bf.pack(pady=8)
        RButton(bf, text="Убрать", command=do).pack(side="left", padx=4)
        RButton(bf, text="Отмена", command=w.destroy).pack(side="left", padx=4)

    def settings_dialog(self):
        w = tk.Toplevel(self.root)
        w.title("Настройки")
        w.transient(self.root)
        w.grab_set()
        ttk.Label(w, text="Ваше имя в отметках (по умолчанию — имя пользователя Windows):").pack(anchor="w", padx=10, pady=(10, 2))
        nv = tk.StringVar(value=self.user)
        ttk.Entry(w, textvariable=nv, width=40).pack(anchor="w", padx=10)
        ttk.Label(w, text="Папки со списком видео:").pack(anchor="w", padx=10, pady=(10, 2))
        lb = tk.Listbox(w, height=6, width=70)
        for r in self.roots:
            lb.insert("end", r)
        lb.pack(padx=10)
        bf = ttk.Frame(w)
        bf.pack(anchor="w", padx=10, pady=4)

        def add():
            d = filedialog.askdirectory(parent=w, title="Папка с видео и титрами")
            if d:
                lb.insert("end", os.path.normpath(d))

        RButton(bf, text="Добавить папку…", command=add).pack(side="left")
        RButton(bf, text="Убрать выбранную", command=lambda: [lb.delete(i) for i in reversed(lb.curselection())]).pack(side="left", padx=6)
        RButton(bf, text="По умолчанию", command=lambda: (lb.delete(0, "end"), [lb.insert("end", r) for r in core.DEFAULT_ROOTS])).pack(side="left")
        ttk.Label(w, text=f"Лимит символов в титре: {self.limit} (берётся из settings.ini конвейера)").pack(anchor="w", padx=10, pady=4)

        def ok():
            name = nv.get().strip() or core.default_user()
            roots = list(lb.get(0, "end"))
            changed = roots != self.roots
            if name != self.user and self.cur and not self.readonly:
                messagebox.showinfo(APP_TITLE, "Имя изменится со следующего файла.", parent=w)
            self.settings.set("user", name)
            self.settings.set("roots", roots)
            self.settings.save()
            self.user = name
            self.roots = roots
            w.destroy()
            if changed:
                self.rescan()

        RButton(w, text="OK", command=ok).pack(pady=8)

    def find_dialog(self):
        if not self.cur:
            return
        if self.find_win and self.find_win.winfo_exists():
            self.find_win.lift()
            return
        w = tk.Toplevel(self.root)
        self.find_win = w
        w.title("Найти и заменить")
        w.transient(self.root)
        fv, rv, cv = tk.StringVar(), tk.StringVar(), tk.BooleanVar(value=False)
        g = ttk.Frame(w, padding=10)
        g.pack()
        ttk.Label(g, text="Найти:").grid(row=0, column=0, sticky="w")
        fe = ttk.Entry(g, textvariable=fv, width=40)
        fe.grid(row=0, column=1, columnspan=3, pady=2)
        ttk.Label(g, text="Заменить на:").grid(row=1, column=0, sticky="w")
        ttk.Entry(g, textvariable=rv, width=40).grid(row=1, column=1, columnspan=3, pady=2)
        ttk.Checkbutton(g, text="Учитывать регистр", variable=cv).grid(row=2, column=1, sticky="w")
        res = tk.StringVar()
        ttk.Label(g, textvariable=res).grid(row=4, column=0, columnspan=4, sticky="w", pady=4)

        def norm(s):
            return s if cv.get() else s.lower()

        def find_next(start_from=None):
            f = fv.get()
            if not f:
                return None
            i0 = self.sel if start_from is None else start_from
            cur_tx = self.text.get("1.0", "end-1c")
            p = norm(cur_tx).find(norm(f), self._find_pos if getattr(self, "_find_cue", -1) == self.sel else 0) if start_from is None else -1
            if p >= 0:
                self.mark_find(self.sel, p, len(f))
                return True
            for k in range(1, len(self.cues) + 1):
                j = (i0 + k) % len(self.cues) if start_from is None else k - 1
                p = norm(self.cues[j].text).find(norm(f))
                if p >= 0:
                    self.select_cue(j, seek=True)
                    self.mark_find(j, p, len(f))
                    return True
            res.set("Не найдено")
            return False

        def replace_one():
            if not self.guard_edit():
                return
            f = fv.get()
            if not f or not (0 <= self.sel < len(self.cues)):
                return
            c = self.cues[self.sel]
            p = norm(c.text).find(norm(f), self._find_pos if getattr(self, "_find_cue", -1) == self.sel else 0)
            if p < 0:
                find_next()
                return
            self.push_undo("replace", self.sel)
            c.text = c.text[:p] + rv.get() + c.text[p + len(f):]
            self._find_cue, self._find_pos = self.sel, p + len(rv.get())
            self.mark_dirty()
            self.refresh_row(self.sel)
            self.load_editor()
            self._ov_key = None
            find_next()

        def replace_all():
            if not self.guard_edit():
                return
            f = fv.get()
            if not f:
                return
            import re as _re
            pat = _re.compile(_re.escape(f), 0 if cv.get() else _re.I)
            n = sum(len(pat.findall(c.text)) for c in self.cues)
            if not n:
                res.set("Не найдено")
                return
            if not messagebox.askyesno(APP_TITLE, f"Заменить все вхождения ({n}) на «{rv.get()}»?", parent=w):
                return
            self.push_undo("replace_all", self.sel)
            for c in self.cues:
                c.text = pat.sub(lambda m: rv.get(), c.text)
            self.mark_dirty()
            self.fill_cues()
            if self.sel >= 0:
                self.select_cue(self.sel)
            self._ov_key = None
            res.set(f"Заменено: {n}")

        RButton(g, text="Найти далее", command=find_next).grid(row=3, column=1, pady=6)
        RButton(g, text="Заменить", command=replace_one).grid(row=3, column=2)
        RButton(g, text="Заменить все", command=replace_all).grid(row=3, column=3)
        fe.bind("<Return>", lambda e: find_next())
        fe.focus_set()
        sel = ""
        try:
            sel = self.text.get("sel.first", "sel.last")
        except tk.TclError:
            pass
        if sel:
            fv.set(sel)

    def mark_find(self, i, p, n):
        self._find_cue, self._find_pos = i, p + n
        self.text.tag_remove("find", "1.0", "end")
        self.text.tag_add("find", f"1.0+{p}c", f"1.0+{p + n}c")

    def add_to_glossary(self):
        word = ""
        try:
            word = self.text.get("sel.first", "sel.last")
        except tk.TclError:
            try:
                word = self.text.get("insert wordstart", "insert wordend")
            except tk.TclError:
                pass
        word = word.strip(" \t\n.,;:!?«»\"'()—–")
        if not core.GLOSSARY:
            messagebox.showinfo(APP_TITLE, "Словарь не задан.\nУкажите путь к словарю переменной METR_GLOSSARY\nили в config.ini конвейера ([папки] на_титр или [словарь] общий_словарь).")
            return
        w = simpledialog.askstring("Добавить в словарь", "Слово или имя для словаря автотитров\n(" + core.GLOSSARY + "):", initialvalue=word, parent=self.root)
        if not w or not w.strip():
            return
        try:
            added = core.glossary_add(w)
            core.journal(self.user, "glossary", core.GLOSSARY, w)
        except Exception as ex:
            messagebox.showerror(APP_TITLE, f"Не удалось дописать в словарь:\n{ex}")
            return
        messagebox.showinfo(APP_TITLE, "Добавлено в словарь." if added else "Такое слово уже есть в словаре.")

    # ───────────────────────── выход ─────────────────────────
    def on_close(self):
        if not self.confirm_leave():
            return
        if not os.environ.get("METR_TEST_SCRIPT"):
            self.settings.set("volume", float(self.vol.get()))
        self.settings.save()
        self.stop_ev.set()
        self.close_current()
        try:
            self.root.destroy()
        except Exception:
            pass
        os._exit(0)

    def run(self):
        self.root.mainloop()


def main():
    if os.environ.get("METR_TEST_SCRIPT"):
        import faulthandler
        _ff = open(os.path.join(core.LOCAL, "fault.log"), "w")
        faulthandler.enable(file=_ff, all_threads=True)
        faulthandler.dump_traceback_later(25, repeat=False, file=_ff)
    try:
        App().run()
    except Exception:
        log_error("fatal: " + traceback.format_exc())
        try:
            messagebox.showerror(APP_TITLE, "Ошибка запуска:\n" + traceback.format_exc()[-1500:])
        except Exception:
            pass


if __name__ == "__main__":
    main()
