"""The pop-up card window and the timer that drives it. Cards come from, and are graded through, Anki's scheduler."""
import datetime
import os
import random
import re
import shutil
import subprocess
import sys
import time
import urllib.parse

from anki.cards import Card
from anki.scheduler.v3 import CardAnswer
from aqt import mw
from aqt.operations.scheduling import answer_card
from aqt.qt import (QApplication, QDesktopServices, QEvent, QGuiApplication, QHBoxLayout, QKeySequence,
                    QLabel, QLineEdit, QPoint, QPushButton, QShortcut, QTimer, QUrl, QVBoxLayout, QWidget, Qt)
from aqt.sound import av_player
from aqt.theme import theme_manager
from aqt.utils import tooltip

from .checking import (check_answer, display_meanings, is_pinyin_answer, meanings_of, split_pinyin,
                       strip_html, tone_of)

THEMES = {
    "dark": dict(bg="#1d1e23", panel="#25272d", fg="#ececee", sub="#9c9ea7", faint="#5f626b",
                 accent="#e2553f", good="#3fbf7f", bad="#ec5b52", border="#383a42", entry="#2e3037",
                 hover="#33363e", tones=["#ff6b6b", "#5fd38d", "#6aa8ff", "#c68cff", "#a3a6ae"]),
    "light": dict(bg="#fbfaf6", panel="#f1efe9", fg="#1e1f23", sub="#65686f", faint="#a7a9ae",
                  accent="#c4372a", good="#1f8a52", bad="#c8352d", border="#d9d5cc", entry="#ffffff",
                  hover="#e8e5dd", tones=["#d62f2f", "#1f9a4d", "#2a62d4", "#8a3fd1", "#7b7e86"]),
}
CJK_FONTS = ["Noto Sans CJK SC", "Source Han Sans SC", "Microsoft YaHei UI", "PingFang SC", "WenQuanYi Micro Hei"]
QUEUE_NAMES = {0: "New word", 1: "Learning", 2: "Review", 3: "Learning"}


# ------------------------------------------------------------------ platform helpers
def foreground_is_fullscreen():
    """True if another app is full screen (X11/XWayland windows on Linux, any window on Windows)."""
    try:
        if sys.platform.startswith("linux"):
            out = subprocess.run(["xprop", "-root", "_NET_ACTIVE_WINDOW"], capture_output=True, text=True,
                                 timeout=2).stdout
            m = re.search(r"0x[0-9a-fA-F]+", out)
            if not m or int(m.group(0), 16) == 0:
                return False
            state = subprocess.run(["xprop", "-id", m.group(0), "_NET_WM_STATE"], capture_output=True,
                                   text=True, timeout=2).stdout
            return "_NET_WM_STATE_FULLSCREEN" in state
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return False
            buf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, buf, 256)
            if buf.value in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
                return False
            rect = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            mon = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
            return rect.left <= 0 and rect.top <= 0 and rect.right >= mon[0] and rect.bottom >= mon[1]
    except (OSError, subprocess.SubprocessError):
        pass
    return False


