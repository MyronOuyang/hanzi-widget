"""Tray icon: shows when the next pop-up is due, holds the pop-up controls, and lets Anki minimise out of the taskbar."""
from aqt import mw
from aqt.qt import (QAction, QColor, QEvent, QFont, QIcon, QMenu, QObject, QPainter, QPixmap, QSystemTrayIcon,
                    QTimer, Qt)

from .popup import CJK_FONTS, THEMES


def make_icon():
    """A red rounded square with 汉 in it, drawn at the sizes tray hosts ask for."""
    icon = QIcon()
    for size in (16, 22, 24, 32, 48, 64):
        pix = QPixmap(size, size)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(THEMES["dark"]["accent"]))
        p.drawRoundedRect(0, 0, size, size, size * 0.22, size * 0.22)
        font = QFont()
        font.setFamilies(CJK_FONTS)
        font.setPixelSize(int(size * 0.72))
        font.setBold(True)
        p.setFont(font)
        p.setPen(QColor("white"))
        p.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, "汉")
        p.end()
        icon.addPixmap(pix)
    return icon


class Tray(QObject):
    def __init__(self, controller, fill_menu, status_text):
        super().__init__(mw)
        self.c = controller
        self.fill_menu = fill_menu          # adds the shared pop-up actions (Quiz me now, Pause…, Settings…)
        self.status_text = status_text
        self.icon = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_tooltip)

    def available(self):
        return self.icon is not None and self.icon.isVisible()

    # ---- lifecycle (per profile, since the menu actions need an open collection)
    def start(self):
        if not self.c.cfg.get("tray_icon", True) or self.icon:
            return
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return                          # no tray to come back from, so never hide Anki either
        self.icon = QSystemTrayIcon(make_icon(), self)
        menu = QMenu()
        status = QAction("", menu)
        status.setEnabled(False)
        menu.addAction(status)
        menu.addSeparator()
        self.fill_menu(menu)
        menu.addSeparator()
        toggle = QAction("", menu)
        toggle.triggered.connect(self.toggle_anki)
        menu.addAction(toggle)
        quit_ = QAction("Quit Anki", menu)
        quit_.triggered.connect(self.quit_anki)
        menu.addAction(quit_)

        def refresh():
            status.setText(self.status_text())
            toggle.setText("Hide Anki" if mw.isVisible() and not mw.isMinimized() else "Show Anki")
        menu.aboutToShow.connect(refresh)
        refresh()
        self.menu = menu                    # a context menu needs a Python reference to stay alive
        self.icon.setContextMenu(menu)
        self.icon.activated.connect(self.on_activated)
        self.icon.show()
        self.update_tooltip()
        self.timer.start(5000)
        mw.installEventFilter(self)
        mw.app.appMsg.connect(self.on_app_msg)

    def stop(self):
        self.timer.stop()
        mw.removeEventFilter(self)
        try:
            mw.app.appMsg.disconnect(self.on_app_msg)
        except TypeError:
            pass                            # was never connected
        if self.icon:
            self.icon.hide()
            self.icon.deleteLater()
            self.icon = None

    def reload(self):
        enabled = self.c.cfg.get("tray_icon", True)
        if enabled and not self.icon:
            self.start()
        elif not enabled and self.icon:
            self.stop()
            if mw.isHidden():
                self.show_anki()            # Anki must not stay invisible without its tray icon

    # ---- behaviour
    def update_tooltip(self):
        if self.icon:
            self.icon.setToolTip("Hanzi Pop-ups: " + self.status_text())

    def eventFilter(self, obj, e):
        if (obj is mw and e.type() == QEvent.Type.WindowStateChange and mw.isMinimized()
                and self.c.cfg.get("minimize_to_tray", True) and self.available()):
            # Restoring a window that was hidden while minimised briefly reports it minimised again (GNOME),
            # so only hide once it has stayed minimised for a moment.
            QTimer.singleShot(400, self._hide_if_still_minimized)
        return False

    def _hide_if_still_minimized(self):
        if mw.isMinimized() and mw.isVisible() and self.available():
            mw.hide()

    def on_app_msg(self, buf):
        # Launching Anki again sends "raise"; Anki itself only restores a minimised window, not a hidden one.
        if buf == "raise" and mw.isHidden():
            self.show_anki()

    def on_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:   # left click, where the tray host reports it
            self.toggle_anki()

    def toggle_anki(self):
        if mw.isVisible() and not mw.isMinimized():
            mw.hide() if self.c.cfg.get("minimize_to_tray", True) else mw.showMinimized()
        else:
            self.show_anki()

    def show_anki(self):
        mw.setWindowState((mw.windowState() & ~Qt.WindowState.WindowMinimized) | Qt.WindowState.WindowActive)
        mw.show()
        mw.raise_()
        mw.activateWindow()

    def quit_anki(self):
        mw.close()                          # Anki's normal exit path, so it still syncs on the way out
