# Hanzi Widget

Pops up one Chinese word every few minutes while you work and asks for its English meaning. Answers are
checked leniently: synonyms, partial meanings, small typos and several comma-separated guesses all count,
and typing the pinyin instead gets you a second try.

It comes in two forms:

- **Anki add-on (recommended):** `anki-addon/hanzi_popup/`. Cards come from one of your Anki decks and every
  answer is graded through Anki's own scheduler, so pop-up reviews count like normal Anki reviews and sync to
  your phone.
- **Standalone widget:** `windows/` and `linux/`, with its own HSK 1-5 word list and its own simple
  spaced-repetition progress. Use this if you don't use Anki.

```
hanzi-widget/
├── anki-addon/hanzi_popup/  # Anki add-on
├── hsk_data.json            # word list for the standalone widget
├── windows/hanzi_widget.pyw
└── linux/hanzi_widget.py
```

## Anki add-on

Built and tested against Anki 26.09 with the "HSK 3.0 2026 (From official list)" HSK 1 deck from
AnkiWeb, using its `Recognition (Hanzi → English)` subdeck.

**Install** by copying or linking `anki-addon/hanzi_popup` into Anki's add-ons folder, then restarting Anki:

- Linux: `ln -sfn "$PWD/anki-addon/hanzi_popup" ~/.local/share/Anki2/addons21/hanzi_popup` (from the repo folder)
- Windows: copy the folder to `%APPDATA%\Anki2\addons21\hanzi_popup`

Anki has to be running. A **汉 tray icon** shows when the next card is due (hover it, or the first line of its
menu) and has Quiz me now, Pause, Settings, Show/Hide Anki and Quit Anki. Minimising Anki hides it from the
taskbar into that icon (`minimize_to_tray`); closing Anki's window still quits it. The same controls are under
**Tools → Hanzi Pop-ups**. On GNOME the tray needs the AppIndicator extension, which Ubuntu ships enabled; with
no tray available the icon is skipped and minimising works as normal.

How it behaves:

- Every `interval_minutes` it takes the next card Anki would show you from the configured deck, so that
  deck's options (new cards per day, learning steps, FSRS) apply. New words are picked at random.
- Timed cards appear on top without taking keyboard focus from what you're typing in; click the card to
  answer. Cards you start yourself (Quiz me now) focus straight away.
- A correct answer stays up for 8 seconds (`keep_correct_answer_seconds`), held while the pointer is over
  the card.
- Correct = **Good** (Hard if you revealed the pinyin first), wrong or Don't know = **Again**. "I guessed" and
  "I was right" change the grade before it's saved; the footer shows the grade and the next interval.
- Esc on an unanswered card snoozes it for 5 minutes without grading.
- No pop-ups while an Anki window is in front, during quiet hours, or over full-screen apps.
- The question shows the example sentence's Chinese, with the word in bold, as context
  (`sentence_while_asking`).
- After answering it shows tone-coloured characters and pinyin, the sentence's pinyin and English, and plays
  the word's audio (Linux needs `sudo apt install mpv`; Anki on Windows and macOS includes a player).

Settings are in **Tools → Hanzi Pop-ups → Settings…** (JSON, documented next to the editor). For a different
deck, change `deck` and the `fields` mapping to that deck's field names.

Only tested on Linux (GNOME on Wayland; Anki runs through XWayland by default there). The Windows focus
handling is written but untested.

## Standalone widget

Each script looks for `hsk_data.json` next to itself first, then one folder up, so either subfolder can
also be copied out on its own as long as `hsk_data.json` goes with it.

Progress files are compatible between the two: copy `settings.json` and `progress.json` from
`%APPDATA%\HanziWidget\` (Windows) to `~/.config/hanzi-widget/` (Linux), or the other way.

### Windows

Needs Python 3 from python.org (Tkinter included). Double-click `windows\hanzi_widget.pyw`, or run:

```bat
pythonw windows\hanzi_widget.pyw
```

Tick "Start with Windows" in Settings to launch it on login. Pronunciation needs a Chinese Windows voice
(Settings → Time & language → Language & region → Chinese (Simplified) → Text-to-speech).

### Linux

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

#### How the Linux version differs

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
