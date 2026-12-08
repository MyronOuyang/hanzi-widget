#!/usr/bin/env python3
"""Hanzi Widget - a small always-on desktop widget that quizzes you on HSK 1-5 vocabulary.

Linux port of the Windows hanzi_widget.pyw (X11, or Wayland through XWayland).

Run with:  python3 hanzi_widget.py [--quiz]
Add an app-menu launcher:  python3 hanzi_widget.py --install
Settings and progress are stored in $XDG_CONFIG_HOME/hanzi-widget (default ~/.config/hanzi-widget).
Word data: drkameleon/complete-hsk-vocabulary (MIT), based on CC-CEDICT.
"""
import datetime
import difflib
import json
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
import tkinter as tk
from tkinter import font as tkfont, ttk, messagebox

APP_NAME = "HanziWidget"
APP_DIR = os.path.dirname(os.path.abspath(__file__))
# Next to the script, else the shared copy one level up (repo layout: {linux,windows}/ beside hsk_data.json).
DATA_FILE = next((p for p in (os.path.join(APP_DIR, "hsk_data.json"),
                              os.path.join(os.path.dirname(APP_DIR), "hsk_data.json")) if os.path.exists(p)),
                 os.path.join(APP_DIR, "hsk_data.json"))
CONFIG_HOME = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
DATA_HOME = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
USER_DIR = os.path.join(CONFIG_HOME, "hanzi-widget")
SETTINGS_FILE = os.path.join(USER_DIR, "settings.json")
PROGRESS_FILE = os.path.join(USER_DIR, "progress.json")
AUTOSTART_FILE = os.path.join(CONFIG_HOME, "autostart", "hanzi-widget.desktop")
LAUNCHER_FILE = os.path.join(DATA_HOME, "applications", "hanzi-widget.desktop")
SINGLE_INSTANCE_PORT = 48765

DEFAULTS = {
    "levels": [1, 2],
    "interval_min": 15,
    "cards_per_round": 1,
    "script": "simplified",        # simplified | traditional | both
    "pinyin": "hint",              # show | hint
    "tone_colors": True,
    "new_per_day": 20,
    "sound": True,
    "speak": False,
    "always_on_top": True,
    "idle_opacity": 0.85,
    "auto_close_correct": 8,       # seconds a correct answer stays up; 0 = until clicked
    "retype_on_miss": False,
    "quiet_enabled": False,
    "quiet_from": "22:00",
    "quiet_to": "08:00",
    "skip_fullscreen": True,
    "theme": "dark",
    "mini": False,
    "anchor": None,                # [right, bottom] of the widget in screen px
}

# Leitner boxes -> time until next review (seconds)
BOX_INTERVALS = [30 * 60, 4 * 3600, 24 * 3600, 3 * 86400, 7 * 86400, 21 * 86400, 60 * 86400]
MASTERED_BOX = 4

THEMES = {
    "dark": dict(bg="#1d1e23", panel="#25272d", fg="#ececee", sub="#9c9ea7", faint="#5f626b",
                 accent="#e2553f", good="#3fbf7f", bad="#ec5b52", border="#383a42",
                 entry="#2e3037", hover="#33363e",
                 tones=["#ff6b6b", "#5fd38d", "#6aa8ff", "#c68cff", "#a3a6ae"]),
    "light": dict(bg="#fbfaf6", panel="#f1efe9", fg="#1e1f23", sub="#65686f", faint="#a7a9ae",
                  accent="#c4372a", good="#1f8a52", bad="#c8352d", border="#d9d5cc",
                  entry="#ffffff", hover="#e8e5dd",
                  tones=["#d62f2f", "#1f9a4d", "#2a62d4", "#8a3fd1", "#7b7e86"]),
}

# Replaced by pick_fonts() with the first family installed on this machine.
FONT_UI = "Sans"
FONT_SC = "Sans"
FONT_TC = "Sans"
FONT_MONO = "Monospace"

FONT_CHOICES = {
    "FONT_UI": ["Ubuntu Sans", "Ubuntu", "Cantarell", "Noto Sans", "DejaVu Sans"],
    "FONT_SC": ["Noto Sans CJK SC", "Source Han Sans SC", "WenQuanYi Micro Hei", "WenQuanYi Zen Hei",
                "Droid Sans Fallback"],
    "FONT_TC": ["Noto Sans CJK TC", "Source Han Sans TC", "AR PL UMing TW", "Noto Sans CJK SC",
                "WenQuanYi Micro Hei"],
    "FONT_MONO": ["Ubuntu Sans Mono", "Ubuntu Mono", "DejaVu Sans Mono", "Noto Sans Mono"],
}


def pick_fonts(root):
    """Point the FONT_* globals at installed families (fontconfig still fills in missing glyphs)."""
    installed = set(tkfont.families(root))
    for name, choices in FONT_CHOICES.items():
        family = next((c for c in choices if c in installed), None)
        if family:
            globals()[name] = family


# --------------------------------------------------------------------------- utils
def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def today_str():
    return datetime.date.today().isoformat()


def parse_hhmm(s):
    try:
        h, m = s.strip().split(":")
        return int(h) * 60 + int(m)
    except Exception:
        return None


def in_quiet_hours(settings):
    if not settings["quiet_enabled"]:
        return False
    a, b = parse_hhmm(settings["quiet_from"]), parse_hhmm(settings["quiet_to"])
    if a is None or b is None or a == b:
        return False
    now = datetime.datetime.now()
    n = now.hour * 60 + now.minute
    return a <= n < b if a < b else (n >= a or n < b)


# ---- Linux desktop helpers (X11 tools; under Wayland they see XWayland's view of the desktop)
def _run(cmd, timeout=3):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _spawn(cmd):
    try:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError:
        return False


def monitors():
    """[(left, top, right, bottom, is_primary)] from xrandr; empty if xrandr is unavailable."""
    out = []
    for line in _run(["xrandr", "--listmonitors"]).splitlines()[1:]:
        m = re.search(r"(\d+)/\d+x(\d+)/\d+\+(-?\d+)\+(-?\d+)", line)
        if m:
            w, h, x, y = map(int, m.groups())
            out.append((x, y, x + w, y + h, "*" in line.split()[1]))
    return out


def work_area(root, point=None):
    """Usable (left, top, right, bottom) of the monitor containing point, else of the primary monitor."""
    mons = monitors()
    mon = None
    if point:
        mon = next((m for m in mons if m[0] <= point[0] < m[2] and m[1] <= point[1] < m[3]), None)
    if mon is None:
        mon = next((m for m in mons if m[4]), mons[0] if mons else None)
    if mon is None:
        mon = (0, 0, root.winfo_screenwidth(), root.winfo_screenheight())
    left, top, right, bottom = mon[:4]
    # _NET_WORKAREA is a single rectangle (screen minus panels/docks). With monitors of different sizes it
    # clips the secondary ones, and panels normally live on the primary, so only trim the primary monitor.
    nums = re.findall(r"\d+", _run(["xprop", "-root", "-notype", "_NET_WORKAREA"]).partition("=")[2])
    if len(nums) >= 4 and (len(mon) < 5 or mon[4]):
        wx, wy, ww, wh = map(int, nums[:4])
        l2, t2, r2, b2 = max(left, wx), max(top, wy), min(right, wx + ww), min(bottom, wy + wh)
        if r2 - l2 > 100 and b2 - t2 > 100:
            left, top, right, bottom = l2, t2, r2, b2
    return left, top, right, bottom


