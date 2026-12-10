**Hanzi Pop-ups settings**

- `deck`: full deck name (use `::` between levels). Pop-ups use Anki's queue for this deck, so its deck options (new cards/day, maximum reviews, learning steps) apply.
- `interval_minutes`: how often a card pops up.
- `cards_per_popup`: cards in a row before the pop-up closes.
- `include_new_cards`: `false` to only review words you have already seen.
- `random_new_cards`: pick new words at random instead of in deck order.
- `keep_correct_answer_seconds`: how long a correct answer stays up before moving on (up to 120; 0 = until you press Enter). The countdown is held while the pointer is over the card and restarts in full when it leaves.
- `pinyin`: `"hint"` hides pinyin until you ask for it (Ctrl+H); `"show"` always shows it.
- `hint_rates_hard`: a correct answer after revealing the pinyin is graded Hard instead of Good.
- `tone_colors`: colour characters and pinyin by tone after answering.
- `show_sentence`: show the example sentence (with its pinyin and English after answering).
- `sentence_while_asking`: also show the sentence's Chinese, with the word in bold, while the question is up; its pinyin and English stay hidden until you answer. `false` = sentence only after answering.
- `play_audio`: play the word's audio after answering (needs `mpv` on Linux).
- `sound`: play a notification sound when a card pops up.
- `theme`: `"auto"` (follows Anki's night mode), `"dark"` or `"light"`.
- `pause_while_anki_active`: no pop-ups while an Anki window is in front.
- `skip_fullscreen`: no pop-ups over full-screen apps.
- `tray_icon`: show a tray icon with the time to the next pop-up (hover it, or the first line of its menu) and the pop-up controls.
- `minimize_to_tray`: minimising Anki hides it from the taskbar; bring it back from the tray icon. Only takes effect while the tray icon is showing. Closing Anki's window still quits Anki.
- `quiet_hours`: no pop-ups between `from` and `to` (24-hour `HH:MM`).
- `fields`: which note fields hold the word, pinyin, meaning, sentence and audio. Change these for other decks.
- `position`: where you last dragged the pop-up (its bottom-right corner); `null` = bottom-right of the main screen.

Cards that pop up on the timer appear on top without taking keyboard focus from the app you're working in; click the card to start typing. Cards you start yourself (Quiz me now) focus straight away.

Grades: correct = Good (Hard if you used the pinyin hint), wrong or "Don't know" = Again. "I guessed" and "I was right" override the grade before it is saved. Esc on an unanswered card snoozes it for 5 minutes without grading.
