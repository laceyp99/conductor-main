from pathlib import Path

from conductor_main import playback_controls


def test_get_selected_soundfont_prefers_requested_choice(monkeypatch):
    monkeypatch.setattr(
        playback_controls,
        "get_soundfont_choices",
        lambda: ["FM-Piano1 20190916.sf2", "custom.sf2"],
    )
    monkeypatch.setattr(
        playback_controls,
        "get_default_soundfont",
        lambda: str(Path("soundfonts") / "FM-Piano1 20190916.sf2"),
    )

    selected_soundfont = playback_controls.get_selected_soundfont("custom.sf2")

    assert selected_soundfont == "custom.sf2"


def test_refresh_soundfont_controls_updates_dropdown_choices(monkeypatch, tmp_path):
    midi_path = tmp_path / "active.mid"
    midi_path.write_bytes(b"midi")

    monkeypatch.setattr(
        playback_controls,
        "get_soundfont_choices",
        lambda: ["FM-Piano1 20190916.sf2", "new.sf2"],
    )
    monkeypatch.setattr(
        playback_controls, "get_selected_soundfont", lambda choice=None: "new.sf2"
    )
    monkeypatch.setattr(
        playback_controls,
        "is_playback_available",
        lambda soundfont_name=None: (True, None),
    )
    monkeypatch.setattr(playback_controls.gr, "update", lambda **kwargs: kwargs)

    dropdown_update, rerender_update, status_message = (
        playback_controls.refresh_soundfont_controls(
            "new.sf2",
            str(midi_path),
        )
    )

    assert dropdown_update["choices"] == ["FM-Piano1 20190916.sf2", "new.sf2"]
    assert dropdown_update["value"] == "new.sf2"
    assert rerender_update["interactive"] is True
    assert status_message == "Found 2 SoundFonts. Selected new.sf2."


def test_refresh_soundfont_controls_shows_concise_dependency_status(monkeypatch):
    monkeypatch.setattr(
        playback_controls,
        "get_soundfont_choices",
        lambda: ["FM-Piano1 20190916.sf2", "new.sf2"],
    )
    monkeypatch.setattr(
        playback_controls, "get_selected_soundfont", lambda choice=None: "new.sf2"
    )
    monkeypatch.setattr(
        playback_controls,
        "is_playback_available",
        lambda soundfont_name=None: (
            False,
            "FluidSynth is not installed or not in PATH",
        ),
    )
    monkeypatch.setattr(playback_controls.gr, "update", lambda **kwargs: kwargs)

    dropdown_update, rerender_update, status_message = (
        playback_controls.refresh_soundfont_controls("new.sf2", None)
    )

    assert dropdown_update["choices"] == ["FM-Piano1 20190916.sf2", "new.sf2"]
    assert dropdown_update["value"] == "new.sf2"
    assert rerender_update["interactive"] is False
    assert (
        status_message
        == "Audio unavailable. FluidSynth is not installed or not in PATH"
    )


def test_get_rerender_button_update_requires_active_midi(monkeypatch):
    monkeypatch.setattr(
        playback_controls, "get_selected_soundfont", lambda choice=None: "new.sf2"
    )
    monkeypatch.setattr(
        playback_controls,
        "is_playback_available",
        lambda soundfont_name=None: (True, None),
    )
    monkeypatch.setattr(playback_controls.gr, "update", lambda **kwargs: kwargs)

    rerender_update = playback_controls.get_rerender_button_update("new.sf2", None)

    assert rerender_update["interactive"] is False


def test_refresh_soundfont_controls_stays_disabled_after_active_delete(monkeypatch):
    monkeypatch.setattr(
        playback_controls,
        "get_soundfont_choices",
        lambda: ["FM-Piano1 20190916.sf2", "new.sf2"],
    )
    monkeypatch.setattr(
        playback_controls, "get_selected_soundfont", lambda choice=None: "new.sf2"
    )
    monkeypatch.setattr(
        playback_controls,
        "is_playback_available",
        lambda soundfont_name=None: (True, None),
    )
    monkeypatch.setattr(playback_controls.gr, "update", lambda **kwargs: kwargs)

    _, rerender_update, _ = playback_controls.refresh_soundfont_controls(
        "new.sf2", None
    )

    assert rerender_update["interactive"] is False
