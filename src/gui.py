"""Tkinter GUI modern untuk Nitgen Service Gateway."""

from __future__ import annotations

import datetime as _dt
import logging
import os
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk
import winreg

from src.config import DATABASE_SQLITE, HEALTH_PORT, WEBHOOK_MODE, WEBHOOK_URLS
from src.health import HealthMonitor
from src.paths import APP_NAME, app_data_dir, resource_path
from src.settings import ENV_FIELDS, export_env, import_env, read_env, write_env
from src.timestamp import TimestampManager
from src.webhook import WebhookSender, run_self_test
from src.finger_db import FingerDB, describe_authtype
from src.finger_log import LogDB, PAGE_SIZE
from src.gui_finger import FingerTabMixin

try:
    from tkcalendar import DateEntry
except Exception:  # pragma: no cover
    DateEntry = None

logger = logging.getLogger(__name__)

PATH_KEYS = {"MDB_PATH"}


def _hex_to_rgb(h: str):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _rgb_to_hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(int(max(0, min(255, v))) for v in rgb)


def _blend(c1: str, c2: str, t: float) -> str:
    a = _hex_to_rgb(c1)
    b = _hex_to_rgb(c2)
    t = max(0.0, min(1.0, t))
    return _rgb_to_hex(tuple(a[i] + (b[i] - a[i]) * t for i in range(3)))


_DT_INPUT_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y/%m/%d",
    "%d-%m-%Y %H:%M:%S",
    "%d-%m-%Y %H:%M",
    "%d-%m-%Y",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y",
    "%m/%d/%Y %H:%M:%S",
    "%m/%d/%Y %H:%M",
    "%m/%d/%Y",
)


def _parse_dt(value: str):
    """Parse string tanggal dengan banyak format. Return datetime|None."""
    v = (value or "").strip()
    if not v:
        return None
    v = v.replace("T", " ")
    for fmt in _DT_INPUT_FORMATS:
        try:
            return _dt.datetime.strptime(v, fmt)
        except ValueError:
            continue
    return None


def _norm_dt(value: str, is_start: bool) -> str:
    """Normalisasi input tanggal menjadi format ISO MySQL (YYYY-MM-DD HH:MM:SS).

    Mengembalikan "" jika input kosong atau tidak bisa diparse (agar query
    tidak memfilter dengan string yang salah).
    """
    v = (value or "").strip()
    if not v:
        return ""
    dt = _parse_dt(v)
    if dt is None:
        return ""
    # jika user hanya isi tanggal (tanpa jam), beri jam batas
    has_time = any(c in v for c in (":",)) or " " in v or "T" in v
    if not has_time:
        dt = dt.replace(hour=0 if is_start else 23,
                        minute=0 if is_start else 59,
                        second=0 if is_start else 59)
    return dt.strftime("%Y-%m-%d %H:%M:%S")

from src import theme

_palette = theme.DARK_PALETTE
BG = _palette["bg"]
CARD = _palette["card"]
CARD2 = _palette["card2"]
BORDER = _palette["border"]
FG = _palette["fg"]
DIM = _palette["dim"]
ACCENT = _palette["accent"]
ACCENT_HOVER = _palette["accent_hover"]
OK = _palette["ok"]
WARN = _palette["warn"]
ERR = _palette["err"]
INFO = _palette["info"]


def _apply_palette(palette):
    global _palette, BG, CARD, CARD2, BORDER, FG, DIM, ACCENT, ACCENT_HOVER
    global OK, WARN, ERR, INFO
    _palette = palette
    theme.set_palette(palette)
    BG = palette["bg"]
    CARD = palette["card"]
    CARD2 = palette["card2"]
    BORDER = palette["border"]
    FG = palette["fg"]
    DIM = palette["dim"]
    ACCENT = palette["accent"]
    ACCENT_HOVER = palette["accent_hover"]
    OK = palette["ok"]
    WARN = palette["warn"]
    ERR = palette["err"]
    INFO = palette["info"]


STATE_MAP = {
    "ok": (OK, "SEHAT"),
    "idle": (OK, "IDLE - tidak ada data baru"),
    "running": (INFO, "POLL BERJALAN"),
    "starting": (WARN, "STARTING"),
    "stuck": (ERR, "MACET - butuh perhatian"),
    "stopping": (DIM, "SHUTDOWN"),
}


def is_autostart_enabled() -> bool:
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_READ)
        try:
            winreg.QueryValueEx(key, APP_NAME)
            winreg.CloseKey(key)
            return True
        except FileNotFoundError:
            winreg.CloseKey(key)
            return False
    except Exception:
        return False


def set_autostart(enable: bool) -> bool:
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE)
        if enable:
            if getattr(sys, "frozen", False):
                cmd = f'"{sys.executable}" --hidden'
            else:
                base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                script = os.path.join(base, "main.py")
                cmd = f'"{sys.executable}" "{script}" --hidden'
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(key, APP_NAME)
            except FileNotFoundError:
                pass
        winreg.CloseKey(key)
        return True
    except Exception:
        logger.exception("Gagal mengubah pengaturan autostart")
        return False


