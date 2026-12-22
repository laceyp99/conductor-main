import mido
import pytest

from conductor_main.visualization import empty_piano_roll, visualize_midi_plotly


def test_note_hover_keeps_start_and_duration_for_side_selection():
    midi = mido.MidiFile()
    midi.tracks.append(
        mido.MidiTrack(
            [
                mido.Message("note_on", note=60, velocity=100, time=480),
                mido.Message("note_off", note=60, time=480),
                mido.Message("note_on", note=62, velocity=79, time=6360),
                mido.Message("note_off", note=62, time=360),
            ]
        )
    )

    figure = visualize_midi_plotly(midi)
    notes = figure.data[0]
    assert list(notes.base) == [4, 61]
    assert list(notes.x) == [4, 3]
    assert list(notes.y) == [60, 62]
    assert "Bar 4, Beat 4.2" in notes.hovertext[1]
    assert "Duration: 3/16" in notes.hovertext[1]


def test_empty_piano_roll_shows_the_grid_without_notes():
    figure = empty_piano_roll()
    labels = [annotation.text for annotation in figure.layout.annotations]

    assert figure.data == ()
    assert labels[:4] == ["Bar 1", "Bar 2", "Bar 3", "Bar 4"]
    assert labels[4] == "No loop loaded"
    assert figure.layout.height == 400


def test_midi_without_notes_keeps_the_empty_grid_size():
    midi = mido.MidiFile()
    midi.tracks.append(mido.MidiTrack())

    figure = visualize_midi_plotly(midi)
    labels = [annotation.text for annotation in figure.layout.annotations]

    assert figure.data == ()
    assert labels[-1] == "No notes found"
    assert figure.layout.height == empty_piano_roll().layout.height


@pytest.mark.parametrize("release", ["note_off", "note_on"])
def test_overlapping_notes_release_on_their_own_channel(release):
    midi = mido.MidiFile(ticks_per_beat=480)
    midi.tracks.append(
        mido.MidiTrack(
            [
                mido.Message("note_on", channel=0, note=60, velocity=85),
                mido.Message("note_on", channel=1, note=60, velocity=120, time=120),
                mido.Message(release, channel=1, note=60, velocity=0, time=120),
                mido.Message("note_off", channel=0, note=60, time=120),
            ]
        )
    )

    figure = visualize_midi_plotly(midi)
    notes = figure.data[0]
    # At 480 ticks per beat, each sixteenth is 120 ticks.
    assert sorted(zip(notes.base, notes.x, strict=True)) == [(0, 3), (1, 1)]
    assert "Velocity: 85" in notes.hovertext[notes.base.index(0)]
    assert "Velocity: 120" in notes.hovertext[notes.base.index(1)]


def test_same_channel_repeats_release_oldest_first():
    midi = mido.MidiFile(ticks_per_beat=480)
    midi.tracks.append(
        mido.MidiTrack(
            [
                mido.Message("note_on", note=60, velocity=81),
                mido.Message("note_on", note=60, velocity=99, time=120),
                mido.Message("note_off", note=60, time=120),
                mido.Message("note_off", note=60, time=240),
            ]
        )
    )
    figure = visualize_midi_plotly(midi)
    assert figure.data[0].base == (0, 1)
    assert figure.data[0].x == (2, 3)
