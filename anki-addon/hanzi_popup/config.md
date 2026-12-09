**Hanzi Pop-ups settings**

- `deck`: full deck name (use `::` between levels). Pop-ups use Anki's queue for this deck, so its deck options (new cards/day, maximum reviews, learning steps) apply.
- `interval_minutes`: how often a card pops up.
- `cards_per_popup`: cards in a row before the pop-up closes.
- `include_new_cards`: `false` to only review words you have already seen.
- `random_new_cards`: pick new words at random instead of in deck order.
- `auto_close_correct_seconds`: move on automatically after a correct answer (0 = wait for Enter).
- `pinyin`: `"hint"` hides pinyin until you ask for it (Ctrl+H); `"show"` always shows it.
- `hint_rates_hard`: a correct answer after revealing the pinyin is graded Hard instead of Good.
- `tone_colors`: colour characters and pinyin by tone after answering.
- `show_sentence`: show the example sentence after answering.
- `play_audio`: play the word's audio after answering (needs `mpv` on Linux).
- `sound`: play a notification sound when a card pops up.
- `theme`: `"auto"` (follows Anki's night mode), `"dark"` or `"light"`.
- `pause_while_anki_active`: no pop-ups while an Anki window is in front.
- `skip_fullscreen`: no pop-ups over full-screen apps.
- `quiet_hours`: no pop-ups between `from` and `to` (24-hour `HH:MM`).
- `fields`: which note fields hold the word, pinyin, meaning, sentence and audio. Change these for other decks.
- `position`: where you last dragged the pop-up (its bottom-right corner); `null` = bottom-right of the main screen.

Grades: correct = Good (Hard if you used the pinyin hint), wrong or "Don't know" = Again. "I guessed" and "I was right" override the grade before it is saved. Esc on an unanswered card snoozes it for 5 minutes without grading.
