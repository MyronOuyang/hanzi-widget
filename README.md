# Hanzi Widget

A small always-on desktop widget that pops up an HSK 1-5 word every few minutes and asks for its English
meaning, with Leitner-box spaced repetition, tone colours, a trouble-words list and stats.

```
hanzi-widget/
├── hsk_data.json          # word list, shared by both versions
├── windows/hanzi_widget.pyw
└── linux/hanzi_widget.py
```

Each script looks for `hsk_data.json` next to itself first, then one folder up, so either subfolder can
also be copied out on its own as long as `hsk_data.json` goes with it.

Progress files are compatible between the two: copy `settings.json` and `progress.json` from
`%APPDATA%\HanziWidget\` (Windows) to `~/.config/hanzi-widget/` (Linux), or the other way.

## Windows

Needs Python 3 from python.org (Tkinter included). Double-click `windows\hanzi_widget.pyw`, or run:

```bat
pythonw windows\hanzi_widget.pyw
```

Tick "Start with Windows" in Settings to launch it on login. Pronunciation needs a Chinese Windows voice
(Settings → Time & language → Language & region → Chinese (Simplified) → Text-to-speech).

## Linux

Tested on Ubuntu GNOME (Wayland, via XWayland); it should also work on X11 desktops.

```bash
sudo apt install python3-tk x11-utils x11-xserver-utils
python3 linux/hanzi_widget.py            # add --quiz to get a card straight away
python3 linux/hanzi_widget.py --install  # optional: add "Hanzi Widget" to the app menu
```

Optional extras:

- Pronunciation: `sudo apt install speech-dispatcher espeak-ng` (robotic, but correct tones)
- Pop-up sound: `canberra-gtk-play` (usually already installed on GNOME), else `pw-play`/`paplay`
- Start on login: tick it in Settings, which writes `~/.config/autostart/hanzi-widget.desktop`

### How the Linux version differs

- The window is an undecorated "splash" window instead of an override-redirect one: Linux window managers
  never give override-redirect windows keyboard focus, so you couldn't type answers.
  `HANZI_WIDGET_OVERRIDE=1` switches back if a window manager mishandles splash windows.
- Multi-monitor aware: the widget stays on the monitor you drag it to (Windows clamps it to the primary).
- "Don't pop up over full-screen apps" only sees X11/XWayland windows. Native Wayland apps (for example
  Firefox on Ubuntu) aren't detected, so use quiet hours or "Pause" during videos and presentations.
- No rounded corners (that is a Windows 11 API), and the speaker button is `♪` because Tk on X11 can
  crash drawing colour emoji.

Word data: [drkameleon/complete-hsk-vocabulary](https://github.com/drkameleon/complete-hsk-vocabulary)
(MIT), based on CC-CEDICT. See [LICENSE-hsk-data.txt](LICENSE-hsk-data.txt).