def _fmt_age(seconds) -> str:
    if seconds is None:
        return "-"
    s = int(seconds)
    if s < 60:
        return str(s) + " detik"
    if s < 3600:
        return str(s // 60) + "m " + str(s % 60) + "s"
    return str(s // 3600) + "j " + str((s % 3600) // 60) + "m"


class _ModernCheck(tk.Canvas):
    def __init__(self, parent, variable, text="", command=None, bg_color=None, **kw):
        bg0 = bg_color if bg_color is not None else BG
        pad_x = 6
        box = 18
        gap = 8
        text_w = (len(text) * 8 + 10) if text else 0
        w = pad_x + box + gap + text_w + pad_x
        h = 26
        super().__init__(parent, width=w, height=h, bg=bg0, highlightthickness=0, bd=0, cursor="hand2", **kw)
        self._var = variable
        self._text = text
        self._cmd = command
        self._bg0 = bg0
        self._hover = False
        self._box = box
        self._gap = gap
        self._pad_x = pad_x
        self.bind("<Button-1>", self._on_click)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        try:
            self._trace_id = self._var.trace_add("write", lambda *_: self.redraw())
        except Exception:
            self._trace_id = None
        self.redraw()

    def set_bg(self, bg_color):
        self._bg0 = bg_color
        self.configure(bg=bg_color)
        self.redraw()

    def _on_enter(self, _e):
        self._hover = True
        self.redraw()

    def _on_leave(self, _e):
        self._hover = False
        self.redraw()

    def _on_click(self, _e):
        try:
            self._var.set(not bool(self._var.get()))
        except Exception:
            pass
        if callable(self._cmd):
            self._cmd()

    def redraw(self):
        self.delete("all")
        try:
            checked = bool(self._var.get())
        except Exception:
            checked = False
        x0 = self._pad_x
        y0 = (int(self.cget("height")) - self._box) // 2
        x1 = x0 + self._box
        y1 = y0 + self._box
        fill_col = ACCENT if checked else (CARD2 if not self._hover else BORDER)
        outline_col = ACCENT if checked else (ACCENT if self._hover else BORDER)
        self.create_rectangle(x0, y0, x1, y1, fill=fill_col, outline=outline_col, width=1.5)
        if checked:
            self.create_line(
                x0 + 4, y0 + 9, x0 + 8, y0 + 13, x0 + 14, y0 + 5,
                fill="#ffffff", width=2, capstyle="round", joinstyle="round"
            )
        if self._text:
            fg_col = FG if (checked or self._hover) else DIM
            self.create_text(
                x1 + self._gap, (int(self.cget("height")) // 2),
                text=self._text, anchor="w", fill=fg_col, font=("Segoe UI", 9)
            )


def _bind_mousewheel(canvas, root):
    def _on_wheel(event):
        if not canvas.winfo_exists():
            return
        try:
            if str(canvas.cget("state")) == "disabled":
                return
        except Exception:
            pass
        # Hanya scroll jika pointer berada di dalam canvas atau keturunannya
        px, py = root.winfo_pointerxy()
        w = root.winfo_containing(px, py)
        inside = False
        while w is not None:
            if w == canvas:
                inside = True
                break
            w = getattr(w, "master", None)
        if not inside:
            return
        if getattr(event, "num", None) == 4:
            canvas.yview_scroll(-3, "units")
            return "break"
        if getattr(event, "num", None) == 5:
            canvas.yview_scroll(3, "units")
            return "break"
        delta = getattr(event, "delta", 0)
        if delta:
            steps = int(-delta / 120) if abs(delta) >= 120 else (-1 if delta > 0 else 1)
            canvas.yview_scroll(steps * 3, "units")
            return "break"

    root.bind_all("<MouseWheel>", _on_wheel, add="+")
    root.bind_all("<Button-4>", _on_wheel, add="+")
    root.bind_all("<Button-5>", _on_wheel, add="+")

def _apply_date_entry_theme(dp):
    if dp is None:
        return
    try:
        st = ttk.Style()
        for style_name in ("TCombobox", dp.cget("style")):
            if not style_name:
                continue
            try:
                st.configure(
                    style_name,
                    fieldbackground=CARD2,
                    background=CARD2,
                    foreground=FG,
                    arrowcolor=FG,
                    bordercolor=BORDER,
                    lightcolor=BORDER,
                    darkcolor=BORDER,
                    insertcolor=FG,
                    padding=(8, 6),
                )
                st.map(
                    style_name,
                    fieldbackground=[("readonly", CARD2), ("focus", CARD), ("!focus", CARD2)],
                    foreground=[("readonly", FG), ("!focus", FG)],
                    bordercolor=[("focus", ACCENT), ("!focus", BORDER)],
                )
            except Exception:
                pass
    except Exception:
        pass
    try:
        dp.configure(
            background=CARD2,
            foreground=FG,
            bordercolor=BORDER,
            headersbackground=CARD2,
            headersforeground=ACCENT,
            selectbackground=ACCENT,
            selectforeground="#ffffff",
            normalbackground=CARD,
            normalforeground=FG,
            weekendbackground=CARD2,
            weekendforeground=DIM,
            othermonthbackground=BG,
            othermonthforeground=DIM,
            othermonthwebackground=BG,
            othermonthweforeground=DIM,
            arrowcolor=FG,
        )
    except Exception:
        pass
    # Paksa warna entry internal DateEntry bila tersedia
    try:
        for child in dp.winfo_children():
            cls = child.winfo_class()
            if cls in ("Entry", "TEntry"):
                try:
                    child.configure(bg=CARD2, fg=FG, insertbackground=FG)
                except Exception:
                    pass
                try:
                    child.configure(fieldbackground=CARD2, foreground=FG, insertcolor=FG)
                except Exception:
                    pass
            elif cls in ("Button", "TButton", "Menubutton", "TMenubutton"):
                try:
                    child.configure(bg=CARD2, fg=FG, activebackground=BORDER, activeforeground=FG)
                except Exception:
                    pass
    except Exception:
        pass

class AppWindow(FingerTabMixin):
    def __init__(self, on_quit, start_hidden=False, on_clear_log=None, shutdown_flag_path=None):
        self._on_quit = on_quit
        self._on_clear_log = on_clear_log
        self._shutdown_flag_path = shutdown_flag_path
        self._theme_pref = theme.get_pref()
        _apply_palette(theme.resolve(self._theme_pref))
        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.root.geometry("1040x780")
        self.root.minsize(920, 660)
        self.root.configure(bg=BG)
        icon = resource_path("assets", "icon.ico")
        if os.path.exists(icon):
            try:
                self.root.iconbitmap(icon)
            except Exception:
                logger.debug("iconbitmap gagal", exc_info=True)
        self.root.protocol("WM_DELETE_WINDOW", self.hide)
        # port yang sedang benar-benar dipakai proses ini (untuk restart)
        self._running_port = HEALTH_PORT
        self._vars: dict[str, tk.StringVar] = {}
        self._env_vars = {}
        self._last_state = None
        self._header = None
        self._body = None
        self._style()
        self._build()
        self._tick()
        if start_hidden:
            self.hide()

    def _style(self):
        s = ttk.Style()
        try:
            s.theme_use("clam")
        except Exception:
            pass
        s.configure("Bg.TFrame", background=BG)
        s.configure("Card.TFrame", background=CARD)
        s.configure("Card2.TFrame", background=CARD2)
        s.configure("H1.TLabel", background=BG, foreground=FG, font=("Segoe UI", 20, "bold"))
        s.configure("Sub.TLabel", background=BG, foreground=DIM, font=("Segoe UI", 9))
        s.configure("CardLabel.TLabel", background=CARD, foreground=DIM, font=("Segoe UI Semibold", 9))
        s.configure("CardValue.TLabel", background=CARD, foreground=FG, font=("Segoe UI", 13, "bold"))
        s.configure("StateTitle.TLabel", background=CARD, foreground=FG, font=("Segoe UI", 16, "bold"))
        s.configure("StateSub.TLabel", background=CARD, foreground=DIM, font=("Segoe UI", 9))
        s.configure("Action.TButton", background=CARD2, foreground=FG, borderwidth=0, focusthickness=0, font=("Segoe UI", 10), padding=(14, 8))
        s.map("Action.TButton", background=[("active", BORDER)], foreground=[("active", FG)])
        s.configure("Primary.TButton", background=ACCENT, foreground="#ffffff", borderwidth=0, font=("Segoe UI Semibold", 10), padding=(16, 9))
        s.map("Primary.TButton", background=[("active", ACCENT_HOVER)])
        s.configure("Danger.TButton", background=CARD2, foreground="#fca5a5", borderwidth=0, font=("Segoe UI", 10), padding=(14, 8))
        s.map("Danger.TButton", background=[("active", "#7f1d1d")], foreground=[("active", "#ffffff")])
        # Labels untuk tab Settings
        s.configure("Group.TLabel", background=BG, foreground=ACCENT, font=("Segoe UI Semibold", 10))
        s.configure("FieldLabel.TLabel", background=BG, foreground=DIM, font=("Segoe UI", 9))
        # Entry
        s.configure("TEntry", fieldbackground=CARD2, foreground=FG, background=CARD2,
                    bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER,
                    insertcolor=FG, borderwidth=1, padding=(8, 6))
        s.map("TEntry",
              fieldbackground=[("focus", CARD), ("!focus", CARD2)],
              bordercolor=[("focus", ACCENT), ("!focus", BORDER)])
        # Notebook
        s.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(0, 4, 0, 0))
        s.configure("TNotebook.Tab", background=CARD2, foreground=DIM,
                    padding=(20, 10), borderwidth=0, font=("Segoe UI Semibold", 10))
        s.map("TNotebook.Tab",
              background=[("selected", CARD), ("active", BORDER)],
              foreground=[("selected", ACCENT), ("active", FG)])
        # Treeview (tab Database)
        s.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=FG,
                    borderwidth=0, rowheight=26, font=("Segoe UI", 9))
        s.configure("Treeview.Heading", background=CARD2, foreground=FG, borderwidth=0,
                    font=("Segoe UI Semibold", 9), padding=(6, 6))
        s.map("Treeview.Heading", background=[("active", BORDER)])
        s.map("Treeview",
              background=[("selected", ACCENT)],
              foreground=[("selected", "#ffffff")])
        # Scrollbar
        s.configure("Vertical.TScrollbar", background=CARD2, troughcolor=BG,
                    bordercolor=BG, arrowcolor=DIM, borderwidth=0)
        s.map("Vertical.TScrollbar", background=[("active", BORDER)])

    CARD_W = 260
    CARD_H = 96

    def _card(self, parent, title, key, r, c):
        f = ttk.Frame(parent, style="Card.TFrame", padding=(16, 12),
                      width=self.CARD_W, height=self.CARD_H)
        f.grid(row=r, column=c, sticky="nsew", padx=6, pady=6)
        f.grid_propagate(False)
        f.pack_propagate(False)
        ttk.Label(f, text=title, style="CardLabel.TLabel").pack(anchor="w", fill="x")
        v = tk.StringVar(value="-")
        self._vars[key] = v
        ttk.Label(f, textvariable=v, style="CardValue.TLabel",
                  anchor="w", wraplength=self.CARD_W - 40).pack(
            anchor="w", fill="x", pady=(6, 0))

    def _build(self):
        self._header = ttk.Frame(self.root, style="Bg.TFrame", padding=(24, 20, 24, 8))
        self._header.pack(fill="x")
        ttk.Label(self._header, text=APP_NAME, style="H1.TLabel").pack(anchor="w")
        self._sub_head = tk.Label(
            self._header,
            text=self._subtitle_text(),
            bg=BG, fg=DIM, font=("Segoe UI", 9), anchor="w",
        )
        self._sub_head.pack(anchor="w", pady=(4, 0))
        self._theme_seg = tk.Frame(self._header, bg=CARD2, highlightthickness=1,
                                   highlightbackground=BORDER)
        self._theme_seg.place(relx=1.0, x=-4, rely=0.0, anchor="ne")
        self._theme_btns = {}
        for key, label in (("system", "System"), ("dark", "Dark"), ("light", "Light")):
            b = tk.Label(
                self._theme_seg, text=label, bg=CARD2, fg=DIM,
                font=("Segoe UI Semibold", 9), padx=12, pady=5, cursor="hand2",
            )
            b.pack(side="left")
            b.bind("<Button-1>", lambda e, k=key: self._set_theme(k))
            self._theme_btns[key] = b
        self._refresh_theme_buttons()
        self._body = tk.Frame(self.root, bg=BG)
        self._body.pack(fill="both", expand=True)
        self._build_body()

    def _build_body(self):
        nav = ttk.Frame(self._body, style="Bg.TFrame", padding=(16, 4, 16, 0))
        nav.pack(fill="x")
        self._nav_bar = tk.Frame(nav, bg=CARD2, bd=0, highlightthickness=1,
                                 highlightbackground=BORDER)
        self._nav_bar.pack(fill="x")
        self._nav_btns = {}
        self._nav_underline = tk.Frame(self._nav_bar, bg=ACCENT, height=3)
        self._content = ttk.Frame(self._body, style="Bg.TFrame")
        self._content.pack(fill="both", expand=True, padx=16, pady=(0, 0))
        self._tab_dash = ttk.Frame(self._content, style="Bg.TFrame")
        self._tab_set = ttk.Frame(self._content, style="Bg.TFrame")
        self._tab_db = ttk.Frame(self._content, style="Bg.TFrame")
        self._tab_query = ttk.Frame(self._content, style="Bg.TFrame")
        self._tab_finger = ttk.Frame(self._content, style="Bg.TFrame")
        tabs = [
            ("dash", "Dashboard", self._tab_dash),
            ("set", "Settings", self._tab_set),
            ("db", "Database", self._tab_db),
            ("query", "Query", self._tab_query),
            ("finger", "Finger", self._tab_finger),
        ]
        for key, label, frame in tabs:
            btn = tk.Label(
                self._nav_bar, text=label, bg=CARD2, fg=DIM,
                font=("Segoe UI Semibold", 10), padx=20, pady=12, cursor="hand2",
            )
            btn.pack(side="left")
            btn.bind("<Button-1>", lambda e, k=key: self._show_tab(k))
            btn.bind("<Enter>", lambda e, b=btn: self._nav_hover(b, True))
            btn.bind("<Leave>", lambda e, b=btn: self._nav_hover(b, False))
            self._nav_btns[key] = (btn, frame)
        self._build_dashboard(self._tab_dash)
        self._build_settings(self._tab_set)
        self._build_database(self._tab_db)
        self._build_query(self._tab_query)
        self._build_finger(self._tab_finger)
        self._active_tab = None
        self._show_tab("dash")

    def _subtitle_text(self) -> str:
        """Teks subjudul: port aktif & port target (bila berbeda)."""
        running = self._running_port
        try:
            target = int(read_env().get("HEALTH_PORT") or running)
        except (TypeError, ValueError):
            target = running
        base = "localhost:" + str(running)
        if target != running:
            base += "  (tersimpan: " + str(target) + " - restart untuk menerapkan)"
        return base + "   .   Data: " + app_data_dir()

    def _refresh_theme_buttons(self):
        pref = self._theme_pref
        for k, b in getattr(self, "_theme_btns", {}).items():
            if k == pref:
                b.configure(bg=ACCENT, fg="#ffffff")
            else:
                b.configure(bg=CARD2, fg=DIM)

    def _set_theme(self, pref):
        if pref not in ("system", "dark", "light"):
            return
        self._theme_pref = pref
        _apply_palette(theme.resolve(pref))
        self.root.configure(bg=BG)
        self._style()
        # header refresh
        try:
            self._header.configure(style="Bg.TFrame")
            self._sub_head.configure(bg=BG, fg=DIM)
            self._theme_seg.configure(bg=CARD2, highlightbackground=BORDER)
        except Exception:
            pass
        self._refresh_theme_buttons()
        # rebuild body
        active = self._active_tab or "dash"
        try:
            self._body.destroy()
        except Exception:
            pass
        self._body = tk.Frame(self.root, bg=BG)
        self._body.pack(fill="both", expand=True)
        self._build_body()
        self._show_tab(active)
        # simpan preferensi ke .env
        try:
            cur = read_env()
            cur["UI_THEME"] = pref
            write_env(cur)
        except Exception:
            logger.debug("gagal simpan UI_THEME", exc_info=True)

    def _build_dashboard(self, parent):
        # Konten dibungkus Canvas + scrollbar agar tetap bisa digulir saat
        # window pendek (panel watermark per-URL bisa terpotong).
        outer_parent = parent
        outer = ttk.Frame(parent, style="Bg.TFrame")
        outer.pack(fill="both", expand=True)
        canvas = tk.Canvas(outer, bg=BG, highlightthickness=0)
        vscroll = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vscroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        vscroll.pack(side="right", fill="y")
        inner = ttk.Frame(canvas, style="Bg.TFrame")
        canvas.create_window((0, 0), window=inner, anchor="nw", tags="dashinner")
        canvas.bind("<Configure>", lambda e: canvas.itemconfig("dashinner", width=e.width))
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        _bind_mousewheel(canvas, self.root)
        parent = inner
        sw = ttk.Frame(parent, style="Bg.TFrame", padding=(4, 10))
        sw.pack(fill="x")
        status = ttk.Frame(sw, style="Card.TFrame", padding=(20, 16))
        status.pack(fill="x")
        self._dot = tk.Label(
            status, text="\u25cf", bg=CARD, fg=DIM, font=("Segoe UI", 30)
        )
        self._dot.pack(side="left", padx=(0, 16))
        box = ttk.Frame(status, style="Card.TFrame")
        box.pack(side="left", fill="x", expand=True)
        self._state = tk.Label(
            box, text="memuat...", bg=CARD, fg=FG,
            font=("Segoe UI", 16, "bold"), anchor="w",
        )
        self._state.pack(anchor="w", fill="x")
        self._sub = ttk.Label(box, text="-", style="StateSub.TLabel")
        self._sub.pack(anchor="w", pady=(4, 0))
        mid = ttk.Frame(parent, style="Bg.TFrame", padding=(4, 2))
        mid.pack(fill="both", expand=True)
        for i in range(3):
            mid.columnconfigure(i, weight=1, uniform="dash_col")
        for i in range(4):
            # weight=0: tinggi baris kartu dikunci ke CARD_H dan TIDAK ikut
            # membesar/mengecil saat ruang vertikal berubah (mis. banner error
            # muncul/hilang. uniform memastikan semua baris sama tinggi).
            mid.rowconfigure(i, weight=0, uniform="dash_row")
        self._card(mid, "UPTIME", "uptime", 0, 0)
        self._card(mid, "POLL TERAKHIR", "last_poll", 0, 1)
        self._card(mid, "DATA TERAKHIR", "last_row", 0, 2)
        self._card(mid, "TERAKHIR WAKTU DIPROSES", "last_processed", 1, 0)
        self._card(mid, "TOTAL POLL", "polls", 1, 1)
        self._card(mid, "TOTAL ROWS", "rows", 1, 2)
        self._card(mid, "DURASI POLL", "duration", 2, 0)
        self._card(mid, "KIRIM OK/GAGAL", "sent", 2, 1)
        self._card(mid, "RETRY OK/GAGAL", "retry", 2, 2)
        self._card(mid, "ANTREAN", "queue", 3, 0)
        self._card(mid, "DEAD-LETTER", "dead", 3, 1)
        self._card(mid, "MODE WEBHOOK", "wh_mode", 3, 2)

        # Panel watermark per URL webhook (dinamis mengikuti WEBHOOK_URLS).
        wm_card = ttk.Frame(parent, style="Card.TFrame", padding=(16, 10))
        wm_card.pack(fill="x", padx=4, pady=(6, 0))
        ttk.Label(
            wm_card, text="TERAKHIR WAKTU DIPROSES PER WEBHOOK URL",
            style="CardLabel.TLabel",
        ).pack(anchor="w")
        self._wm_box = ttk.Frame(wm_card, style="Card.TFrame")
        self._wm_box.pack(fill="x", pady=(6, 0))
        self._wm_vars: dict[str, tk.StringVar] = {}
        self._wm_build_urls = None
        self._rebuild_watermark_rows()

        self._err = tk.StringVar(value="")
        # Holder tinggi-tetap: muncul/hilangnya banner error tidak menggeser
        # tinggi kartu maupun tombol aksi di bawahnya.
        self._err_holder = tk.Frame(parent, bg=BG, height=34)
        self._err_holder.pack(fill="x", padx=24, pady=(4, 0))
        self._err_holder.pack_propagate(False)
        self._err_lbl = tk.Label(
            self._err_holder, textvariable=self._err, bg="#7f1d1d", fg="#fecaca",
            anchor="w", justify="left", wraplength=840,
            font=("Segoe UI", 9), padx=12, pady=6,
        )

        # Tombol aksi tetap di luar area scroll agar selalu terlihat.
        bar = ttk.Frame(outer_parent, style="Bg.TFrame", padding=(4, 12, 4, 6))
        bar.pack(fill="x", side="bottom")
        ttk.Button(bar, text="Refresh", style="Primary.TButton",
                   command=self._refresh).pack(side="left")
        ttk.Button(bar, text="Log", style="Action.TButton",
                   command=self._open_log).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="Clear Error Log", style="Action.TButton",
                   command=self._clear_error_log).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="Folder Data", style="Action.TButton",
                   command=self._open_folder).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="Self-Test", style="Action.TButton",
                   command=self._self_test).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="Reset Dead-Letter", style="Action.TButton",
                   command=self._reset_dead_letter).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="Keluar", style="Danger.TButton",
                   command=self.quit).pack(side="right")
        ttk.Button(bar, text="Sembunyikan", style="Action.TButton",
                   command=self.hide).pack(side="right", padx=(0, 8))

    def _build_settings(self, parent):
        outer = ttk.Frame(parent, style="Bg.TFrame", padding=(4, 10))
        outer.pack(fill="both", expand=True)
        canvas = tk.Canvas(outer, bg=BG, highlightthickness=0)
        scroll = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas, style="Bg.TFrame")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=inner, anchor="nw", tags="inner")
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        canvas.bind("<Configure>", lambda e: canvas.itemconfig("inner", width=e.width))
        _bind_mousewheel(canvas, self.root)
        cur = read_env()
        grid = ttk.Frame(inner, style="Bg.TFrame", padding=(4, 0))
        grid.pack(fill="both", expand=True)
        grid.columnconfigure(1, weight=1)
        row = 0
        last_group = None
        for key, label, kind, secret, group in ENV_FIELDS:
            if group != last_group:
                ttk.Label(grid, text=group.upper(), style="Group.TLabel").grid(
                    row=row, column=0, columnspan=2, sticky="w", pady=(12, 4), padx=4)
                row += 1
                last_group = group
            ttk.Label(grid, text=label, style="FieldLabel.TLabel").grid(
                row=row, column=0, sticky="w", padx=4, pady=3)
            cell = ttk.Frame(grid, style="Bg.TFrame")
            cell.grid(row=row, column=1, sticky="ew", padx=4, pady=3)
            cell.columnconfigure(0, weight=1)
            if kind == "bool":
                default_bool = "True" if key in ("NOTIFY_RESTART", "NOTIFY_WEBHOOK_ERROR") else "False"
                raw_val = (cur.get(key, default_bool) or default_bool).strip().lower()
                bvar = tk.BooleanVar(value=raw_val in ("1", "true", "yes", "on"))
                svar = tk.StringVar(value="True" if bvar.get() else "False")
                bvar.trace_add("write", lambda *_, bv=bvar, sv=svar: sv.set("True" if bv.get() else "False"))
                self._env_vars[key] = (svar, kind, secret)
                _ModernCheck(cell, variable=bvar, text="Aktif", bg_color=BG).pack(side="left")
            else:
                var = tk.StringVar(value=cur.get(key, ""))
                self._env_vars[key] = (var, kind, secret)
                entry = ttk.Entry(cell, textvariable=var, show="*" if secret else "")
                entry.grid(row=0, column=0, sticky="ew")
            if key in PATH_KEYS:
                ttk.Button(cell, text="Pilih...", style="Action.TButton",
                           command=lambda v=var: self._pick_folder(v)).grid(
                    row=0, column=1, padx=(8, 0))
            row += 1
        ttk.Label(grid, text="SISTEM", style="Group.TLabel").grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(12, 4), padx=4)
        row += 1
        ttk.Label(grid, text="Jalankan saat Windows menyala (tray)", style="FieldLabel.TLabel").grid(
            row=row, column=0, sticky="w", padx=4, pady=3)
        cell = ttk.Frame(grid, style="Bg.TFrame")
        cell.grid(row=row, column=1, sticky="ew", padx=4, pady=3)
        self._autostart_var = tk.BooleanVar(value=is_autostart_enabled())
        _ModernCheck(cell, variable=self._autostart_var, command=self._toggle_autostart, bg_color=BG).pack(side="left")
        row += 1

        bar = ttk.Frame(parent, style="Bg.TFrame", padding=(4, 12, 4, 6))
        bar.pack(fill="x", side="bottom")
        ttk.Button(bar, text="Simpan", style="Primary.TButton", command=self._save_env).pack(side="left")
        ttk.Button(bar, text="Muat Ulang", style="Action.TButton", command=self._reload_env).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="Export...", style="Action.TButton", command=self._export_env).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="Import...", style="Action.TButton", command=self._import_env).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="Restart Aplikasi", style="Danger.TButton", command=self._restart_app).pack(side="right")
        ttk.Label(bar, text="Perubahan konfigurasi butuh restart.", style="Sub.TLabel").pack(side="left", padx=(12, 0))

    def _toggle_autostart(self):
        enable = self._autostart_var.get()
        if set_autostart(enable):
            logger.info(f"Autostart Windows: {'Aktif' if enable else 'Nonaktif'}")
        else:
            messagebox.showerror("Error", "Gagal mengubah pengaturan autostart di registry.")
            self._autostart_var.set(not enable)

    def _pick_folder(self, var):
        initial = var.get().strip()
        if initial and not os.path.isdir(initial):
            initial = os.path.dirname(initial) if os.path.dirname(initial) else ""
        path = filedialog.askdirectory(
            title="Pilih folder",
            initialdir=initial if initial and os.path.isdir(initial) else None,
            mustexist=True,
        )
        if path:
            # normalisasi ke format Windows
            path = os.path.normpath(path).replace("\\", "/") + "/"
            var.set(path)

    def _export_env(self):
        path = filedialog.asksaveasfilename(
            title="Export konfigurasi",
            defaultextension=".env",
            initialfile="nitgen-gateway.env",
            filetypes=[("Env file", "*.env"), ("Semua file", "*.*")],
        )
        if not path:
            return
        try:
            # simpan dulu isi form ke .env aktif
            self._save_env(silent=True)
            out = export_env(path)
            messagebox.showinfo("Export selesai", "Konfigurasi diekspor ke:\n" + out)
        except Exception as e:
            messagebox.showerror("Export gagal", str(e))

    def _import_env(self):
        path = filedialog.askopenfilename(
            title="Import konfigurasi",
            filetypes=[("Env file", "*.env *.txt"), ("Semua file", "*.*")],
        )
        if not path:
            return
        try:
            imported = import_env(path)
        except Exception as e:
            messagebox.showerror("Import gagal", str(e))
            return
        self._reload_env()
        if not imported:
            messagebox.showwarning("Import", "Tidak ada key yang dikenali di file tersebut.")
            return
        if messagebox.askyesno(
            "Import selesai",
            f"{len(imported)} konfigurasi diimpor.\n\n"
            "Restart aplikasi sekarang untuk menerapkan perubahan?",
        ):
            self._restart_app()
            return
        messagebox.showinfo(
            "Import selesai",
            "Konfigurasi diimpor. Restart aplikasi secara manual untuk menerapkan.",
        )

    def _reload_env(self):
        cur = read_env()
        for key, (var, kind, secret) in self._env_vars.items():
            var.set(cur.get(key, ""))

    @staticmethod
    def _validate_port(raw) -> str | None:
        """Validasi HEALTH_PORT; return pesan error atau None bila valid."""
        v = (raw or "").strip()
        if not v:
            return None  # kosong -> pakai default
        try:
            port = int(v)
        except (TypeError, ValueError):
            return "Health port harus berupa angka."
        if not (1 <= port <= 65535):
            return "Health port harus di rentang 1 - 65535."
        return None

    def _save_env(self, silent=False):
        values = {}
        for key, (var, kind, secret) in self._env_vars.items():
            values[key] = var.get()
        if "HEALTH_PORT" in values:
            err = self._validate_port(values["HEALTH_PORT"])
            if err:
                if not silent:
                    messagebox.showerror("Health port tidak valid", err)
                return None
        try:
            path = write_env(values)
        except Exception as e:
            if not silent:
                messagebox.showerror("Gagal menyimpan", str(e))
            return None
        if not silent:
            # refresh subjudul agar port target langsung terlihat
            try:
                self._sub_head.configure(text=self._subtitle_text())
            except Exception:
                pass
            msg = "Konfigurasi disimpan ke:\n" + path
            try:
                target = int(values.get("HEALTH_PORT") or self._running_port)
            except (TypeError, ValueError):
                target = self._running_port
            if target != self._running_port:
                msg += (
                    "\n\nHealth port berubah: " + str(self._running_port)
                    + " -> " + str(target) + "."
                )
            if messagebox.askyesno(
                "Tersimpan",
                msg + "\n\nRestart aplikasi sekarang untuk menerapkan perubahan?",
            ):
                self._restart_app()
        return path

    def _restart_app(self):
        """Restart proses aplikasi: hentikan semua service lalu spawn ulang."""
        if not messagebox.askyesno(
            "Restart Aplikasi",
            "Aplikasi akan ditutup dan dijalankan ulang.\n"
            "Semua service (poller, webhook, health, heartbeat) akan restart.\n\nLanjutkan?",
        ):
            return
        try:
            exe = sys.executable
            if getattr(sys, "frozen", False):
                target = f'"{exe}"'
            else:
                # mode source: pakai main.py di folder proyek, bukan sys.argv[0]
                base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                script = os.path.join(base, "main.py")
                target = f'"{exe}" "{script}"'
            import tempfile
            bat = os.path.join(tempfile.gettempdir(), "nitgen_gateway_restart.bat")
            pid = os.getpid()
            old_port = self._running_port
            try:
                new_port = int(read_env().get("HEALTH_PORT") or old_port)
            except (TypeError, ValueError):
                new_port = old_port
            ports = sorted({old_port, new_port})
            with open(bat, "w", encoding="utf-8") as f:
                f.write("@echo off\r\n")
                f.write("chcp 65001 >nul\r\n")
                # tunggu proses lama benar-benar mati (max ~60 detik)
                f.write(f':waitpid\r\n')
                f.write(f'tasklist /FI "PID eq {pid}" 2>nul | find "{pid}" >nul\r\n')
                f.write("if not errorlevel 1 (\r\n")
                f.write("  timeout /t 1 /nobreak >nul\r\n")
                f.write("  goto waitpid\r\n")
                f.write(")\r\n")
                # tunggu port health (lama & baru) bebas
                f.write(f':waitport\r\n')
                f.write("set PORTBUSY=0\r\n")
                for p in ports:
                    f.write(
                        f'netstat -ano | findstr ":{p} " | findstr "LISTENING" >nul'
                        " && set PORTBUSY=1\r\n"
                    )
                f.write("if \"%PORTBUSY%\"==\"1\" (\r\n")
                f.write("  timeout /t 1 /nobreak >nul\r\n")
                f.write("  goto waitport\r\n")
                f.write(")\r\n")
                f.write(f"start \"\" {target}\r\n")
                f.write('del "%~f0"\r\n')
            flags = 0x08000000  # CREATE_NO_WINDOW
            env = os.environ.copy()
            for k in list(env.keys()):
                if k.startswith("_PYI") or k.startswith("_MEI"):
                    env.pop(k, None)
            env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
            subprocess.Popen(["cmd", "/c", bat], env=env, creationflags=flags, close_fds=True)
            logger.info("Restart dijadwalkan; menunggu proses lama & port bebas.")
        except Exception:
            logger.exception("Gagal menjadwalkan restart")
            messagebox.showerror(
                "Restart gagal",
                "Tidak dapat menjadwalkan restart otomatis.\nSilakan tutup dan buka ulang aplikasi manual.",
            )
            return
        self.quit()

    def _build_database(self, parent):
        wrap = ttk.Frame(parent, style="Bg.TFrame", padding=(4, 10))
        wrap.pack(fill="both", expand=True)
        top = ttk.Frame(wrap, style="Bg.TFrame")
        top.pack(fill="x")
        ttk.Button(top, text="Muat Ulang", style="Primary.TButton", command=self._load_db).pack(side="left")
        ttk.Button(top, text="Buka File DB", style="Action.TButton", command=self._open_db_file).pack(side="left", padx=(8, 0))
        ttk.Button(top, text="Kirim Ulang Terpilih", style="Action.TButton", command=self._retry_selected).pack(side="left", padx=(8, 0))
        ttk.Button(top, text="Kirim Ulang Semua", style="Action.TButton", command=self._retry_all).pack(side="left", padx=(8, 0))
        self._db_info = tk.StringVar(value="Klik Muat Ulang untuk memuat.")
        self._db_info_lbl = tk.Label(
            top, textvariable=self._db_info, bg=BG, fg=DIM,
            font=("Segoe UI", 9), padx=12, pady=4,
        )
        self._db_info_lbl.pack(side="left", padx=(12, 0))
        cols = (
            ("id", "ID", 56), ("pin", "PIN", 90), ("event", "Event Time", 140),
            ("ts", "Diterima", 140), ("retry", "Retry", 56),
            ("next", "Next Attempt", 140), ("url", "Webhook URL", 200),
        )
        tree = ttk.Treeview(wrap, columns=[c[0] for c in cols], show="headings", height=15, selectmode="extended")
        for c, t, w in cols:
            tree.heading(c, text=t)
            tree.column(c, width=w, anchor="w")
        scroll = ttk.Scrollbar(wrap, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(side="left", fill="both", expand=True, pady=(8, 0))
        scroll.pack(side="right", fill="y", pady=(8, 0))
        tree.bind("<Double-1>", lambda e: self._retry_selected())
        self._db_tree = tree

    def _load_db(self):
        try:
            conn = sqlite3.connect(DATABASE_SQLITE, timeout=5)
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM logs")
            total = cur.fetchone()[0]
            cur.execute(
                "SELECT id, pin, event_time, timestamp, retry_count, "
                "next_attempt_at, webhook_url "
                "FROM logs ORDER BY id DESC LIMIT 500"
            )
            rows = cur.fetchall()
            conn.close()
        except Exception as e:
            self._db_info.set("Gagal membaca DB: " + str(e))
            return
        for item in self._db_tree.get_children():
            self._db_tree.delete(item)
        for row in rows:
            vals = [(x if x not in (None, "") else "-") for x in row]
            self._db_tree.insert("", "end", iid=str(row[0]), values=vals)
        self._db_info.set(
            str(total) + " baris antrean. Menampilkan " + str(len(rows))
            + " terbaru. (klik ganda untuk kirim ulang)"
        )
        self._flash_widget(getattr(self, "_db_info_lbl", None))

    def _retry_selected(self):
        ids = [int(i) for i in self._db_tree.selection() if str(i).isdigit()]
        if not ids:
            messagebox.showinfo("Kirim Ulang", "Pilih dulu baris di tabel.")
            return
        self._retry_ids(ids, source="db")

    def _retry_all(self):
        if getattr(self, "_resend_running", False):
            messagebox.showinfo("Kirim Ulang", "Proses kirim ulang sedang berjalan.")
            return
        try:
            conn = sqlite3.connect(DATABASE_SQLITE, timeout=5)
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM logs")
            total = int(cur.fetchone()[0])
            conn.close()
        except Exception as e:
            messagebox.showerror("Kirim Ulang", "Gagal membaca DB: " + str(e))
            return
        if total <= 0:
            messagebox.showinfo("Kirim Ulang", "Tidak ada data pending di antrean.")
            return
        if not messagebox.askyesno(
            "Kirim Ulang",
            f"Kirim ulang SEMUA {total} baris antrean?\n\n"
            "Proses berjalan di latar belakang dengan jeda agar tidak membebani server tujuan.",
        ):
            return
        self._resend_running = True
        self._db_info.set(f"Mengirim ulang semua {total} baris...")

        def progress(done_n, total_n, stats):
            try:
                msg = (
                    f"Mengirim ulang {done_n}/{total_n} "
                    f"(ok {stats['ok']}, gagal {stats['fail']}, skip {stats['skipped']})..."
                )
                self.root.after(0, lambda m=msg: self._db_info.set(m))
            except Exception:
                pass

        def worker():
            try:
                stats = WebhookSender.resend_all_pending(progress_cb=progress)
            except Exception:
                logger.exception("resend_all_pending gagal")
                stats = {"ok": 0, "fail": 0, "skipped": 0, "total": 0}

            def done():
                self._resend_running = False
                messagebox.showinfo(
                    "Kirim Ulang",
                    f"Selesai. Total: {stats['total']}, Berhasil: {stats['ok']}, "
                    f"Gagal: {stats['fail']}, Duplikat dilewati: {stats['skipped']}.",
                )
                try:
                    self._load_db()
                except Exception:
                    pass

            try:
                self.root.after(0, done)
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True, name="db-resend-all").start()

    def _retry_ids(self, ids, source="db"):
        if getattr(self, "_resend_running", False):
            messagebox.showinfo("Kirim Ulang", "Proses kirim ulang sedang berjalan.")
            return
        info_var = self._q_info if source == "query" else self._db_info
        total = len(ids)
        info_var.set(f"Mengirim ulang {total} baris...")
        self._resend_running = True

        def worker():
            ok = fail = 0
            for idx, log_id in enumerate(ids, 1):
                try:
                    if WebhookSender.resend_by_id(log_id):
                        ok += 1
                    else:
                        fail += 1
                except Exception:
                    logger.exception("resend id=%s gagal", log_id)
                    fail += 1
                if idx % 5 == 0 or idx == total:
                    try:
                        msg = f"Mengirim ulang {idx}/{total} (ok {ok}, gagal {fail})..."
                        self.root.after(0, lambda m=msg: info_var.set(m))
                    except Exception:
                        pass
                time.sleep(0.2)

            def done():
                self._resend_running = False
                messagebox.showinfo(
                    "Kirim Ulang",
                    f"Selesai. Berhasil: {ok}, Gagal: {fail}.",
                )
                try:
                    self._load_db()
                except Exception:
                    pass
                if source == "query":
                    try:
                        self._run_query()
                    except Exception:
                        pass

            try:
                self.root.after(0, done)
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True, name="db-resend").start()

    def _open_db_file(self):
        """Tampilkan isi database SQLite (tabel logs) di dalam aplikasi."""
        if not os.path.exists(DATABASE_SQLITE):
            messagebox.showinfo("Buka File DB", "File database belum ada: " + DATABASE_SQLITE)
            return
        try:
            conn = sqlite3.connect(DATABASE_SQLITE, timeout=5)
            cur = conn.cursor()
            cur.execute(
                "SELECT id, pin, event_time, timestamp, retry_count, "
                "next_attempt_at, webhook_url FROM logs ORDER BY id DESC LIMIT 1000"
            )
            rows = cur.fetchall()
            cur.execute("SELECT COUNT(*) FROM logs")
            total = int(cur.fetchone()[0])
            conn.close()
        except Exception as e:
            messagebox.showerror("Buka File DB", "Gagal membaca DB: " + str(e))
            return

        win = tk.Toplevel(self.root)
        win.title("Database - Antrean Logs")
        win.geometry("1100x600")
        win.transient(self.root)

        ttk.Label(
            win,
            text=f"{DATABASE_SQLITE}  |  Total: {total} baris  |  Menampilkan {len(rows)} terbaru",
        ).pack(anchor="w", padx=10, pady=(8, 0))

        frame = ttk.Frame(win)
        frame.pack(fill="both", expand=True, padx=10, pady=8)
        cols = (
            ("id", "ID", 60), ("pin", "PIN", 90),
            ("event", "Event Time", 140), ("ts", "Diterima", 140),
            ("retry", "Retry", 50), ("next", "Next Attempt", 140),
            ("url", "Webhook URL", 320),
        )
        tree = ttk.Treeview(frame, columns=[c[0] for c in cols], show="headings", height=20)
        for c, t, w in cols:
            tree.heading(c, text=t)
            tree.column(c, width=w, anchor="w")
        vsb = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        hsb = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)

        payload_cache = {}
        for r in rows:
            vals = [(x if x not in (None, "") else "-") for x in r]
            tree.insert("", "end", iid=str(r[0]), values=vals)

        def _show_detail(_event=None):
            sel = tree.selection()
            if not sel:
                return
            log_id = int(sel[0])
            payload = payload_cache.get(log_id)
            if payload is None:
                c2 = None
                try:
                    c2 = sqlite3.connect(DATABASE_SQLITE, timeout=5)
                    cc = c2.cursor()
                    cc.execute("SELECT payload FROM logs WHERE id = ?", (log_id,))
                    row = cc.fetchone()
                    payload = row[0] if row else "(baris tidak ditemukan)"
                except Exception as exc:
                    payload = f"(gagal memuat payload: {exc})"
                finally:
                    if c2 is not None:
                        try:
                            c2.close()
                        except Exception:
                            pass
                payload_cache[log_id] = payload
            dwin = tk.Toplevel(win)
            dwin.title(f"Payload ID {log_id}")
            dwin.geometry("800x500")
            dwin.transient(win)
            txt = scrolledtext.ScrolledText(dwin, wrap="none", font=("Consolas", 9))
            txt.pack(fill="both", expand=True, padx=10, pady=10)
            txt.insert("1.0", str(payload))
            txt.configure(state="disabled")
            ttk.Button(dwin, text="Tutup", command=dwin.destroy).pack(pady=(0, 10))

        tree.bind("<Double-1>", _show_detail)

        btns = ttk.Frame(win)
        btns.pack(fill="x", padx=10, pady=(0, 8))
        ttk.Button(btns, text="Tutup", command=win.destroy).pack(side="right")

    def _build_query(self, parent):
        self._q_rows = {}
        self._q_offset = 0
        self._q_has_more = False
        self._q_loading = False
        self._q_filter = ("", "", "", False)
        wrap = ttk.Frame(parent, style="Bg.TFrame", padding=(4, 10))
        wrap.pack(fill="both", expand=True)
        form = ttk.Frame(wrap, style="Card.TFrame", padding=(16, 12))
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)
        form.columnconfigure(3, weight=1)
        self._q_from = tk.StringVar()
        self._q_to = tk.StringVar()
        self._q_pin = tk.StringVar()
        self._q_ok_only = tk.BooleanVar(value=False)
        ttk.Label(form, text="Dari tanggal", style="CardLabel.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 6), padx=(0, 8))
        ttk.Label(form, text="Sampai tanggal", style="CardLabel.TLabel").grid(row=0, column=2, sticky="w", pady=(0, 6), padx=(0, 8))
        if DateEntry is not None:
            self._q_from_dp = DateEntry(
                form, textvariable=self._q_from, date_pattern="yyyy-mm-dd",
                width=16, borderwidth=1, font=("Segoe UI", 10),
            )
            _apply_date_entry_theme(self._q_from_dp)
            self._q_from_dp.grid(row=0, column=1, sticky="w", pady=(0, 6), padx=(0, 16))
            self._q_to_dp = DateEntry(
                form, textvariable=self._q_to, date_pattern="yyyy-mm-dd",
                width=16, borderwidth=1, font=("Segoe UI", 10),
            )
            _apply_date_entry_theme(self._q_to_dp)
            self._q_to_dp.grid(row=0, column=3, sticky="w", pady=(0, 6))
            self._q_from.set("")
            self._q_to.set("")
            try:
                self._q_from_dp.delete(0, "end")
                self._q_to_dp.delete(0, "end")
            except Exception:
                pass
            ttk.Button(form, text="Hari Ini", style="Action.TButton",
                       command=self._set_today_range).grid(
                row=2, column=0, sticky="w", pady=(4, 0))
            _ModernCheck(form, text="Hanya yang OK", variable=self._q_ok_only,
                         command=self._run_query, bg_color=CARD).grid(
                row=2, column=1, sticky="w", pady=(4, 0), padx=(8, 0))
        else:
            ttk.Entry(form, textvariable=self._q_from).grid(row=0, column=1, sticky="ew", pady=(0, 6), padx=(0, 16))
            ttk.Entry(form, textvariable=self._q_to).grid(row=0, column=3, sticky="ew", pady=(0, 6))
        ttk.Label(form, text="NIP / PIN", style="CardLabel.TLabel").grid(row=1, column=0, sticky="w", padx=(0, 8))
        ttk.Entry(form, textvariable=self._q_pin).grid(row=1, column=1, sticky="ew", padx=(0, 16))
        bar = ttk.Frame(form, style="Card.TFrame")
        bar.grid(row=1, column=2, columnspan=2, sticky="e")
        ttk.Button(bar, text="Cari", style="Primary.TButton", command=self._run_query).pack(side="left")
        ttk.Button(bar, text="Reset", style="Action.TButton", command=self._reset_query).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="Muat Semua", style="Action.TButton", command=self._load_all_query).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="Pilih Semua", style="Action.TButton", command=self._select_all_query).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="Kirim Ulang Terpilih", style="Action.TButton", command=self._retry_query_selected).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text='Kirim Semua', style='Action.TButton', command=self._retry_query_all).pack(side='left', padx=(8, 0))
        self._q_info = tk.StringVar(value="Isi filter lalu klik Cari untuk memuat log absensi dari MDB. Kosongkan filter untuk 500 log terbaru.")
        self._q_info_lbl = tk.Label(
            wrap, textvariable=self._q_info, bg=BG, fg=DIM,
            font=("Segoe UI", 9), padx=8, pady=4, anchor="w",
        )
        self._q_info_lbl.pack(fill="x", pady=(8, 0))
        cols = (
        ('logindex', 'Log ID', 80), ('etime', 'Waktu Data', 145),
        ('pin', 'PIN', 90), ('nama', 'Nama', 160), ('nodeid', 'Node', 60),
        ('status', 'Status', 85), ('verifikasi', 'Verifikasi', 105),
        ('workcode', 'Workcode', 80),
        )
        tree = ttk.Treeview(wrap, columns=[c[0] for c in cols], show="headings", height=18, selectmode="extended")
        for c, t, w in cols:
            tree.heading(c, text=t)
            tree.column(c, width=w, anchor="w")
        scroll = ttk.Scrollbar(wrap, orient="vertical", command=self._on_query_scroll_cmd)
        tree.configure(yscrollcommand=self._on_query_yscroll)
        tree.pack(side="left", fill="both", expand=True, pady=(8, 0))
        scroll.pack(side="right", fill="y", pady=(8, 0))
        self._q_scroll = scroll
        self._q_tree = tree
        tree.bind('<Double-1>', lambda e: self._retry_query_selected())
        tree.bind('<Control-a>', self._on_query_select_all_shortcut)
        tree.bind('<Control-A>', self._on_query_select_all_shortcut)
        tree.bind('<MouseWheel>', lambda e: self.root.after(20, self._check_query_autoscroll), add='+')
        tree.bind('<KeyRelease-Down>', lambda e: self.root.after(20, self._check_query_autoscroll), add='+')
        tree.bind('<KeyRelease-End>', lambda e: self.root.after(20, self._check_query_autoscroll), add='+')

    def _tick(self):
        # Cek shutdown.flag dari installer agar proses bisa berhenti rapi
        # (threads + tray ikut berhenti) sebelum file ditimpa.
        if self._shutdown_flag_path:
            try:
                if os.path.exists(self._shutdown_flag_path):
                    logger.info("Shutdown flag terdeteksi; menutup GUI untuk update.")
                    self.quit()
                    return
            except Exception:
                logger.debug("cek shutdown flag gagal", exc_info=True)
        try:
            self._refresh()
        finally:
            try:
                self.root.after(1500, self._tick)
            except Exception:
                pass

    def _rebuild_watermark_rows(self):
        """Bangun ulang baris watermark per URL sesuai WEBHOOK_URLS terbaru."""
        if not hasattr(self, "_wm_box"):
            return
        urls = list(WEBHOOK_URLS)
        if urls == getattr(self, "_wm_build_urls", None):
            return
        self._wm_build_urls = urls
        for child in self._wm_box.winfo_children():
            child.destroy()
        self._wm_vars = {}
        if not urls:
            ttk.Label(self._wm_box, text="(tidak ada webhook URL terdaftar)",
                      style="CardLabel.TLabel").pack(anchor="w")
            return
        for url in urls:
            row = ttk.Frame(self._wm_box, style="Card.TFrame")
            row.pack(fill="x", pady=1)
            ttk.Label(row, text=url, style="CardLabel.TLabel",
                      anchor="w").pack(side="left")
            var = tk.StringVar(value="-")
            ttk.Label(row, textvariable=var, style="CardValue.TLabel",
                      anchor="e").pack(side="right")
            self._wm_vars[url] = var

    def _refresh(self):
        try:
            snap = HealthMonitor.snapshot()
        except Exception:
            logger.exception("snapshot gagal")
            return
        state = snap.get("poller_state", "?")
        color, label = STATE_MAP.get(state, (DIM, str(state).upper()))
        if state != getattr(self, "_last_state", None):
            self._last_state = state
            self._pulse_state()
        self._dot.configure(fg=color)
        self._state.configure(text=label, fg=color)
        self._sub.configure(
            text="last_poll=" + str(snap.get("last_poll_status") or "-")
            + "   .   errors=" + str(snap.get("consecutive_errors", 0))
            + "   .   trace=" + str(snap.get("last_trace_id") or "-")
        )
        v = self._vars
        v["uptime"].set(_fmt_age(snap.get("uptime_seconds")))
        v["last_poll"].set(_fmt_age(snap.get("last_poll_age_seconds")) + " lalu")
        v["last_row"].set(_fmt_age(snap.get("last_row_age_seconds")) + " lalu")
        v["last_processed"].set(TimestampManager.read_last_timestamp_text() or "-")
        # Watermark per-URL (dinamis bila daftar URL berubah).
        try:
            self._rebuild_watermark_rows()
            per = TimestampManager.read_per_url(list(WEBHOOK_URLS)) if WEBHOOK_URLS else {}
            for url, var in getattr(self, "_wm_vars", {}).items():
                var.set(str(per.get(url) or "-"))
        except Exception:
            logger.debug("refresh watermark per-URL gagal", exc_info=True)
        v["polls"].set(str(snap.get("total_polls", 0)))
        v["rows"].set(str(snap.get("total_rows_processed", 0)))
        v["duration"].set(str(snap.get("last_poll_duration_ms") or 0) + " ms")
        v["sent"].set(
            str(snap.get("total_sent_ok", 0)) + " / " + str(snap.get("total_sent_fail", 0))
        )
        v["retry"].set(
            str(snap.get("total_retries_sent", 0)) + " / " + str(snap.get("total_retries_failed", 0))
        )
        v["queue"].set(str(snap.get("queue_depth", 0)))
        try:
            dead = WebhookSender.get_dead_letter_count()
        except Exception:
            dead = 0
        v["dead"].set(str(dead))
        try:
            mode = str(read_env().get("WEBHOOK_MODE") or WEBHOOK_MODE or "all").upper()
        except Exception:
            mode = str(WEBHOOK_MODE or "all").upper()
        v["wh_mode"].set(mode)
        err = snap.get("last_error")
        if err:
            self._err.set("Error terakhir: " + str(err)[:200])
            if not self._err_lbl.winfo_ismapped():
                self._err_lbl.pack(fill="both", expand=True)
        else:
            self._err.set("")
            if self._err_lbl.winfo_ismapped():
                self._err_lbl.pack_forget()

    def _run_query(self):
        start = _norm_dt(self._q_from.get(), True)
        end = _norm_dt(self._q_to.get(), False)
        pin = self._q_pin.get().strip()
        ok_only = bool(self._q_ok_only.get())
        self._q_filter = (start, end, pin, ok_only)
        self._q_offset = 0
        self._q_has_more = False
        self._fetch_query_page(append=False, load_all=False)

    def _load_all_query(self):
        if self._q_loading:
            return
        start, end, pin, ok_only = self._q_filter
        if not any(self._q_filter) and (self._q_from.get().strip() or self._q_to.get().strip() or self._q_pin.get().strip() or self._q_ok_only.get()):
            start = _norm_dt(self._q_from.get(), True)
            end = _norm_dt(self._q_to.get(), False)
            pin = self._q_pin.get().strip()
            ok_only = bool(self._q_ok_only.get())
            self._q_filter = (start, end, pin, ok_only)
        self._q_offset = 0
        self._fetch_query_page(append=False, load_all=True)

    def _fetch_query_page(self, append=False, load_all=False):
        if self._q_loading:
            return
        self._q_loading = True
        start, end, pin, ok_only = self._q_filter
        offset = self._q_offset if append else 0
        limit = 1000000 if load_all else PAGE_SIZE
        self._q_info.set('Memuat semua log absensi dari MDB...' if load_all else ('Memuat log berikutnya...' if append else 'Memuat log absensi dari MDB...'))
        self._flash_widget(getattr(self, '_q_info_lbl', None), cycles=4)

        def worker():
            try:
                rows = LogDB.list_logs(
                    start=start,
                    end=end,
                    pin=pin,
                    limit=limit,
                    ok_only=ok_only,
                    offset=offset,
                )
                err = None
            except Exception as e:
                rows = []
                err = str(e)

            def done():
                self._q_loading = False
                if err:
                    self._q_info.set('Gagal membaca MDB: ' + err)
                    return
                if not append:
                    for item in self._q_tree.get_children():
                        self._q_tree.delete(item)
                    self._q_rows = {}
                added = 0
                for row in rows:
                    iid = row.logindex or (row.waktu + '|' + row.raw_userid)
                    if iid in self._q_rows:
                        iid = f"{iid}#{offset + added}"
                    self._q_rows[iid] = row
                    if row.status == 0:
                        status = 'OK'
                    else:
                        status = 'Gagal (' + str(row.status) + ')'
                    self._q_tree.insert('', 'end', iid=iid, values=(row.logindex or '-', row.waktu, row.pin, row.nama or '-', row.nodeid, status, describe_authtype(row.verifikasi), row.workcode))
                    added += 1
                total_shown = len(self._q_rows)
                self._q_offset = total_shown
                self._q_has_more = (not load_all) and (len(rows) >= PAGE_SIZE)
                if not total_shown:
                    msg = 'Tidak ada log yang cocok. Longgarkan rentang tanggal atau kosongkan PIN.'
                elif self._q_has_more:
                    msg = f'{total_shown} log ditampilkan (terbaru dulu). Scroll ke bawah untuk memuat {PAGE_SIZE} lagi atau klik Muat Semua.'
                else:
                    msg = f'{total_shown} log ditampilkan (terbaru dulu). Semua log sesuai filter sudah dimuat.'
                self._q_info.set(msg)
                self._flash_widget(getattr(self, '_q_info_lbl', None))

            try:
                self.root.after(0, done)
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True, name='mdb-query').start()

    def _on_query_scroll_cmd(self, *args):
        self._q_tree.yview(*args)
        self.root.after(20, self._check_query_autoscroll)

    def _on_query_yscroll(self, first, last):
        try:
            self._q_scroll.set(first, last)
        except Exception:
            pass
        try:
            if float(last) >= 0.98:
                self.root.after(20, self._check_query_autoscroll)
        except (TypeError, ValueError):
            pass

    def _check_query_autoscroll(self):
        if not getattr(self, '_q_has_more', False) or getattr(self, '_q_loading', False):
            return
        try:
            _, last = self._q_tree.yview()
            if float(last) >= 0.98:
                self._fetch_query_page(append=True, load_all=False)
        except Exception:
            pass

    def _select_all_query(self):
        children = self._q_tree.get_children()
        if not children:
            return
        self._q_tree.selection_set(children)
        self._q_tree.focus_set()

    def _on_query_select_all_shortcut(self, _event=None):
        self._select_all_query()
        return "break"

    def _set_today_range(self):
        today = _dt.date.today().strftime('%Y-%m-%d')
        self._q_from.set(today)
        self._q_to.set(today)

    def _reset_query(self):
        self._q_from.set('')
        self._q_to.set('')
        self._q_pin.set('')
        self._q_ok_only.set(False)
        for dp in (getattr(self, '_q_from_dp', None), getattr(self, '_q_to_dp', None)):
            if dp is not None:
                try:
                    dp.delete(0, 'end')
                except Exception:
                    pass
        self._run_query()

    def _retry_query_selected(self):
        rows = []
        for iid in self._q_tree.selection():
            row = getattr(self, '_q_rows', {}).get(iid)
            if row is not None:
                rows.append(row)
        if not rows:
            messagebox.showinfo('Kirim Ulang', 'Pilih satu atau lebih baris log di tabel dulu.')
            return
        self._resend_query_rows(rows)

    def _retry_query_all(self):
        rows = list(getattr(self, '_q_rows', {}).values())
        if not rows:
            messagebox.showinfo('Kirim Ulang', 'Tidak ada baris pada tabel. Klik Cari dulu.')
            return
        self._resend_query_rows(rows)

    def _resend_query_rows(self, rows):
        msg = 'Kirim ulang ' + str(len(rows)) + ' log absensi ke webhook terdaftar?'
        if not messagebox.askyesno('Kirim Ulang', msg):
            return
        self._q_info.set('Mengirim ulang ' + str(len(rows)) + ' log...')

        def worker():
            ok = 0
            fail = 0
            for row in rows:
                try:
                    payload = row.to_payload()
                    trace = uuid.uuid4().hex[:12]
                    if WebhookSender.send_payload(payload, trace_id=trace):
                        ok += 1
                    else:
                        fail += 1
                except Exception:
                    logger.exception('Kirim ulang log MDB gagal')
                    fail += 1

            def done():
                extra = ''
                if fail:
                    extra = ' Yang gagal masuk antrean retry background.'
                res = 'Selesai. Berhasil: ' + str(ok) + ', Gagal: ' + str(fail) + '.' + extra
                messagebox.showinfo('Kirim Ulang', res)
                self._q_info.set(res)
                try:
                    self._load_db()
                except Exception:
                    pass
                try:
                    self._run_query()
                except Exception:
                    pass

            try:
                self.root.after(0, done)
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True, name='mdb-resend').start()


    def _clear_error_log(self):
        if callable(self._on_clear_log):
            ok, msg = self._on_clear_log()
        else:
            ok, msg = False, "Handler clear error log tidak tersedia."
        if ok:
            messagebox.showinfo("Clear Error Log", msg)
        else:
            messagebox.showwarning("Clear Error Log", msg)

    def _open_log(self):
        """Tampilkan isi error.log dalam dialog internal (tanpa buka file eksternal)."""
        p = os.path.join(app_data_dir(), "error.log")
        if not os.path.exists(p):
            messagebox.showinfo("Error Log", "File error.log tidak ditemukan.")
            return
        try:
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
        except Exception as exc:
            messagebox.showerror("Error Log", f"Gagal membaca error.log:\n{exc}")
            logger.debug("baca error.log gagal", exc_info=True)
            return

        if not lines:
            messagebox.showinfo("Error Log", "Error log kosong.")
            return

        # Ambil 200 baris terakhir agar dialog tetap ringan meski file besar.
        tail = lines[-200:]
        content = "".join(tail)

        win = tk.Toplevel(self.root)
        win.title("Error Log")
        win.geometry("900x500")
        win.transient(self.root)
        win.grab_set()

        ttk.Label(
            win,
            text=f"Menampilkan {len(tail)} baris terakhir dari {len(lines)} baris total",
        ).pack(anchor="w", padx=10, pady=(8, 0))

        txt = scrolledtext.ScrolledText(win, wrap="none", font=("Consolas", 9))
        txt.pack(fill="both", expand=True, padx=10, pady=8)
        txt.insert("1.0", content)
        txt.configure(state="disabled")

        btns = ttk.Frame(win)
        btns.pack(fill="x", padx=10, pady=(0, 8))

        def _copy():
            self.root.clipboard_clear()
            self.root.clipboard_append(content)
            messagebox.showinfo("Salin", "Isi log telah disalin ke clipboard.")

        ttk.Button(btns, text="Salin ke Clipboard", command=_copy).pack(side="left", padx=(0, 8))
        ttk.Button(btns, text="Tutup", command=win.destroy).pack(side="right")

        win.wait_window()

    def _open_folder(self):
        try:
            os.startfile(app_data_dir())  # type: ignore[attr-defined]
        except Exception:
            logger.debug("buka folder gagal", exc_info=True)

    def _self_test(self):
        import json as _json
        try:
            res = run_self_test()
        except Exception as exc:
            messagebox.showerror("Self-Test", f"Gagal menjalankan self-test:\n{exc}")
            return
        lines = []
        lines.append("MDB/ODBC: " + ("OK" if res.get("odbc") else "GAGAL"))
        if res.get("odbc_error"):
            lines.append("  " + str(res["odbc_error"])[:200])
        lines.append("Mode webhook: " + str(res.get("webhook_mode")).upper())
        whs = res.get("webhooks") or []
        if not whs:
            lines.append("Webhook: (tidak ada URL terdaftar)")
        for item in whs:
            if item.get("ok"):
                lines.append(f"  [OK] {item.get('url')} -> {item.get('status')}")
            else:
                detail = item.get("error") or ("HTTP " + str(item.get("status")))
                lines.append(f"  [GAGAL] {item.get('url')} -> {detail}")
        messagebox.showinfo("Self-Test", "\n".join(lines))

    def _reset_dead_letter(self):
        try:
            n = WebhookSender.get_dead_letter_count()
        except Exception:
            n = 0
        if n <= 0:
            messagebox.showinfo("Reset Dead-Letter", "Tidak ada item dead-letter.")
            return
        if not messagebox.askyesno(
            "Reset Dead-Letter",
            f"Kembalikan {n} item dead-letter ke antrean retry?",
        ):
            return
        try:
            done = WebhookSender.reset_dead_letter()
        except Exception as exc:
            messagebox.showerror("Reset Dead-Letter", f"Gagal reset:\n{exc}")
            return
        messagebox.showinfo("Reset Dead-Letter", f"{done} item dikembalikan ke antrean.")
        self._refresh()

    def _flash_widget(self, widget, base_bg=None, base_fg=None, cycles=8):
        """Pulse warna background widget dari accent ke warna asli."""
        if widget is None:
            return
        try:
            bg0 = base_bg or widget.cget("background")
            fg0 = base_fg or widget.cget("foreground")
        except Exception:
            return

        def step(n):
            if n > cycles:
                try:
                    widget.configure(background=bg0, foreground=fg0)
                except Exception:
                    pass
                return
            phase = n / cycles
            intensity = 0.45 * (1 - abs(2 * phase - 1))
            try:
                widget.configure(
                    background=_blend(bg0, ACCENT, intensity),
                    foreground=_blend(fg0, "#ffffff", intensity),
                )
            except Exception:
                return
            widget.after(40, lambda: step(n + 1))

        step(1)

    def _nav_hover(self, btn, entering):
        if getattr(btn, "_active", False):
            return
        try:
            btn.configure(fg=FG if entering else DIM, bg=BORDER if entering else CARD2)
        except Exception:
            pass

    def _show_tab(self, key):
        if key not in self._nav_btns:
            return
        for k, (btn, frame) in self._nav_btns.items():
            active = k == key
            btn._active = active
            try:
                btn.configure(
                    fg=ACCENT if active else DIM,
                    bg=CARD2,
                )
            except Exception:
                pass
            if active:
                frame.pack(fill="both", expand=True)
            else:
                frame.pack_forget()
        self._active_tab = key
        # geser underline ke bawah tombol aktif
        btn, _ = self._nav_btns[key]
        try:
            x = btn.winfo_x()
            w = btn.winfo_width()
            self._nav_underline.place(x=x, y=btn.winfo_height() - 3, width=w, height=3)
            self._nav_underline.lift()
        except Exception:
            pass
        # animasi saat pindah tab
        if key == "dash":
            try:
                self._refresh()
                self._flash_widget(self._state, cycles=6)
            except Exception:
                pass

    def _pulse_state(self):
        """Animasi pulse pada titik status (glow dari BG ke warna state)."""
        if not hasattr(self, "_dot"):
            return
        try:
            target = self._dot.cget("fg")
        except Exception:
            return
        if target not in (ERR, WARN, OK, INFO):
            return
        if getattr(self, "_pulse_active", False):
            return
        self._pulse_active = True
        frames = 10

        def step(n):
            if n > frames:
                try:
                    self._dot.configure(fg=target)
                finally:
                    self._pulse_active = False
                return
            phase = n / frames
            amount = 0.9 * (1 - abs(2 * phase - 1))
            try:
                self._dot.configure(fg=_blend(BG, target, amount))
            except Exception:
                self._pulse_active = False
                return
            self.root.after(45, lambda: step(n + 1))

        step(1)

    def hide(self):
        self.root.withdraw()

    def show(self):
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
        except Exception:
            logger.debug("show gagal", exc_info=True)

    def quit(self):
        try:
            self._on_quit()
        finally:
            if self._shutdown_flag_path:
                try:
                    if os.path.exists(self._shutdown_flag_path):
                        os.remove(self._shutdown_flag_path)
                except Exception:
                    pass
            try:
                self.root.quit()
                self.root.destroy()
            except Exception:
                pass

    def run(self):
        self.root.mainloop()