def foreground_is_fullscreen():
    """True if the focused window is full screen. Only X11/XWayland windows are visible to this check."""
    m = re.search(r"0x[0-9a-fA-F]+", _run(["xprop", "-root", "_NET_ACTIVE_WINDOW"]))
    if not m or int(m.group(0), 16) == 0:
        return False
    return "_NET_WM_STATE_FULLSCREEN" in _run(["xprop", "-id", m.group(0), "_NET_WM_STATE"])


def desktop_entry(extra_lines=()):
    script = os.path.abspath(__file__)
    lines = ["[Desktop Entry]", "Type=Application", "Name=Hanzi Widget",
             "Comment=Quizzes you on HSK vocabulary every few minutes",
             f'Exec="{sys.executable}" "{script}"', f"Path={APP_DIR}",
             "Icon=accessories-dictionary", "Terminal=false", "Categories=Education;Languages;",
             *extra_lines]
    return "\n".join(lines) + "\n"


def write_desktop_file(path, extra_lines=()):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(desktop_entry(extra_lines))


def startup_enabled():
    return os.path.exists(AUTOSTART_FILE)


def set_startup(enabled):
    if enabled:
        write_desktop_file(AUTOSTART_FILE, ["X-GNOME-Autostart-enabled=true"])
    elif os.path.exists(AUTOSTART_FILE):
        os.remove(AUTOSTART_FILE)


def play_alert(root):
    """Desktop 'new message' sound; falls back to the X bell."""
    if shutil.which("canberra-gtk-play") and _spawn(["canberra-gtk-play", "-i", "message-new-instant"]):
        return
    sound = "/usr/share/sounds/freedesktop/stereo/message-new-instant.oga"
    for player in ("pw-play", "paplay"):
        if shutil.which(player) and os.path.exists(sound) and _spawn([player, sound]):
            return
    root.bell()


# ---- Text to speech (speech-dispatcher or espeak-ng with a Mandarin voice, if installed)
def find_tts():
    """Command prefix that speaks Mandarin text appended to it, or None."""
    if shutil.which("spd-say"):
        for line in _run(["spd-say", "-L"], timeout=10).splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[-2].lower() in ("cmn", "zh", "zh-cn"):
                return ["spd-say", "-l", parts[-2], "-r", "-30"]
    if shutil.which("espeak-ng"):
        voices = _run(["espeak-ng", "--voices=cmn"], timeout=10)
        if "cmn" in voices:
            return ["espeak-ng", "-v", "cmn", "-s", "130"]
    return None


def make_undecorated(root):
    """Borderless window that can still take keyboard focus.

    Windows uses overrideredirect, but on Linux the window manager never gives an override-redirect
    window keyboard focus (GNOME on Wayland ignores focus requests from it entirely), so typing an
    answer would go to the window behind the card. A 'splash' window is undecorated, honours the
    position we give it and still gets focus. HANZI_WIDGET_OVERRIDE=1 restores the Windows behaviour.
    """
    if os.environ.get("HANZI_WIDGET_OVERRIDE") != "1":
        try:
            root.attributes("-type", "splash")
            return
        except tk.TclError:
            pass
    root.overrideredirect(True)


# --------------------------------------------------------------------------- answer checking
STOP = {"to", "be", "a", "an", "the", "of", "sb", "sth", "sbs", "ones", "oneself", "someone",
        "something", "somebody", "for", "in", "on", "at", "with", "is", "are", "or", "and", "etc",
        "as", "by", "from", "it", "its", "one", "do", "used", "particle"}


def _base(s):
    s = s.lower()
    s = re.sub(r"\[[^\]]*\]", " ", s)          # pinyin in brackets
    s = re.sub(r"[^\x00-\x7f]", " ", s)          # hanzi etc.
    s = s.replace("'s", "s").replace("'", "")
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"^(to be |to |a |an |the )", "", s)
    return s


def _stem(w):
    for suf, rep in (("ies", "y"), ("ing", ""), ("ed", ""), ("s", "")):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            return w[: -len(suf)] + rep
    return w


def _content(s):
    return {_stem(w) for w in s.split() if w not in STOP}


def _candidates(meanings):
    out = []
    for m in meanings:
        m = re.sub(r"\bCL:.*", "", m)
        for part in re.split(r"[;,]", m):
            no_paren = _base(re.sub(r"\([^)]*\)", " ", part))
            with_paren = _base(part.replace("(", " ").replace(")", " "))
            inner = re.findall(r"\(([^)]*)\)", part)
            for c in [no_paren, with_paren] + [_base(i) for i in inner if "used" not in i]:
                if c and c not in out:
                    out.append(c)
    return out


def _pinyin_key(s):
    import unicodedata
    s = unicodedata.normalize("NFD", s.lower().replace("ü", "u").replace("u:", "u").replace("v", "u"))
    return re.sub(r"[^a-z]", "", "".join(c for c in s if not unicodedata.combining(c)))


def is_pinyin_answer(answer, pinyin):
    """True if the user typed the word's pinyin (tones/spaces optional) instead of its meaning."""
    a = _pinyin_key(answer)
    return bool(a) and a == _pinyin_key(pinyin)


def check_answer(answer, meanings):
    cands = _candidates(meanings)
    parts = [p for p in re.split(r"[,;/]|\bor\b", answer.lower()) if p.strip()]
    for p in parts:
        a = _base(p)
        if not a:
            continue
        ca = _content(a)
        for c in cands:
            if a == c:
                return True
            if len(a) >= 4 and difflib.SequenceMatcher(None, a, c).ratio() >= 0.84:
                return True
            cc = _content(c)
            if ca and cc:
                if ca <= cc and len(ca) * 2 >= len(cc):
                    return True
                if cc <= ca and len(ca) <= len(cc) + 1:
                    return True
                if len(ca) == len(cc) == 1:
                    x, y = next(iter(ca)), next(iter(cc))
                    if len(x) >= 4 and difflib.SequenceMatcher(None, x, y).ratio() >= 0.8:
                        return True
    return False


JUNK = re.compile(r"(\(abbr\. for|^(variant of|old variant|also pr\.|also written|surname|see |used in |abbr\. for|japanese|archaic|\(archaic|\(old\)|\(Tw\)|erhua variant|\(dialect\)))", re.I)


def display_meanings(meanings):
    shown = [m for m in meanings if not JUNK.match(m)]
    return shown or meanings[:1]


# --------------------------------------------------------------------------- small widgets
class FlatButton(tk.Label):
    def __init__(self, master, text, command, theme, kind="normal", **kw):
        self.t = theme
        self.kind = kind
        bg, fg = self._colors()
        super().__init__(master, text=text, bg=bg, fg=fg, cursor="hand2",
                         font=kw.pop("font", (FONT_UI, 9, "bold" if kind == "primary" else "normal")),
                         padx=kw.pop("padx", 10), pady=kw.pop("pady", 4), **kw)
        self.command = command
        self.bind("<Button-1>", lambda e: self.command())
        self.bind("<Enter>", lambda e: self.config(bg=self._colors(True)[0]))
        self.bind("<Leave>", lambda e: self.config(bg=self._colors()[0]))

    def _colors(self, hover=False):
        t = self.t
        if self.kind == "primary":
            return (t["accent"], "#ffffff") if not hover else (t["bad"], "#ffffff")
        if self.kind == "ghost":
            return (t["hover"] if hover else t["bg"], t["sub"])
        return (t["hover"] if hover else t["panel"], t["fg"])


