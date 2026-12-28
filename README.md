# Write Anywhere

Press **Ctrl+Shift+Space**, talk, press it again. The words are typed wherever your cursor is.

- Esc cancels. A forgotten recording stops by itself after 10 minutes.
- Prefer holding the keys while you talk? Tick Hold to talk in the tray menu.
- The bubble at the bottom of the screen shows its state: a small resting pill, a moving waveform while it hears you, then "Writing". It stays above other windows.
- Start it with `Start Write Anywhere.cmd`. The tray icon has Copy last dictation, Hold to talk, Always show the bubble, Start with Windows, Settings and Quit.
- The model, microphone order, language and filler-word setting come from T3 Code's dictation settings.
- Audio and text stay on this computer. Neither is saved; the log only holds timings and errors.

## Setup

You need Windows 10 or 11, [Python 3](https://www.python.org/downloads/) and T3 Code with a dictation model downloaded (Settings > Voice). Then double-click `Start Write Anywhere.cmd`. The first start installs what it needs into a `.venv` folder.

This is a personal project and not part of T3 Code. It reads T3 Code's model and settings files, so a T3 Code update can break it.

## Settings

`settings.json` is created on the first start (restart after changing it):

| Setting | Meaning |
|---|---|
| `hotkey` | For example `ctrl+shift+space`, `f9` or `win+j` |
| `hold_to_talk` | `true` records only while the keys are held |
| `trailing_space` | Adds a space so the next dictation joins on |
| `show_when_idle` | Keeps the small bubble visible between dictations |
| `unload_after_minutes` | Frees the model's 500 MB of GPU memory after this long unused |

Tests: `.venv\Scripts\python -m unittest discover tests`, and `tests\end_to_end.py <file.wav>` for the whole path.

## Licence

[MIT](LICENSE)
