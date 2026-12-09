"""Hanzi Pop-ups: an Anki add-on that pops up one card from a deck every few minutes while you work.

Answers are typed in English and checked leniently (synonyms, partial meanings, small typos), then graded
through Anki's own scheduler, so pop-up reviews count exactly like reviews done in Anki.
"""
import datetime
import time

from aqt import gui_hooks, mw
from aqt.addons import ConfigEditor
from aqt.qt import QAction, QMenu, QWidget
from aqt.utils import tooltip

from .popup import PopupController
from .tray import Tray

controller = PopupController(__name__)


def _pause_until_tomorrow():
    hhmm = ((controller.cfg.get("quiet_hours") or {}).get("to") or "08:00").split(":")
    start = datetime.datetime.combine(datetime.date.today() + datetime.timedelta(days=1),
                                      datetime.time(int(hhmm[0]), int(hhmm[1])))
    controller.pause(start.timestamp() - time.time())
    tooltip(f"Hanzi Pop-ups paused until tomorrow {start:%H:%M}")


def _status_text():
    now = time.time()
    if controller.paused_until > now:
        return "Paused until " + datetime.datetime.fromtimestamp(controller.paused_until).strftime("%a %H:%M")
    if controller.state != "idle":
        return "Card showing now"
    mins = max(0, int(controller.next_at - now)) // 60
    return f"Next pop-up in {mins} min" if mins else "Next pop-up in under a minute"


def _open_settings():
    # Anki's JSON config editor normally opens from the Add-ons dialog and only reads `.mgr` from it.
    parent = QWidget(mw)
    parent.mgr = mw.addonManager
    ConfigEditor(parent, __name__, mw.addonManager.getConfig(__name__))


def _fill_menu(menu):
    """The pop-up actions, shared by the Tools submenu and the tray menu."""
    for label, slot in (
        ("Quiz me now", controller.quiz_now),
        ("Pause 1 hour", lambda: (controller.pause(3600), tooltip("Hanzi Pop-ups paused for an hour"))),
        ("Pause until tomorrow", _pause_until_tomorrow),
        ("Resume", lambda: (controller.pause(0), tooltip("Hanzi Pop-ups resumed"))),
    ):
        action = QAction(label, menu)
        action.triggered.connect(slot)
        menu.addAction(action)
    menu.addSeparator()
    settings = QAction("Settings…", menu)
    settings.triggered.connect(_open_settings)
    menu.addAction(settings)


def _setup_menu():
    menu = QMenu("Hanzi Pop-ups", mw)
    status = QAction("", menu)
    status.setEnabled(False)
    menu.addAction(status)
    menu.aboutToShow.connect(lambda: status.setText(_status_text()))
    menu.addSeparator()
    _fill_menu(menu)
    mw.form.menuTools.addMenu(menu)


def _config_updated(cfg):
    controller.reload_config(cfg)
    tray.reload()


tray = Tray(controller, _fill_menu, _status_text)
_setup_menu()
mw.addonManager.setConfigUpdatedAction(__name__, _config_updated)
gui_hooks.profile_did_open.append(controller.start)
gui_hooks.profile_did_open.append(tray.start)
gui_hooks.profile_will_close.append(tray.stop)
gui_hooks.profile_will_close.append(controller.stop)
