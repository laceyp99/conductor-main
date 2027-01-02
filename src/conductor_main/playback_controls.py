"""SoundFont selection, playback status and Re-render Audio availability.

Decides what the playback controls show. Rendering and saving audio stay in
app.py, which owns the saved generations.
"""

from pathlib import Path

import gradio as gr
from conductor_core.playback import (
    get_default_soundfont,
    is_playback_available,
    list_soundfonts,
)


def get_soundfont_choices():
    """Get the available SoundFont filenames for the UI."""
    return list_soundfonts()


def get_selected_soundfont(soundfont_choice=None):
    """Normalize the selected SoundFont for the UI."""
    soundfonts = get_soundfont_choices()
    if not soundfonts:
        return None

    if soundfont_choice:
        requested_name = Path(soundfont_choice).name
        if requested_name in soundfonts:
            return requested_name

    default_soundfont = get_default_soundfont()
    if default_soundfont:
        default_soundfont_name = Path(default_soundfont).name
        if default_soundfont_name in soundfonts:
            return default_soundfont_name

    return soundfonts[0]


def get_soundfont_dropdown_update(soundfont_choice=None):
    """Build a dropdown update for the current SoundFont selection."""
    return gr.update(
        choices=get_soundfont_choices(),
        value=get_selected_soundfont(soundfont_choice),
    )


def has_active_rerender_target(midi_path):
    """Return whether the UI currently has a MIDI file available to rerender."""
    return bool(midi_path and Path(midi_path).exists())


def rerender_available(soundfont_choice=None, midi_path=None):
    """Return whether rerendering should be enabled for the current UI state."""
    selected_soundfont = get_selected_soundfont(soundfont_choice)
    playback_available, _ = is_playback_available(selected_soundfont)
    return (
        playback_available
        and selected_soundfont is not None
        and has_active_rerender_target(midi_path)
    )


def get_rerender_button_update(soundfont_choice=None, midi_path=None):
    """Build a button update for the current rerender availability."""
    return gr.update(interactive=rerender_available(soundfont_choice, midi_path))


def get_soundfont_status_message(soundfont_choice=None):
    """Build the status text for the current SoundFont and playback state."""
    selected_soundfont = get_selected_soundfont(soundfont_choice)
    playback_available, playback_error = is_playback_available(selected_soundfont)

    if playback_available and selected_soundfont:
        return f"Found {len(get_soundfont_choices())} SoundFonts. Selected {selected_soundfont}."

    return f"Audio unavailable. {playback_error or 'Check audio setup.'}"


def refresh_soundfont_controls(soundfont_choice=None, midi_path=None):
    """Refresh SoundFont UI controls from the filesystem."""
    return (
        get_soundfont_dropdown_update(soundfont_choice),
        get_rerender_button_update(soundfont_choice, midi_path),
        get_soundfont_status_message(soundfont_choice),
    )


def rewind_playback():
    """Rewind paused audio so the next Play starts from the beginning."""
    return gr.update(playback_position=0)
