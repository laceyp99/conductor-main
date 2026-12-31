# Playback, history and files

## Playback

Install FluidSynth and FFmpeg with MP3 encoding support. Both executables
must be on `PATH` when you start the app. In PowerShell, check that both are
visible in the terminal you use to launch it.

```powershell
Get-Command fluidsynth, ffmpeg
```

A SoundFont supplies the instrument sounds. Conductor Core includes a default.
To add your own, put `.sf2` files in the [SoundFont directory](#data-directory)
and click **Refresh SoundFonts**.

Select a SoundFont and click **Re-render Audio** to audition the saved MIDI
without another provider request. Playback loops automatically. Pausing rewinds
to the start. Scrub while paused to start elsewhere.

| Symptom | What to do |
| --- | --- |
| **No saved audio** | The MP3 is missing or was never rendered. Click **Re-render Audio**. |
| **Audio unavailable** | Check the executables and SoundFont selection. Restart after changing `PATH`. MIDI download still works. |
| Missing SoundFont | You can still play a saved MP3. Restore the SoundFont and refresh, or choose another and re-render. |
| Render timeout | Check **Status** and the terminal. The pinned Core allows FluidSynth 3 seconds and FFmpeg 2 seconds. |
| **Re-render could not be saved** | The previous MP3 and saved SoundFont are unchanged. The dropdown may still show the new choice. Retry or reload the loop to restore the saved selection. |

Each successful re-render gets a new filename and replaces the old MP3.
On Windows, an open file may remain accessible until a later re-render can
remove it. A successful re-render also cleans up leftover MP3s from failed saves.

If you switch loops during a re-render, the result stays with the original
loop. Reload that loop to hear it. Check the terminal for errors if you switched
away. [Leaving a generation before audio starts](usage.md#stop-waiting) works
differently.

## History

Open **History** to see saved loops, newest first. **Refresh** updates the
list and keeps the selection if it still exists.

**Selecting a row immediately replaces unsaved edits** to the description and
generation controls. It restores the MIDI, available audio, piano roll, key,
scale, provider, model, temperature and reasoning settings. To reload the same
row after editing, select another entry first.

- A provider or model marked **unavailable** stays visible. Choose an available
  model before generating again. Ollama entries trigger a fresh server check.
- Older entries without reasoning settings show a warning and use defaults.
  If an older entry recorded reasoning as off for a model that requires
  an effort level, the app restores the lowest level.

To remove a loop, select it, click **Delete...**, then **Confirm Delete**.
This deletes its saved files and clears the loaded loop. Click **Cancel**,
select another row or close History to back out.

## Data directory

The default directory is `~/.conductor/main` (`%USERPROFILE%\.conductor\main`
on Windows). It survives app updates. Back up the files you want to keep.
History persists until deleted.

```text
main/
├── Prompts/loop gen.txt       Custom system prompt, if saved
├── soundfonts/                Additional .sf2 files
└── generations/gen_<id>/
    ├── loop.mid
    ├── loop-<timestamp>.mp3   Optional playback
    ├── messages.json          Prompts and responses
    └── metadata.json          Saved settings and file references
```

Set paths before launching. The app uses the first matching data location.

1. `CONDUCTOR_MAIN_DATA_DIR` specifies the entire client directory.
2. `CONDUCTOR_HOME` specifies a shared root. The app appends `main`.
3. Otherwise the app uses the default above.

`CONDUCTOR_MAIN_SOUNDFONT_DIR` independently replaces the `soundfonts/` path.
For example, keep history on one drive and use an existing SoundFont collection
on another.

```powershell
$env:CONDUCTOR_MAIN_DATA_DIR = "D:\ConductorData\main"
$env:CONDUCTOR_MAIN_SOUNDFONT_DIR = "E:\Music\SoundFonts"
```

Relative paths start at the working directory. A leading `~` expands to your
home directory. Changing a path does not move existing files.
