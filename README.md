# Write Anywhere

Press **Ctrl+Shift+Space**, talk, press it again. The words are typed wherever your cursor is.

- Esc cancels. A forgotten recording stops by itself after 10 minutes.
- Prefer holding the keys while you talk? Tick Hold to talk in the tray menu.
- The bubble at the bottom of the screen shows its state: a small resting pill, a moving waveform while it hears you, then "Writing". It stays above other windows.
- Start it with `Start Write Anywhere.cmd`. Everything else is in the tray icon's menu.
- The model, microphone order, language and filler-word setting come from T3 Code's dictation settings.
- Audio and text stay on this computer. Dictations are not saved; the log only holds timings, device names and errors.

## Meetings

Press **Ctrl+Shift+Alt+M**, or use the tray menu, to start and stop recording a meeting. It records your microphone and everything the computer plays, so no bot joins the call. Afterwards you get a text file with the time and **You** or **Others** above each part.

- Tell the others you are recording. The rules differ per country and situation.
- A red dot and timer stay on screen while it records. They say so if your microphone or the computer can't be recorded or sends no sound.
- *Everything* the computer plays is recorded, music and notifications included. Everyone on the other side is "Others"; they are not told apart.
- Files go in the `Meetings` folder. The audio is deleted after 7 days, the text files stay until you delete them.
- Dictation keeps working during a meeting. A recording stops by itself after 3 hours.
- If the app closes too early, it writes the transcript at the next start.

## Setup

You need Windows 10 or 11, [64-bit Python 3.11 or newer](https://www.python.org/downloads/) and T3 Code with a dictation model downloaded (Settings > Voice). Then double-click `Start Write Anywhere.cmd`. The first start installs what it needs into a `.venv` folder.

### On a company laptop

1. Install T3 Code, download a dictation model and dictate once. Install the 64-bit version of Python 3.13.
2. Put this folder somewhere you can write to and that OneDrive does not sync.
3. Double-click `Check this computer.cmd`, then `Start Write Anywhere.cmd`, then the check again. It records nothing and shows what is blocked, also in `check-result.txt`.

The speech engine and other packages are not digitally signed, so company security may block them even if scripts are allowed. Ask IT about that, and about storing meeting recordings. Ctrl+Shift+Space is also Word's non-breaking space; change `hotkey` if you use that.

This is a personal project and not part of T3 Code. It reads T3 Code's model and settings files, so a T3 Code update can break it.

## Settings

`settings.json` is created on the first start (restart after changing it):

| Setting | Meaning |
|---|---|
| `hotkey` | For example `ctrl+shift+space`, `f9` or `win+j` |
| `hold_to_talk` | `true` records only while the keys are held |
| `trailing_space` | Adds a space so the next dictation joins on |
| `show_when_idle` | Keeps the small bubble visible between dictations |
| `meeting_hotkey` | Starts and stops recording a meeting |
| `meetings_folder` | Where meetings go: a name inside the app's folder, or a full path such as `D:/Meetings` |
| `keep_meeting_audio_days` | Days until meeting audio is deleted |
| `unload_after_minutes` | Frees the model's 500 MB of GPU memory after this long unused |

Tests: `.venv\Scripts\python -m unittest discover tests`, and `tests\end_to_end.py <file.wav>` for the whole path.

## Licence

[MIT](LICENSE)