def play_alert():
    try:
        if sys.platform.startswith("linux"):
            subprocess.Popen(["canberra-gtk-play", "-i", "message-new-instant"], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
            return
        if sys.platform == "win32":
            import winsound
            winsound.MessageBeep(winsound.MB_ICONASTERISK)
            return
    except OSError:
        pass
    QApplication.beep()


def bring_to_front(widget):
    widget.show()
    widget.raise_()
    widget.activateWindow()
    if sys.platform == "win32":
        # Windows only lets the foreground app hand out focus; a synthetic Alt press lifts that lock.
        try:
            import ctypes
            user32 = ctypes.windll.user32
            user32.keybd_event(0x12, 0, 0, 0)
            user32.keybd_event(0x12, 0, 2, 0)
            user32.SetForegroundWindow(int(widget.winId()))
        except OSError:
            pass


def in_quiet_hours(cfg):
    q = cfg.get("quiet_hours") or {}
    if not q.get("enabled"):
        return False
    try:
        a = [int(x) for x in q["from"].split(":")]
        b = [int(x) for x in q["to"].split(":")]
    except (KeyError, ValueError):
        return False
    a, b = a[0] * 60 + a[1], b[0] * 60 + b[1]
    now = datetime.datetime.now()
    n = now.hour * 60 + now.minute
    return a <= n < b if a < b else (n >= a or n < b)


# ------------------------------------------------------------------ the pop-up window
class PopupWindow(QWidget):
    def __init__(self, controller):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.c = controller
        self.setWindowTitle("Hanzi Pop-up")
        self.drag = None
        self._build()

    # ---- construction
    def _build(self):
        self.setObjectName("popup")
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 12)
        root.setSpacing(4)

        top = QHBoxLayout()
        self.level = QLabel()
        self.level.setObjectName("level")
        top.addWidget(self.level)
        top.addStretch(1)
        self.btn_audio = self._ghost("♪", "Play audio", self.c.play_audio)
        self.btn_dict = self._ghost("↗", "Look up in MDBG", self.c.open_dictionary)
        self.btn_close = self._ghost("✕", "Not now (snooze 5 min)  Esc", self.c.escape)
        for b in (self.btn_audio, self.btn_dict, self.btn_close):
            top.addWidget(b)
        root.addLayout(top)

        self.hanzi = QLabel()
        self.hanzi.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hanzi.setTextFormat(Qt.TextFormat.RichText)
        root.addWidget(self.hanzi)

        self.pinyin = QLabel()
        self.pinyin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pinyin.setTextFormat(Qt.TextFormat.RichText)
        root.addWidget(self.pinyin)
        self.btn_pinyin = self._ghost("show pinyin  (Ctrl+H)", "Counts as a hint", self.c.reveal_pinyin)
        root.addWidget(self.btn_pinyin, alignment=Qt.AlignmentFlag.AlignCenter)

        self.verdict = QLabel()
        self.verdict.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.verdict.setObjectName("verdict")
        self.verdict.setWordWrap(True)
        self.verdict.setTextFormat(Qt.TextFormat.RichText)     # text is escaped with _esc
        root.addWidget(self.verdict)

        self.meaning = QLabel()
        self.meaning.setWordWrap(True)
        self.meaning.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.meaning.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.meaning)

        self.sentence = QLabel()
        self.sentence.setWordWrap(True)
        self.sentence.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sentence.setTextFormat(Qt.TextFormat.RichText)
        self.sentence.setObjectName("sentence")
        root.addWidget(self.sentence)

        self.entry = QLineEdit()
        self.entry.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.entry.setPlaceholderText("English meaning…  (Enter)")
        root.addWidget(self.entry)

        self.buttons = QHBoxLayout()
        self.buttons.setSpacing(6)
        root.addLayout(self.buttons)

        self.foot = QLabel()
        self.foot.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.foot.setObjectName("foot")
        self.foot.setWordWrap(True)
        self.foot.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.foot)

        QShortcut(QKeySequence("Escape"), self, activated=self.c.escape)
        QShortcut(QKeySequence("Ctrl+H"), self, activated=self.c.reveal_pinyin)
        QShortcut(QKeySequence("Return"), self, activated=self.c.enter)
        QShortcut(QKeySequence("Enter"), self, activated=self.c.enter)
        self.setFixedWidth(360)

    def _ghost(self, text, tip, slot):
        b = QPushButton(text)
        b.setObjectName("ghost")
        b.setToolTip(tip)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.clicked.connect(slot)
        return b

    def set_buttons(self, specs):
        while self.buttons.count():
            item = self.buttons.takeAt(0)
            if item.widget():
                item.widget().hide()          # deleteLater alone leaves it painted until the next event loop pass
                item.widget().deleteLater()
        self.buttons.addStretch(1)
        for text, slot, kind, tip in specs:
            b = QPushButton(text)
            b.setObjectName(kind)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            if tip:
                b.setToolTip(tip)
            b.clicked.connect(slot)
            self.buttons.addWidget(b)
            b.show()        # a child added to a visible window is otherwise only shown later, after we measure
        self.buttons.addStretch(1)

    def apply_theme(self, t):
        self.setStyleSheet(f"""
            QWidget#popup {{ background: {t['bg']}; border: 1px solid {t['border']}; border-radius: 10px; }}
            QLabel {{ color: {t['fg']}; background: transparent; font-size: 10pt; }}
            QLabel#level, QLabel#foot {{ color: {t['sub']}; font-size: 8pt; }}
            QLabel#level {{ font-weight: bold; }}
            QLabel#sentence {{ color: {t['sub']}; font-size: 9pt; }}
            QLabel#verdict {{ font-weight: bold; }}
            QLineEdit {{ background: {t['entry']}; color: {t['fg']}; border: 1px solid {t['border']};
                         border-radius: 6px; padding: 6px; font-size: 11pt; }}
            QPushButton {{ background: {t['panel']}; color: {t['fg']}; border: none; border-radius: 6px;
                           padding: 5px 12px; font-size: 9pt; }}
            QPushButton:hover {{ background: {t['hover']}; }}
            QPushButton#primary {{ background: {t['accent']}; color: #ffffff; font-weight: bold; }}
            QPushButton#primary:hover {{ background: {t['bad']}; }}
            QPushButton#ghost {{ background: transparent; color: {t['sub']}; padding: 2px 6px; }}
            QPushButton#ghost:hover {{ background: {t['hover']}; }}
        """)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

    # ---- position: anchored by its bottom-right corner so it grows upwards like the widget
    def place(self):
        self.layout().invalidate()
        self.layout().activate()               # measure with the widgets just shown/hidden
        w, h = self.width(), self.layout().sizeHint().height()
        self.resize(w, h)
        anchor = self.c.cfg.get("position")
        screen = None
        if anchor:
            screen = QGuiApplication.screenAt(QPoint(int(anchor[0] - w // 2), int(anchor[1] - h // 2)))
        screen = screen or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        if not anchor:
            anchor = [area.right() - 20, area.bottom() - 20]
        x = min(max(anchor[0] - w, area.left()), area.right() - w)
        y = min(max(anchor[1] - h, area.top()), area.bottom() - h)
        self.move(int(x), int(y))

    # ---- focus and hover, reported to the controller
    def event(self, e):
        if e.type() == QEvent.Type.WindowActivate:
            self.c.on_activated()      # you clicked a timed card (or it was opened by you): focus the answer box
        return super().event(e)

    def enterEvent(self, e):
        self.c.on_pointer(True)        # Qt only sends Leave when the pointer leaves the whole window
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.c.on_pointer(False)
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.drag = (e.globalPosition().toPoint(), self.pos())
            self.activateWindow()

    def mouseMoveEvent(self, e):
        if self.drag:
            start, pos = self.drag
            self.move(pos + e.globalPosition().toPoint() - start)

    def mouseReleaseEvent(self, e):
        if self.drag and self.pos() != self.drag[1]:
            self.c.save_position([self.x() + self.width(), self.y() + self.height()])
        self.drag = None


# ------------------------------------------------------------------ controller
class PopupController:
    def __init__(self, addon_name):
        self.addon = addon_name
        self.cfg = mw.addonManager.getConfig(addon_name)
        self.win = None
        self.timer = QTimer(mw)
        self.timer.timeout.connect(self.tick)
        self.state = "idle"        # idle | ask | right | wrong
        self.card = None
        self.states = None
        self.queue = 0
        self.answer = ""
        self.hint_used = False
        self.pinyin_revealed = False
        self.ask_note = ""
        self.pending_rating = None
        self.cards_left = 0
        self.paused_until = 0
        self.auto_popup = False    # card came from the timer: don't take focus until it's clicked
        self.hovering = False      # pointer over the card: hold the keep-correct-answer countdown
        self.keep_timer = QTimer(mw)
        self.keep_timer.setSingleShot(True)
        self.keep_timer.timeout.connect(self._keep_expired)
        self.next_at = time.time() + self.interval()

    # ---- lifecycle
    def start(self):
        self.next_at = time.time() + self.interval()
        self.timer.start(1000)

    def stop(self):
        self.timer.stop()
        self.close_card(commit=False)

    def reload_config(self, cfg=None):
        self.cfg = cfg or mw.addonManager.getConfig(self.addon)
        self.next_at = time.time() + self.interval()
        if self.win:
            self.win.apply_theme(self.theme())

    def interval(self):
        return max(1, int(self.cfg.get("interval_minutes", 15))) * 60

    def theme(self):
        name = self.cfg.get("theme", "auto")
        if name == "auto":
            name = "dark" if theme_manager.night_mode else "light"
        return THEMES.get(name, THEMES["dark"])

    def save_position(self, pos):
        self.cfg["position"] = pos
        mw.addonManager.writeConfig(self.addon, self.cfg)

    # ---- scheduling
    def tick(self):
        now = time.time()
        if self.state != "idle" or now < self.next_at or now < self.paused_until or mw.col is None:
            return
        if in_quiet_hours(self.cfg):
            self.next_at = now + 60
        elif self.cfg.get("pause_while_anki_active", True) and QApplication.activeWindow() is not None:
            self.next_at = now + 60     # you're using Anki already
        elif self.cfg.get("skip_fullscreen", True) and foreground_is_fullscreen():
            self.next_at = now + 60
        else:
            self.start_round(alert=True, auto=True)

    def quiz_now(self):
        self.paused_until = 0
        if self.state == "idle":
            self.start_round(alert=False)

    def pause(self, seconds):
        self.paused_until = time.time() + seconds if seconds else 0
        if not seconds:
            self.next_at = time.time() + self.interval()

    def start_round(self, alert, auto=False):
        self.auto_popup = auto
        self.hovering = False      # a stale flag would hold the countdown; showing under the pointer sends Enter
        self.cards_left = max(1, int(self.cfg.get("cards_per_popup", 1)))
        if not self.next_card(alert):
            self.next_at = time.time() + self.interval()

    def fetch(self):
        """Next card from the configured deck in Anki's own order (new words picked at random)."""
        col = mw.col
        did = col.decks.id_for_name(self.cfg.get("deck", ""))
        if not did:
            tooltip(f"Hanzi Pop-ups: deck not found:<br>{self.cfg.get('deck')}", period=6000)
            return None
        current = col.decks.get_current_id()
        try:
            col.decks.select(did)
            queued = col.sched.get_queued_cards(fetch_limit=200)
        finally:
            col.decks.select(current)
        cards = list(queued.cards)
        if not self.cfg.get("include_new_cards", True):
            cards = [q for q in cards if q.queue != 0]
        if not cards:
            return None
        pick = cards[0]
        if pick.queue == 0 and self.cfg.get("random_new_cards", True):
            pick = random.choice([q for q in cards if q.queue == 0])
        return pick

    def next_card(self, alert=False):
        queued = self.fetch()
        if not queued:
            if self.state != "idle":
                self.close_card(commit=False)
            return False
        self.cards_left -= 1
        self.card = Card(mw.col, backend_card=queued.card)
        self.card.start_timer()
        self.states = queued.states
        self.queue = queued.queue
        self.state = "ask"
        self.answer = ""
        self.hint_used = False
        self.pinyin_revealed = self.cfg.get("pinyin", "hint") == "show"
        self.ask_note = ""
        self.pending_rating = None
        if not self.win:
            self.win = PopupWindow(self)
            self.win.apply_theme(self.theme())
        self.render()
        if self.auto_popup and not self.win.isActiveWindow():
            # timed card: on top, but typing stays in the app you're working in until you click the card
            self.win.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            self.win.show()
            self.win.raise_()
        else:
            self.win.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
            bring_to_front(self.win)
            self.win.entry.setFocus()
        if alert and self.cfg.get("sound", True):
            play_alert()
        return True

    # ---- note fields
    def field(self, key):
        name = (self.cfg.get("fields") or {}).get(key, "")
        note = self.card.note()
        return note[name] if name and name in note else ""

    def meanings(self):
        return meanings_of(self.field("meaning"))

    # ---- rendering
    def render(self):
        w, t = self.win, self.theme()
        revealed = self.state in ("right", "wrong")
        hanzi = strip_html(self.field("hanzi"))
        pinyin = strip_html(self.field("pinyin"))
        syllables = split_pinyin(pinyin.split("/")[0])
        tones = [tone_of(s) for s in syllables]
        colored = revealed and self.cfg.get("tone_colors", True)
        more = f" · {self.cards_left} more" if self.cards_left > 0 else ""
        w.level.setText(f"{QUEUE_NAMES.get(self.queue, 'Review')}{more}")

        # characters, coloured by tone once revealed (only when characters and syllables line up)
        chars = [ch for ch in hanzi if "㐀" <= ch <= "鿿"]
        if len(chars) == len(tones) + 1 and chars[-1] == "儿":
            tones = tones + [5]       # erhua: 哪儿 is written nǎr
        size = {1: 54, 2: 46, 3: 38}.get(len(chars), 30)
        fam = ", ".join(f"'{f}'" for f in CJK_FONTS)
        parts, ti = [], 0
        for ch in hanzi:
            color = t["fg"]
            if "㐀" <= ch <= "鿿":
                if colored and len(chars) == len(tones):
                    color = t["tones"][tones[ti] - 1]
                ti += 1
            parts.append(f"<span style='color:{color}'>{_esc(ch)}</span>")
        w.hanzi.setText(f"<div style=\"font-family:{fam}; font-size:{size}pt\">{''.join(parts)}</div>")

        # pinyin
        show_py = revealed or self.pinyin_revealed
        if show_py:
            spans = [f"<span style='color:{t['tones'][tone_of(s) - 1] if colored else t['sub']}'>{_esc(s)}</span>"
                     for s in split_pinyin(pinyin)] or [_esc(pinyin)]
            w.pinyin.setText(f"<span style='font-size:13pt'>{' '.join(spans)}</span>")
        w.pinyin.setVisible(show_py)
        w.btn_pinyin.setVisible(not show_py and self.state == "ask")
        w.btn_audio.setVisible(bool(re.search(r"\[sound:", self.field("audio"))))

        # example sentence: the Chinese while asking, as context; its pinyin and English once answered
        sent = strip_html(self.field("sentence")) if self.cfg.get("show_sentence", True) else ""
        if self.state == "ask" and not self.cfg.get("sentence_while_asking", True):
            sent = ""
        if sent:
            word = f"<b style='color:{t['fg']}'>{_esc(hanzi)}</b>"
            body = _esc(sent).replace(_esc(hanzi), word) if hanzi else _esc(sent)
            html = f"<div style=\"font-family:{fam}; font-size:12pt\">{body}</div>"
            if revealed:
                html += (f"<div>{_esc(strip_html(self.field('sentence_pinyin')))}</div>"
                         f"<div><i>{_esc(strip_html(self.field('sentence_meaning')))}</i></div>")
            w.sentence.setText(html)
        w.sentence.setVisible(bool(sent))

        if self.state == "ask":
            w.verdict.setText(self.ask_note)
            w.verdict.setStyleSheet(f"color:{t['good']}")
            w.verdict.setVisible(bool(self.ask_note))
            w.meaning.hide()
            w.entry.show()
            w.set_buttons([("Check", self.enter, "primary", "Enter"),
                           ("Don't know", self.dont_know, "", None)])
            w.foot.setText("Click the card to answer   ·   ✕ = later" if self.auto_popup
                           else "Esc = later   ·   several guesses: use commas")
        else:
            ok = self.state == "right"
            if ok:
                msg = "✓  Correct!"
            elif self.answer:
                msg = f"✗  Not quite: you wrote “{_esc(self.answer)}”"
            else:
                msg = "The answer is:"
            w.verdict.setText(msg)
            w.verdict.setStyleSheet(f"color:{t['good'] if ok else t['bad']}")
            w.verdict.show()
            shown = display_meanings(self.meanings())
            w.meaning.setText("\n".join(("• " + m) if len(shown) > 1 else m for m in shown[:4]))
            w.meaning.show()
            w.entry.hide()
            last = self.cards_left <= 0
            specs = [("Done  ↵" if last else "Next  ↵", self.finish_card, "primary", "Enter")]
            if ok:
                specs.append(("I guessed", self.mark_wrong, "ghost", "Grade it Again so it comes back sooner"))
            elif self.answer:
                specs.append(("I was right", self.mark_right, "ghost", "My answer means the same thing"))
            w.set_buttons(specs)
            w.foot.setText(self.next_review_text())
        w.place()

    def rating(self):
        if self.pending_rating is not None:
            return self.pending_rating
        if self.state == "right":
            hard = self.hint_used and self.cfg.get("hint_rates_hard", True)
            return CardAnswer.HARD if hard else CardAnswer.GOOD
        return CardAnswer.AGAIN

    def next_review_text(self):
        try:
            labels = mw.col.sched.describe_next_states(self.states)
        except Exception:   # the description is only cosmetic
            return ""
        names = {CardAnswer.AGAIN: "Again", CardAnswer.HARD: "Hard", CardAnswer.GOOD: "Good",
                 CardAnswer.EASY: "Easy"}
        r = self.rating()
        when = re.sub("[⁦-⁩]", "", labels[r])     # drop Anki's bidi isolation marks
        return f"Anki will grade this {names[r]}: next review in {when}"

    # ---- actions
    def enter(self):
        if self.state == "ask":
            ans = self.win.entry.text().strip()
            if not ans:
                return
            ok = check_answer(ans, self.meanings())
            if not ok and is_pinyin_answer(ans, strip_html(self.field("pinyin"))):
                self.pinyin_revealed = True
                self.ask_note = "✓  Right pinyin! Now type the English meaning"
                self.win.entry.clear()
                self.render()
                return
            self.answer = ans
            self.state = "right" if ok else "wrong"
            self.after_reveal()
        elif self.state in ("right", "wrong"):
            self.finish_card()

    def dont_know(self):
        if self.state == "ask":
            self.answer = ""
            self.state = "wrong"
            self.after_reveal()

    def after_reveal(self):
        self.render()
        if self.cfg.get("play_audio", True):
            self.play_audio()
        self._start_keep()

    # ---- keep a correct answer up for a while, held while the pointer is over the card
    def _start_keep(self):
        self.keep_timer.stop()
        secs = min(120, int(self.cfg.get("keep_correct_answer_seconds", 8)))
        if self.state != "right" or self.pending_rating is not None or secs <= 0 or self.hovering:
            return
        self.keep_timer.start(secs * 1000)

    def _keep_expired(self):
        if self.state == "right" and self.pending_rating is None and not self.hovering:
            self.finish_card()

    def on_pointer(self, inside):
        self.hovering = inside
        if inside:
            self.keep_timer.stop()
        else:
            self._start_keep()     # full time again once the pointer leaves

    def on_activated(self):
        """The card got focus (you clicked a timed card): put the cursor in the answer box."""
        if self.auto_popup:
            self.auto_popup = False
            if self.state == "ask":
                self.render()      # swaps the footer hint
        if self.state == "ask":
            self.win.entry.setFocus()

    def mark_right(self):
        self.keep_timer.stop()         # an override means you're deciding: wait for Enter
        self.pending_rating = CardAnswer.GOOD
        self.state = "right"
        self.render()

    def mark_wrong(self):
        self.keep_timer.stop()
        self.pending_rating = CardAnswer.AGAIN
        self.state = "wrong"
        self.render()

    def reveal_pinyin(self):
        if self.state == "ask" and not self.pinyin_revealed:
            self.pinyin_revealed = True
            if self.cfg.get("pinyin", "hint") == "hint":
                self.hint_used = True
            self.render()
            self.win.entry.setFocus()

    def escape(self):
        if self.state == "ask":         # not now: no grade, ask again in 5 minutes
            self.close_card(commit=False)
            self.next_at = time.time() + 5 * 60
        elif self.state in ("right", "wrong"):
            self.finish_card()

    def finish_card(self):
        if self.state not in ("right", "wrong"):
            return
        self.commit()
        if self.cards_left > 0 and self.next_card():
            return
        self.close_card(commit=False)
        self.next_at = time.time() + self.interval()

    def commit(self):
        card, states, rating = self.card, self.states, self.rating()
        self.keep_timer.stop()
        self.state = "idle"
        answer = mw.col.sched.build_answer(card=card, states=states, rating=rating)
        answer_card(parent=mw, answer=answer).run_in_background(initiator=self)

    def close_card(self, commit=False):
        if commit and self.state in ("right", "wrong"):
            self.commit()
        self.keep_timer.stop()
        self.state = "idle"
        self.card = None
        self.auto_popup = False
        if self.win:
            self.win.hide()

    def play_audio(self):
        if not self.card:
            return
        m = re.search(r"\[sound:([^\]]+)\]", self.field("audio"))
        if not m:
            return
        # On Linux Anki relies on a system mpv/mplayer; without one it pops an error dialog on every play.
        missing = sys.platform.startswith("linux") and not (shutil.which("mpv") or shutil.which("mplayer"))
        if missing or not getattr(av_player, "players", None):
            tooltip("Hanzi Pop-ups: install mpv to hear audio (sudo apt install mpv)", period=5000)
            return
        av_player.play_file(os.path.join(mw.col.media.dir(), m.group(1)))

    def open_dictionary(self):
        if self.card:
            word = strip_html(self.field("hanzi"))
            QDesktopServices.openUrl(QUrl("https://www.mdbg.net/chinese/dictionary?page=worddict&wdrst=0&wdqb="
                                          + urllib.parse.quote(word)))


def _esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