class Tooltip:
    def __init__(self, widget, text):
        self.w, self.text, self.tip = widget, text, None
        widget.bind("<Enter>", self.show, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<ButtonPress>", self.hide, add="+")
        widget.bind("<Destroy>", self.hide, add="+")

    def show(self, _e=None):
        if self.tip:
            return
        x = self.w.winfo_rootx() + 10
        y = self.w.winfo_rooty() - 28
        self.tip = tw = tk.Toplevel(self.w)
        tw.overrideredirect(True)
        tw.attributes("-topmost", True)
        tk.Label(tw, text=self.text, bg="#111", fg="#eee", font=(FONT_UI, 8), padx=6, pady=2).pack()
        tw.geometry(f"+{x}+{y}")

    def hide(self, _e=None):
        if self.tip:
            self.tip.destroy()
            self.tip = None


# --------------------------------------------------------------------------- the app
class HanziWidget:
    def __init__(self, root):
        self.root = root
        self.words = load_json(DATA_FILE, [])
        if not self.words:
            messagebox.showerror(APP_NAME, f"Could not load word list:\n{DATA_FILE}")
            sys.exit(1)
        for i, w in enumerate(self.words):
            w["key"] = w["s"] + "|" + w["p"]
            w["i"] = i
        self.by_key = {w["key"]: w for w in self.words}

        s = load_json(SETTINGS_FILE, {})
        self.settings = {**DEFAULTS, **s}
        self.progress = load_json(PROGRESS_FILE, {"words": {}, "days": {}})
        self.progress.setdefault("words", {})
        self.progress.setdefault("days", {})

        self.scale = root.winfo_fpixels("1i") / 96.0
        self.state = "idle"          # idle | ask | right | wrong
        self.card = None
        self.answer = ""
        self.hint_used = False
        self.pinyin_revealed = False
        self.cards_left = 0
        self.last_keys = []
        self.snapshot = None
        self.paused_until = 0
        self.next_at = time.time() + self.settings["interval_min"] * 60
        self.status_note = ""
        self.auto_job = None
        self.settings_win = None
        self.tts_available = None    # unknown until checked
        self.tts_cmd = None
        self.drag = None
        self.queue = []
        self.ask_note = ""              # keys to quiz next (e.g. drilling trouble words)
        self.auto_popup = False         # card came from the timer: don't take focus until it's clicked
        self.hovering = False           # pointer over the card: hold the auto-close countdown

        make_undecorated(root)
        root.title(APP_NAME)
        # Keep the window unmapped until it has a position: a window mapped without one gets centred by
        # the window manager, which then ignores the position we set straight afterwards.
        root.withdraw()
        self.build_ui()
        self.apply_window_attrs()
        root.deiconify()
        root.bind("<FocusIn>", self._on_focus_in, add="+")
        root.bind("<Enter>", self._on_pointer_enter, add="+")
        root.bind("<Leave>", self._on_pointer_leave, add="+")
        root.after(1000, self.tick)
        root.after(500, self._check_tts)

    # ------------------------------------------------------------ helpers
    def S(self, px):
        return int(px * self.scale)

    @property
    def t(self):
        return THEMES.get(self.settings["theme"], THEMES["dark"])

    def _check_tts(self):
        def work():
            self.tts_cmd = find_tts()
            self.tts_available = self.tts_cmd is not None
        threading.Thread(target=work, daemon=True).start()

    def save_settings(self):
        save_json(SETTINGS_FILE, self.settings)

    def save_progress(self):
        save_json(PROGRESS_FILE, self.progress)

    def day(self, d=None):
        return self.progress["days"].setdefault(d or today_str(), {"n": 0, "ok": 0, "new": 0})

    def active_words(self):
        lv = set(self.settings["levels"]) or {1}
        return [w for w in self.words if w["l"] in lv]

    def chars_for(self, w):
        sc = self.settings["script"]
        if sc == "traditional":
            return [(w["t"], FONT_TC)]
        if sc == "both" and w["t"] != w["s"]:
            return [(w["s"], FONT_SC), (w["t"], FONT_TC)]
        return [(w["s"], FONT_SC)]

    # ------------------------------------------------------------ UI construction
    def build_ui(self):
        for c in self.root.winfo_children():
            c.destroy()
        t = self.t
        self.root.configure(bg=t["border"])
        self.outer = tk.Frame(self.root, bg=t["bg"])
        self.outer.pack(fill="both", expand=True, padx=1, pady=1)

        # ---- idle bar
        self.idle = tk.Frame(self.outer, bg=t["bg"])
        self.badge = tk.Label(self.idle, text="汉", bg=t["accent"], fg="#fff", font=(FONT_SC, 13, "bold"),
                              width=2, cursor="fleur")
        self.badge.pack(side="left", padx=(8, 8), pady=8, ipady=2)
        txt = tk.Frame(self.idle, bg=t["bg"])
        txt.pack(side="left", fill="x", expand=True)
        self.idle_main = tk.Label(txt, text="", bg=t["bg"], fg=t["fg"], font=(FONT_UI, 10, "bold"), anchor="w")
        self.idle_main.pack(fill="x")
        self.idle_sub = tk.Label(txt, text="", bg=t["bg"], fg=t["sub"], font=(FONT_UI, 8), anchor="w")
        self.idle_sub.pack(fill="x")
        btns = tk.Frame(self.idle, bg=t["bg"])
        btns.pack(side="right", padx=6)
        b = FlatButton(btns, "▶", self.quiz_now, t, kind="ghost", font=(FONT_UI, 11), padx=6)
        b.pack(side="left")
        Tooltip(b, "Quiz me now")
        b = FlatButton(btns, "⚙", self.open_settings, t, kind="ghost", font=(FONT_UI, 11), padx=6)
        b.pack(side="left")
        Tooltip(b, "Settings & stats")
        b = FlatButton(btns, "–", self.toggle_mini, t, kind="ghost", font=(FONT_UI, 11), padx=6)
        b.pack(side="left")
        Tooltip(b, "Shrink to badge")

        # ---- mini badge
        self.mini = tk.Frame(self.outer, bg=t["bg"])
        self.mini_lbl = tk.Label(self.mini, text="汉", bg=t["accent"], fg="#fff", font=(FONT_SC, 14, "bold"),
                                 width=2, cursor="fleur")
        self.mini_lbl.pack(padx=4, pady=(4, 0), ipady=2)
        self.mini_time = tk.Label(self.mini, text="", bg=t["bg"], fg=t["sub"], font=(FONT_UI, 7))
        self.mini_time.pack(pady=(0, 3))

        # ---- quiz card
        self.quiz = tk.Frame(self.outer, bg=t["bg"])
        top = tk.Frame(self.quiz, bg=t["bg"])
        top.pack(fill="x", padx=10, pady=(8, 0))
        self.q_level = tk.Label(top, text="", bg=t["bg"], fg=t["sub"], font=(FONT_UI, 8, "bold"), cursor="fleur")
        self.q_level.pack(side="left")
        self.q_close = FlatButton(top, "✕", self.snooze, t, kind="ghost", font=(FONT_UI, 9), padx=5, pady=1)
        self.q_close.pack(side="right")
        Tooltip(self.q_close, "Not now (snooze 5 min)")
        self.q_dict = FlatButton(top, "↗", self.open_dictionary, t, kind="ghost", font=(FONT_UI, 9), padx=5, pady=1)
        self.q_dict.pack(side="right")
        Tooltip(self.q_dict, "Look up in MDBG dictionary")
        # No emoji here: Tk on X11 can crash drawing colour-emoji glyphs.
        self.q_speak = FlatButton(top, "♪", self.speak, t, kind="ghost", font=(FONT_UI, 9), padx=5, pady=1)
        self.q_speak.pack(side="right")
        Tooltip(self.q_speak, "Pronounce (needs speech-dispatcher + espeak-ng)")

        self.q_chars = tk.Frame(self.quiz, bg=t["bg"], cursor="fleur")
        self.q_chars.pack(pady=(2, 0))
        self.q_pinyin = tk.Frame(self.quiz, bg=t["bg"])
        self.q_pinyin.pack()
        self.q_verdict = tk.Label(self.quiz, text="", bg=t["bg"], fg=t["good"], font=(FONT_UI, 10, "bold"))
        self.q_meaning = tk.Label(self.quiz, text="", bg=t["bg"], fg=t["fg"], font=(FONT_UI, 10),
                                  wraplength=self.S(300), justify="center")

        self.q_entry_wrap = tk.Frame(self.quiz, bg=t["border"])
        self.q_entry = tk.Entry(self.q_entry_wrap, bg=t["entry"], fg=t["fg"], insertbackground=t["fg"],
                                relief="flat", font=(FONT_UI, 11), justify="center")
        self.q_entry.pack(fill="x", padx=1, pady=1, ipady=5)
        self.q_entry.bind("<Return>", lambda e: (self.on_enter(), "break")[1])
        self.q_entry.bind("<Escape>", lambda e: (self.snooze(), "break")[1])
        # "break": Tk's Entry binds Ctrl+H to backspace on X11.
        self.q_entry.bind("<Control-h>", lambda e: (self.reveal_pinyin(), "break")[1])

        self.q_buttons = tk.Frame(self.quiz, bg=t["bg"])
        self.q_foot = tk.Label(self.quiz, text="", bg=t["bg"], fg=t["faint"], font=(FONT_UI, 8))

        # drag + context menu on everything that isn't a button
        for w in (self.idle, self.badge, txt, self.idle_main, self.idle_sub, self.mini, self.mini_lbl,
                  self.mini_time, self.quiz, top, self.q_level, self.q_chars, self.q_pinyin, self.q_foot):
            w.bind("<ButtonPress-1>", self._drag_start)
            w.bind("<B1-Motion>", self._drag_move)
            w.bind("<ButtonRelease-1>", self._drag_end)
            w.bind("<Button-3>", self.popup_menu)
        for w in (self.mini, self.mini_lbl, self.mini_time):
            w.bind("<Double-Button-1>", lambda e: self.toggle_mini())

        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_command(label="Quiz me now", command=self.quiz_now)
        self.menu.add_command(label="Reset timer", command=self.reset_timer)
        self.menu.add_separator()
        self.menu.add_command(label="Pause 1 hour", command=lambda: self.pause(3600))
        self.menu.add_command(label="Pause until tomorrow", command=self.pause_tomorrow)
        self.menu.add_command(label="Resume", command=lambda: self.pause(0))
        self.menu.add_separator()
        self.menu.add_command(label="Toggle mini badge", command=self.toggle_mini)
        self.menu.add_command(label="Settings & stats…", command=self.open_settings)
        self.menu.add_separator()
        self.menu.add_command(label="Quit", command=self.quit)

        self.render()

    def apply_window_attrs(self):
        quizzing = self.state != "idle"
        self.root.attributes("-topmost", bool(self.settings["always_on_top"] or quizzing))
        self.root.attributes("-alpha", 1.0 if quizzing else float(self.settings["idle_opacity"]))

    # ------------------------------------------------------------ rendering
    def render(self):
        t = self.t
        for f in (self.idle, self.mini, self.quiz):
            f.pack_forget()
        if self.state == "idle":
            self.auto_popup = False
            (self.mini if self.settings["mini"] else self.idle).pack(fill="both", expand=True)
            self.update_idle_text()
        else:
            self.quiz.pack(fill="both", expand=True)
            self.render_card()
        self.apply_window_attrs()
        self.place_window()

    def render_card(self):
        t, w = self.t, self.card
        kind = self.card_kind
        left = f" · {self.cards_left} more" if self.cards_left > 0 else ""
        self.q_level.config(text=f"HSK {w['l']} · {kind}{left}")

        revealed = self.state in ("right", "wrong")
        colored = revealed and self.settings["tone_colors"]
        tones = [self._tone(x) for x in w["n"].split()]

        # characters
        for c in self.q_chars.winfo_children():
            c.destroy()
        variants = self.chars_for(w)
        n = len(variants[0][0])
        size = {1: 54, 2: 46, 3: 38}.get(n, 30)
        if len(variants) > 1:
            size = int(size * 0.72)
        for vi, (text, font) in enumerate(variants):
            if vi:
                tk.Label(self.q_chars, text="·", bg=t["bg"], fg=t["faint"], font=(FONT_UI, 14)).pack(side="left", padx=6)
            for ci, ch in enumerate(text):
                fg = t["tones"][tones[ci] - 1] if colored and ci < len(tones) else t["fg"]
                lbl = tk.Label(self.q_chars, text=ch, bg=t["bg"], fg=fg, font=(font, size))
                lbl.pack(side="left")
                lbl.bind("<ButtonPress-1>", self._drag_start)
                lbl.bind("<B1-Motion>", self._drag_move)
                lbl.bind("<ButtonRelease-1>", self._drag_end)

        # pinyin
        for c in self.q_pinyin.winfo_children():
            c.destroy()
        show_py = revealed or self.settings["pinyin"] == "show" or self.pinyin_revealed
        if show_py:
            for si, syl in enumerate(w["p"].split()):
                fg = t["tones"][tones[si] - 1] if colored and si < len(tones) else t["sub"]
                tk.Label(self.q_pinyin, text=syl, bg=t["bg"], fg=fg, font=(FONT_UI, 12)).pack(side="left", padx=1)
        else:
            FlatButton(self.q_pinyin, "show pinyin  (Ctrl+H)", self.reveal_pinyin, t, kind="ghost",
                       font=(FONT_UI, 8), pady=1).pack()

        # verdict / meaning / entry / buttons
        for wdg in (self.q_verdict, self.q_meaning, self.q_entry_wrap, self.q_buttons, self.q_foot):
            wdg.pack_forget()
        for c in self.q_buttons.winfo_children():
            c.destroy()

        if self.state == "ask":
            if self.ask_note:
                self.q_verdict.config(text=self.ask_note, fg=t["good"])
                self.q_verdict.pack(pady=(8, 0))
            self.q_entry_wrap.pack(fill="x", padx=16, pady=(10, 6))
            self.q_entry.config(state="normal")
            self.q_entry.delete(0, "end")
            self._placeholder("English meaning… (Enter)")
            FlatButton(self.q_buttons, "Check", self.on_enter, t, kind="primary").pack(side="left", padx=3)
            FlatButton(self.q_buttons, "Don't know", self.dont_know, t).pack(side="left", padx=3)
            self.q_buttons.pack(pady=(2, 4))
            self.q_foot.config(text="Click the card to answer   ·   ✕ = later" if self.auto_popup
                               else "Esc = later   ·   several guesses: use commas")
            self.q_foot.pack(pady=(0, 8))
            self.root.after(60, self._focus_entry)
        else:
            ok = self.state == "right"
            if ok:
                msg = "✓  Correct!"
            elif self.answer:
                msg = f"✗  Not quite — you wrote “{self.answer}”"
            else:
                msg = "The answer is:"
            self.q_verdict.config(text=msg, fg=t["good"] if ok else t["bad"])
            self.q_verdict.pack(pady=(8, 2))
            meanings = display_meanings(w["m"])
            text = "\n".join("• " + m for m in meanings[:4])
            self.q_meaning.config(text=text, justify="left" if len(meanings) > 1 else "center")
            self.q_meaning.pack(padx=16, pady=(0, 6))
            last = self.cards_left <= 0
            if ok:
                FlatButton(self.q_buttons, "Done ↵" if last else "Next ↵", self.finish_card, t,
                           kind="primary").pack(side="left", padx=3)
                if last:
                    FlatButton(self.q_buttons, "One more", self.one_more, t).pack(side="left", padx=3)
                b = FlatButton(self.q_buttons, "I guessed", self.mark_wrong, t, kind="ghost")
                b.pack(side="left", padx=3)
                Tooltip(b, "Count this as a miss so it comes back sooner")
            else:
                if self.settings["retype_on_miss"]:
                    self.q_entry_wrap.pack(fill="x", padx=16, pady=(4, 6))
                    self.q_entry.delete(0, "end")
                    self._placeholder("Type the meaning to lock it in")
                    self.root.after(60, self._focus_entry)
                FlatButton(self.q_buttons, ("Next ↵" if not last else "Got it ↵")
                           if not self.settings["retype_on_miss"] else "Skip",
                           self.finish_card, t, kind="primary" if not self.settings["retype_on_miss"] else "normal"
                           ).pack(side="left", padx=3)
                if self.answer:
                    b = FlatButton(self.q_buttons, "I was right", self.mark_right, t, kind="ghost")
                    b.pack(side="left", padx=3)
                    Tooltip(b, "Override: my answer means the same thing")
            self.q_buttons.pack(pady=(2, 4))
            st = self.progress["words"].get(w["key"], {})
            nxt = st.get("due", 0) - time.time()
            self.q_foot.config(text=f"Next review of this word in {self._fmt_dur(nxt)}   ·   "
                                    f"seen {st.get('seen', 0)}×, missed {st.get('wrong', 0)}×")
            self.q_foot.pack(pady=(0, 8))
            if not self.settings["retype_on_miss"] or ok:
                if not self.auto_popup:
                    self.root.focus_force()
                self.root.bind("<Return>", lambda e: self.finish_card() if self.state in ("right", "wrong")
                               and not (self.settings["retype_on_miss"] and self.state == "wrong") else None)

    def _placeholder(self, text):
        e, t = self.q_entry, self.t
        e.delete(0, "end")
        e.insert(0, text)
        e.config(fg=t["faint"])
        e._ph = True

        def clear(_ev=None):
            if getattr(e, "_ph", False):
                e.delete(0, "end")
                e.config(fg=t["fg"])
                e._ph = False
        e.bind("<FocusIn>", clear)
        e.bind("<Key>", lambda ev: clear() if getattr(e, "_ph", False) and ev.keysym not in ("Return", "Escape") else None)

    def _entry_text(self):
        e = self.q_entry
        return "" if getattr(e, "_ph", False) else e.get().strip()

    def _focus_entry(self):
        try:
            if self.auto_popup and self.root.focus_displayof() is None:
                return  # timed pop-up: leave focus where you're working until you click the card
            self.root.focus_force()
            self.q_entry.focus_set()
        except tk.TclError:
            pass

    def _on_focus_in(self, _e=None):
        """You clicked a timed pop-up (the window manager gave it focus): now focus the answer box."""
        if self.auto_popup:
            self.auto_popup = False
            if self.state == "ask":
                self.root.after(1, self.render_card)  # swaps the footer hint and focuses the answer box

    @staticmethod
    def _tone(syl):
        m = re.search(r"([1-5])$", syl)
        return int(m.group(1)) if m else 5

    @staticmethod
    def _fmt_dur(sec):
        sec = max(0, int(sec))
        if sec < 3600:
            return f"{max(1, sec // 60)} min"
        if sec < 86400:
            return f"{sec // 3600} h"
        return f"{sec // 86400} days"

    def update_idle_text(self):
        now = time.time()
        d = self.day()
        if self.paused_until > now:
            main = "Paused"
            short = "zz"
            sub = "until " + datetime.datetime.fromtimestamp(self.paused_until).strftime("%a %H:%M")
        else:
            rem = max(0, int(self.next_at - now))
            mm, ss = divmod(rem, 60)
            main = f"Next character in {mm}:{ss:02d}"
            short = f"{mm}m" if mm else f"{ss}s"
            if self.status_note:
                main = self.status_note
            acc = f" · {round(100 * d['ok'] / d['n'])}%" if d["n"] else ""
            sub = f"Today: {d['n']} reviewed{acc} · streak {self.day_streak()} day{'s' if self.day_streak() != 1 else ''}"
        self.idle_main.config(text=main)
        self.idle_sub.config(text=sub)
        self.mini_time.config(text=short)

    # ------------------------------------------------------------ window placement & drag
    def place_window(self):
        self.root.update_idletasks()
        w = self.S(340) if self.state != "idle" else (max(self.S(310), self.outer.winfo_reqwidth() + 2) if not self.settings["mini"] else self.outer.winfo_reqwidth() + 2)
        h = self.outer.winfo_reqheight() + 2
        anchor = self.settings.get("anchor")
        # Stay on the monitor the widget was dragged to; default to the primary monitor.
        l, tp, r, b = work_area(self.root, (anchor[0] - w // 2, anchor[1] - h // 2) if anchor else None)
        if not anchor:
            anchor = [r - self.S(20), b - self.S(20)]
        x = int(anchor[0] - w)
        y = int(anchor[1] - h)
        x = min(max(x, l), r - w)
        y = min(max(y, tp), b - h)
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def _drag_start(self, e):
        self.drag = (e.x_root, e.y_root, self.root.winfo_x(), self.root.winfo_y(), False)

    def _drag_move(self, e):
        if not self.drag:
            return
        sx, sy, wx, wy, _ = self.drag
        dx, dy = e.x_root - sx, e.y_root - sy
        if abs(dx) + abs(dy) > 3:
            self.drag = (sx, sy, wx, wy, True)
            self.root.geometry(f"+{wx + dx}+{wy + dy}")

    def _drag_end(self, e):
        if self.drag and self.drag[4]:
            self.settings["anchor"] = [self.root.winfo_x() + self.root.winfo_width(),
                                       self.root.winfo_y() + self.root.winfo_height()]
            self.save_settings()
        self.drag = None

    def popup_menu(self, e):
        try:
            self.menu.tk_popup(e.x_root, e.y_root)
        finally:
            self.menu.grab_release()

    # ------------------------------------------------------------ scheduling
    def tick(self):
        now = time.time()
        self.status_note = ""
        if self.state == "idle" and self.paused_until <= now and now >= self.next_at:
            if in_quiet_hours(self.settings):
                self.status_note = "Quiet hours"
                self.next_at = now + 60
            elif self.settings["skip_fullscreen"] and foreground_is_fullscreen():
                self.status_note = "Waiting — full-screen app"
                self.next_at = now + 60
            else:
                self.start_round(auto=True)
        if self.state == "idle":
            self.update_idle_text()
        self.root.after(1000, self.tick)

    def reset_timer(self):
        self.next_at = time.time() + self.settings["interval_min"] * 60
        self.update_idle_text()

    def pause(self, seconds):
        self.paused_until = time.time() + seconds if seconds else 0
        if not seconds:
            self.reset_timer()
        self.update_idle_text()

    def pause_tomorrow(self):
        start = parse_hhmm(self.settings["quiet_to"]) or 8 * 60
        tmr = datetime.datetime.combine(datetime.date.today() + datetime.timedelta(days=1),
                                        datetime.time(start // 60, start % 60))
        self.paused_until = tmr.timestamp()
        self.update_idle_text()

    def quiz_now(self):
        if self.state == "idle":
            self.paused_until = 0
            self.start_round()

    def start_round(self, auto=False):
        self.auto_popup = auto
        self.hovering = False  # a stale flag would hold the timer forever; mapping under the pointer sends Enter
        self.cards_left = max(1, int(self.settings["cards_per_round"]))
        self.next_card(alert=True)

    def next_card(self, alert=False):
        self.cards_left -= 1
        self.card = self.pick_word()
        self.last_keys = (self.last_keys + [self.card["key"]])[-8:]
        rec = self.progress["words"].get(self.card["key"])
        self.card_kind = "New word" if not rec else ("Learning" if rec["box"] < MASTERED_BOX else "Review")
        self.state = "ask"
        self.answer = ""
        self.hint_used = False
        self.pinyin_revealed = False
        self.ask_note = ""
        self.snapshot = None
        self.root.unbind("<Return>")
        self.render()
        self.root.deiconify()
        self.root.lift()
        if alert and self.settings["sound"]:
            play_alert(self.root)

    def pick_word(self):
        while self.queue:
            k = self.queue.pop(0)
            if k in self.by_key:
                return self.by_key[k]
        pool = self.active_words()
        prog = self.progress["words"]
        now = time.time()
        recent = set(self.last_keys[-5:])
        cand = [w for w in pool if w["key"] not in recent] or pool
        due = [w for w in cand if w["key"] in prog and prog[w["key"]]["due"] <= now]
        unseen = [w for w in cand if w["key"] not in prog]
        can_new = unseen and self.day()["new"] < int(self.settings["new_per_day"])
        # Always pick at random: the word list is sorted by level then frequency, and words learnt in
        # that order fall due in that order, so taking the first/soonest word walks the list in sequence.
        if due and (not can_new or random.random() < 0.7):
            return random.choice(due)
        if can_new:
            return random.choice(unseen)
        if due:
            return random.choice(due)
        seen = [w for w in cand if w["key"] in prog]
        if seen:  # nothing due and new-word quota used: review one of the sooner-due words early
            seen.sort(key=lambda w: prog[w["key"]]["due"])
            return random.choice(seen[:20])
        return random.choice(cand)

    # ------------------------------------------------------------ answering
    def on_enter(self):
        if self.state == "ask":
            ans = self._entry_text()
            if not ans:
                return
            ok = check_answer(ans, self.card["m"])
            if not ok and is_pinyin_answer(ans, self.card["p"]):
                # Typed the pinyin instead of the meaning: don't count it, just ask for the meaning.
                self.pinyin_revealed = True
                self.ask_note = "✓  Right pinyin! Now type the English meaning"
                self.render_card()
                self.place_window()
                return
            self.answer = ans
            self.grade(ok)
            self.state = "right" if ok else "wrong"
            self.after_reveal()
        elif self.state == "wrong" and self.settings["retype_on_miss"]:
            ans = self._entry_text()
            if ans and check_answer(ans, self.card["m"]):
                self.finish_card()
            else:
                self.q_entry_wrap.config(bg=self.t["bad"])
                self.root.after(500, lambda: self.q_entry_wrap.config(bg=self.t["border"]))

    def dont_know(self):
        if self.state != "ask":
            return
        self.answer = ""
        self.grade(False)
        self.state = "wrong"
        self.after_reveal()

    def after_reveal(self):
        self.render()
        if self.settings["speak"]:
            self.speak()
        self._start_auto()

    def _start_auto(self):
        """Count down to closing a correct answer; held while the pointer is over the card."""
        self._cancel_auto()
        secs = int(self.settings["auto_close_correct"])
        if self.state != "right" or secs <= 0 or self.hovering:
            return
        card = self.card
        self.auto_job = self.root.after(secs * 1000,
                                        lambda: self.finish_card() if self.card is card and self.state == "right" else None)

    # The toplevel's Enter/Leave bindings fire for every widget in it. Moving between two of them sends a
    # Leave and an Enter back to back, so only a Leave with no Enter right after it means the pointer left.
    def _on_pointer_enter(self, _e=None):
        self.hovering = True
        self._cancel_auto()

    def _on_pointer_leave(self, _e=None):
        self.hovering = False
        self.root.after(80, self._resume_auto)

    def _resume_auto(self):
        if not self.hovering and not self.auto_job:
            self._start_auto()  # full time again once the pointer leaves

    def grade(self, ok, record_snapshot=True):
        key = self.card["key"]
        words = self.progress["words"]
        day = self.day()
        if record_snapshot:
            self.snapshot = (json.loads(json.dumps(words.get(key))), dict(day))
        now = time.time()
        rec = words.get(key)
        is_new = rec is None
        if is_new:
            rec = {"box": 0, "due": now, "seen": 0, "right": 0, "wrong": 0, "first": now}
            day["new"] += 1
        rec["seen"] += 1
        rec["last"] = now
        day["n"] += 1
        if ok:
            rec["right"] += 1
            day["ok"] += 1
            if is_new and not self.hint_used:
                rec["box"] = 2          # already knew it
            else:
                rec["box"] = min(rec["box"] + 1, len(BOX_INTERVALS) - 1)
        else:
            rec["wrong"] += 1
            rec["box"] = 0
        jitter = random.uniform(0.9, 1.1) if rec["box"] > 0 else 1.0
        rec["due"] = now + BOX_INTERVALS[rec["box"]] * jitter
        words[key] = rec
        self.save_progress()

    def _undo_grade(self):
        if not self.snapshot:
            return
        rec, day = self.snapshot
        key = self.card["key"]
        if rec is None:
            self.progress["words"].pop(key, None)
        else:
            self.progress["words"][key] = rec
        self.progress["days"][today_str()] = day

    def mark_right(self):
        self._cancel_auto()
        self._undo_grade()
        self.grade(True, record_snapshot=False)
        self.state = "right"
        self.render()

    def mark_wrong(self):
        self._cancel_auto()
        self._undo_grade()
        self.grade(False, record_snapshot=False)
        self.state = "wrong"
        self.render()

    def _cancel_auto(self):
        if self.auto_job:
            self.root.after_cancel(self.auto_job)
            self.auto_job = None

    def finish_card(self):
        self._cancel_auto()
        self.root.unbind("<Return>")
        if self.cards_left > 0:
            self.next_card()
            return
        self.end_round()

    def one_more(self):
        self._cancel_auto()
        self.cards_left = 1
        self.next_card()

    def end_round(self):
        self.state = "idle"
        self.card = None
        self.next_at = time.time() + self.settings["interval_min"] * 60
        self.render()

    def snooze(self):
        """Close the card without grading; ask again in 5 minutes."""
        if self.state == "ask":
            self._cancel_auto()
            self.state = "idle"
            self.card = None
            self.next_at = time.time() + 5 * 60
            self.render()
        elif self.state in ("right", "wrong"):
            self.finish_card()

    def reveal_pinyin(self):
        if self.state == "ask" and not self.pinyin_revealed:
            self.pinyin_revealed = True
            if self.settings["pinyin"] == "hint":
                self.hint_used = True
            typed = self._entry_text()
            self.render_card()
            if typed:
                self.q_entry.delete(0, "end")
                self.q_entry.config(fg=self.t["fg"])
                self.q_entry._ph = False
                self.q_entry.insert(0, typed)
            self.place_window()

    def speak(self):
        if not self.card:
            return
        if self.tts_available is False:
            messagebox.showinfo(APP_NAME, "No Mandarin text-to-speech voice was found.\n\n"
                                "Install one with:\n  sudo apt install speech-dispatcher espeak-ng\n\n"
                                "Then restart the widget.", parent=self.root)
            return
        if self.tts_cmd:
            _spawn(self.tts_cmd + [self.card["s"]])

    def open_dictionary(self):
        if self.card:
            webbrowser.open("https://www.mdbg.net/chinese/dictionary?page=worddict&wdrst=0&wdqb="
                            + urllib.parse.quote(self.card["s"]))

    def toggle_mini(self):
        self.settings["mini"] = not self.settings["mini"]
        self.save_settings()
        self.render()

    def day_streak(self):
        days = self.progress["days"]
        d = datetime.date.today()
        if not days.get(d.isoformat(), {}).get("n"):
            d -= datetime.timedelta(days=1)
        n = 0
        while days.get(d.isoformat(), {}).get("n"):
            n += 1
            d -= datetime.timedelta(days=1)
        return n

    def quit(self):
        self.save_settings()
        self.save_progress()
        self.root.destroy()

    # ------------------------------------------------------------ settings / stats window
    def open_settings(self):
        if self.settings_win and self.settings_win.winfo_exists():
            self.settings_win.deiconify()
            self.settings_win.lift()
            self.settings_win.focus_force()
            return
        SettingsWindow(self)


class SettingsWindow:
    def __init__(self, app):
        self.app = app
        s = app.settings
        self.win = win = tk.Toplevel(app.root)
        app.settings_win = win
        win.title("Hanzi Widget — Settings & stats")
        win.attributes("-topmost", True)
        win.resizable(False, True)
        win.protocol("WM_DELETE_WINDOW", self.close)
        style = ttk.Style(win)
        if "clam" in style.theme_names():
            style.theme_use("clam")  # the X11 "default" ttk theme looks dated
        style.configure("Head.TLabel", font=(FONT_UI, 10, "bold"))

        nb = ttk.Notebook(win)
        nb.pack(fill="both", expand=True, padx=8, pady=8)
        f = ttk.Frame(nb, padding=12)
        nb.add(f, text="Settings")
        stats = ttk.Frame(nb, padding=12)
        nb.add(stats, text="Progress")
        trouble = ttk.Frame(nb, padding=12)
        nb.add(trouble, text="Trouble words")

        # ---- settings tab
        row = 0

        def head(text):
            nonlocal row
            ttk.Label(f, text=text, style="Head.TLabel").grid(row=row, column=0, columnspan=4, sticky="w", pady=(10 if row else 0, 4))
            row += 1

        head("Word lists")
        counts = {l: sum(1 for w in app.words if w["l"] == l) for l in range(1, 6)}
        self.lv = {}
        lf = ttk.Frame(f)
        lf.grid(row=row, column=0, columnspan=4, sticky="w")
        for l in range(1, 6):
            v = tk.BooleanVar(value=l in s["levels"])
            self.lv[l] = v
            ttk.Checkbutton(lf, text=f"HSK {l} ({counts[l]})", variable=v).pack(side="left", padx=(0, 10))
        row += 1

        def labeled(text, widget_fn):
            nonlocal row
            ttk.Label(f, text=text).grid(row=row, column=0, sticky="w", pady=2)
            w = widget_fn(f)
            w.grid(row=row, column=1, columnspan=3, sticky="w", pady=2)
            row += 1
            return w

        self.v_script = tk.StringVar(value=s["script"])
        labeled("Characters", lambda p: ttk.Combobox(p, textvariable=self.v_script, state="readonly", width=24,
                                                     values=["simplified", "traditional", "both"]))
        self.v_newday = tk.IntVar(value=s["new_per_day"])
        labeled("New words per day", lambda p: ttk.Spinbox(p, from_=0, to=200, textvariable=self.v_newday, width=6))

        head("Timing")
        self.v_interval = tk.IntVar(value=s["interval_min"])
        labeled("Quiz every (minutes)", lambda p: ttk.Spinbox(p, from_=1, to=480, textvariable=self.v_interval, width=6))
        self.v_cards = tk.IntVar(value=s["cards_per_round"])
        labeled("Characters per popup", lambda p: ttk.Spinbox(p, from_=1, to=20, textvariable=self.v_cards, width=6))
        self.v_auto = tk.IntVar(value=s["auto_close_correct"])
        labeled("Keep correct answer up (sec, 0 = until clicked)",
                lambda p: ttk.Spinbox(p, from_=0, to=120, textvariable=self.v_auto, width=6))
        self.v_quiet = tk.BooleanVar(value=s["quiet_enabled"])
        qf = labeled("Quiet hours", lambda p: ttk.Frame(p))
        ttk.Checkbutton(qf, text="on, from", variable=self.v_quiet).pack(side="left")
        self.v_qfrom = tk.StringVar(value=s["quiet_from"])
        self.v_qto = tk.StringVar(value=s["quiet_to"])
        ttk.Entry(qf, textvariable=self.v_qfrom, width=6).pack(side="left", padx=4)
        ttk.Label(qf, text="to").pack(side="left")
        ttk.Entry(qf, textvariable=self.v_qto, width=6).pack(side="left", padx=4)
        self.v_full = tk.BooleanVar(value=s["skip_fullscreen"])
        labeled("", lambda p: ttk.Checkbutton(p, text="Don't pop up over full-screen apps (games, videos, slides)", variable=self.v_full))

        head("Learning aids")
        self.v_pinyin = tk.StringVar(value=s["pinyin"])
        labeled("Pinyin while asking", lambda p: ttk.Combobox(p, textvariable=self.v_pinyin, state="readonly", width=24,
                                                              values=["hint", "show"]))
        self.v_tones = tk.BooleanVar(value=s["tone_colors"])
        labeled("", lambda p: ttk.Checkbutton(p, text="Colour characters & pinyin by tone after answering", variable=self.v_tones))
        self.v_retype = tk.BooleanVar(value=s["retype_on_miss"])
        labeled("", lambda p: ttk.Checkbutton(p, text="After a miss, retype the meaning to continue", variable=self.v_retype))
        self.v_speak = tk.BooleanVar(value=s["speak"])
        labeled("", lambda p: ttk.Checkbutton(p, text="Pronounce the word after answering (needs speech-dispatcher + espeak-ng)", variable=self.v_speak))

        head("Look & behaviour")
        self.v_theme = tk.StringVar(value=s["theme"])
        labeled("Theme", lambda p: ttk.Combobox(p, textvariable=self.v_theme, state="readonly", width=24,
                                                values=["dark", "light"]))
        self.v_opacity = tk.DoubleVar(value=s["idle_opacity"])
        labeled("Idle opacity", lambda p: ttk.Scale(p, from_=0.3, to=1.0, variable=self.v_opacity, length=180))
        self.v_top = tk.BooleanVar(value=s["always_on_top"])
        labeled("", lambda p: ttk.Checkbutton(p, text="Keep widget on top of other windows", variable=self.v_top))
        self.v_sound = tk.BooleanVar(value=s["sound"])
        labeled("", lambda p: ttk.Checkbutton(p, text="Play a sound when a character pops up", variable=self.v_sound))
        self.v_startup = tk.BooleanVar(value=startup_enabled())
        labeled("", lambda p: ttk.Checkbutton(p, text="Start automatically when I log in", variable=self.v_startup))

        bf = ttk.Frame(f)
        bf.grid(row=row, column=0, columnspan=4, sticky="ew", pady=(14, 0))
        ttk.Button(bf, text="Reset progress…", command=self.reset_progress).pack(side="left")
        ttk.Button(bf, text="Save", command=self.save).pack(side="right")
        ttk.Button(bf, text="Close", command=self.close).pack(side="right", padx=6)

        self.build_stats(stats)
        self.build_trouble(trouble)
        win.update_idletasks()
        win.geometry(f"+{max(0, app.root.winfo_x() - win.winfo_reqwidth() - 10)}+{max(0, app.root.winfo_y() - 300)}")

    def build_stats(self, f):
        app = self.app
        prog = app.progress["words"]
        days = app.progress["days"]
        d = app.day()
        tot_n = sum(x.get("n", 0) for x in days.values())
        tot_ok = sum(x.get("ok", 0) for x in days.values())
        ttk.Label(f, text="Overview", style="Head.TLabel").pack(anchor="w")
        lines = [
            f"Today: {d['n']} reviewed, {d['ok']} correct, {d['new']} new words",
            f"Day streak: {app.day_streak()}",
            f"All time: {tot_n} reviews, accuracy {round(100 * tot_ok / tot_n) if tot_n else 0}%",
            f"Words due now: {sum(1 for k, r in prog.items() if r['due'] <= time.time() and app.by_key.get(k, {}).get('l') in app.settings['levels'])}",
        ]
        for ln in lines:
            ttk.Label(f, text=ln).pack(anchor="w")
        ttk.Label(f, text="By level  (seen · mastered = reviewed correctly over ≥1 week)", style="Head.TLabel").pack(anchor="w", pady=(12, 4))
        for l in range(1, 6):
            words = [w for w in app.words if w["l"] == l]
            seen = sum(1 for w in words if w["key"] in prog)
            mast = sum(1 for w in words if prog.get(w["key"], {}).get("box", 0) >= MASTERED_BOX)
            row = ttk.Frame(f)
            row.pack(fill="x", pady=2)
            ttk.Label(row, text=f"HSK {l}", width=7).pack(side="left")
            pb = ttk.Progressbar(row, maximum=len(words), value=seen, length=200)
            pb.pack(side="left")
            ttk.Label(row, text=f"  {seen}/{len(words)} seen · {mast} mastered").pack(side="left")
        ttk.Label(f, text="Last 7 days", style="Head.TLabel").pack(anchor="w", pady=(12, 4))
        for i in range(6, -1, -1):
            dd = (datetime.date.today() - datetime.timedelta(days=i))
            x = days.get(dd.isoformat(), {"n": 0, "ok": 0})
            bar = "█" * min(40, x["n"])
            ttk.Label(f, text=f"{dd.strftime('%a %d')}  {bar} {x['n']}", font=(FONT_MONO, 9)).pack(anchor="w")

    def build_trouble(self, f):
        app = self.app
        prog = app.progress["words"]
        rows = [(app.by_key[k], r) for k, r in prog.items() if k in app.by_key and r.get("wrong", 0) > 0]
        rows.sort(key=lambda x: (-x[1]["wrong"], x[1]["right"]))
        ttk.Label(f, text="Words you've missed most (double-click to look up)").pack(anchor="w", pady=(0, 6))
        cols = ("word", "pinyin", "meaning", "missed", "right")
        tv = ttk.Treeview(f, columns=cols, show="headings", height=16)
        for c, wd in zip(cols, (70, 90, 260, 55, 50)):
            tv.heading(c, text=c.title())
            tv.column(c, width=wd, anchor="w" if c in ("word", "pinyin", "meaning") else "center")
        for w, r in rows[:200]:
            tv.insert("", "end", values=(w["s"], w["p"], display_meanings(w["m"])[0][:60], r["wrong"], r["right"]))
        tv.pack(fill="both", expand=True)

        def lookup(_e):
            sel = tv.selection()
            if sel:
                word = tv.item(sel[0])["values"][0]
                webbrowser.open("https://www.mdbg.net/chinese/dictionary?page=worddict&wdrst=0&wdqb=" + urllib.parse.quote(str(word)))
        tv.bind("<Double-1>", lookup)

        def drill():
            if app.state != "idle" or not rows:
                return
            # make the top trouble words due right now, then start a round
            app.queue = [w["key"] for w, r in rows[:10]]
            app.paused_until = 0
            app.cards_left = min(10, len(rows))
            app.next_card(alert=False)
            self.close()
        ttk.Button(f, text="Drill these now (up to 10)", command=drill).pack(anchor="e", pady=(8, 0))
        if not rows:
            ttk.Label(f, text="Nothing yet — misses will show up here.").pack(anchor="w")

    def save(self):
        app, s = self.app, self.app.settings
        levels = [l for l, v in self.lv.items() if v.get()]
        if not levels:
            messagebox.showwarning(APP_NAME, "Pick at least one HSK level.", parent=self.win)
            return
        try:
            interval = max(1, int(self.v_interval.get()))
            cards = max(1, int(self.v_cards.get()))
            newday = max(0, int(self.v_newday.get()))
            auto = max(0, int(self.v_auto.get()))
        except (tk.TclError, ValueError):
            messagebox.showwarning(APP_NAME, "Please enter whole numbers.", parent=self.win)
            return
        for v in (self.v_qfrom.get(), self.v_qto.get()):
            if parse_hhmm(v) is None:
                messagebox.showwarning(APP_NAME, "Quiet hours must look like 22:00", parent=self.win)
                return
        old_interval, old_theme = s["interval_min"], s["theme"]
        s.update(levels=levels, interval_min=interval, cards_per_round=cards, new_per_day=newday,
                 auto_close_correct=auto, script=self.v_script.get(),
                 quiet_enabled=self.v_quiet.get(), quiet_from=self.v_qfrom.get().strip(),
                 quiet_to=self.v_qto.get().strip(), skip_fullscreen=self.v_full.get(),
                 pinyin=self.v_pinyin.get(), tone_colors=self.v_tones.get(), retype_on_miss=self.v_retype.get(),
                 speak=self.v_speak.get(), theme=self.v_theme.get(), idle_opacity=round(self.v_opacity.get(), 2),
                 always_on_top=self.v_top.get(), sound=self.v_sound.get())
        try:
            if self.v_startup.get() != startup_enabled():
                set_startup(self.v_startup.get())
        except OSError as e:
            messagebox.showwarning(APP_NAME, f"Couldn't change startup setting: {e}", parent=self.win)
        app.save_settings()
        if interval != old_interval and app.state == "idle":
            app.reset_timer()
        if s["theme"] != old_theme:
            app.build_ui()
        else:
            app.render()
        self.close()

    def reset_progress(self):
        if messagebox.askyesno(APP_NAME, "Erase all learning progress and stats? This can't be undone.",
                               parent=self.win):
            self.app.progress = {"words": {}, "days": {}}
            self.app.save_progress()
            self.close()
            self.app.render()

    def close(self):
        self.app.settings_win = None
        self.win.destroy()


def main():
    if "--install" in sys.argv:
        write_desktop_file(LAUNCHER_FILE)
        print(f"App-menu launcher written to {LAUNCHER_FILE}")
        return
    try:
        lock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        lock.bind(("127.0.0.1", SINGLE_INSTANCE_PORT))
        lock.listen(1)
    except OSError:
        r = tk.Tk()
        r.withdraw()
        messagebox.showinfo(APP_NAME, "Hanzi Widget is already running (look near the bottom-right of your screen).")
        return
    root = tk.Tk()
    pick_fonts(root)
    app = HanziWidget(root)
    if "--quiz" in sys.argv:
        root.after(800, app.quiz_now)
    root.mainloop()
    lock.close()


if __name__ == "__main__":
    main()
