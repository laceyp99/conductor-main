import asyncio
import time
from datetime import UTC
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace

import pytest
from conductor_core import AudioRenderingError, GenerationFailure, GenerationMetadata
from conductor_core import storage as core_storage
from conductor_core.errors import ProviderConnectionError
from conductor_core.music import get_model_info
from gradio.state_holder import SessionState

from conductor_main import app

PRODUCTION_HISTORY_STORE = app.HISTORY_STORE
# Core rejects requests for models it does not register under the provider.
OPENAI_MODEL = next(iter(get_model_info()["models"]["OpenAI"]))


@pytest.fixture(autouse=True)
def isolated_app_data(monkeypatch, tmp_path):
    """Keep UI callbacks away from personal history and saved prompts."""
    data_dir = tmp_path / "app-data"
    monkeypatch.setattr(app, "APP_DATA_DIR", data_dir)
    monkeypatch.setattr(
        app, "PROMPT_OVERRIDE_PATH", data_dir / "Prompts" / "loop gen.txt"
    )
    monkeypatch.setattr(
        app,
        "HISTORY_STORE",
        app.FilesystemArtifactStore(data_dir / "generations"),
    )


@pytest.fixture(autouse=True)
def isolated_ollama(monkeypatch):
    """Default to no local models; discovery tests override these fakes."""
    monkeypatch.setattr(app.ollama_api, "get_model_list", lambda request_timeout: [])
    monkeypatch.setattr(
        app.ollama_api, "get_model_status", lambda model, request_timeout: None
    )


def _write_binary_file(path: Path, content: bytes = b"data") -> Path:
    path.write_bytes(content)
    return path


def test_normalize_key_for_core_defaults_combined_black_keys_to_sharps():
    expected_keys = {
        "C#/Db": "C#",
        "D#/Eb": "D#",
        "F#/Gb": "F#",
        "G#/Ab": "G#",
        "A#/Bb": "A#",
        "C": "C",
    }

    assert {
        key: app.normalize_key_for_core(key) for key in expected_keys
    } == expected_keys


def test_normalize_key_for_ui_coerces_core_enharmonics_to_twelve_choices():
    expected_keys = {
        "C#": "C#/Db",
        "Db": "C#/Db",
        "D#": "D#/Eb",
        "F#": "F#/Gb",
        "G#": "G#/Ab",
        "A#": "A#/Bb",
        "C##": "D",
        "Gbb": "F",
        "B#": "C",
        "C": "C",
    }

    assert {
        key: app.normalize_key_for_ui(key) for key in expected_keys
    } == expected_keys
    assert app.normalize_key_for_ui("not-a-key") is None


def test_run_loop_passes_ui_configuration_to_core(monkeypatch, tmp_path):
    captured = {}
    midi_path = tmp_path / "loop.mid"
    midi_path.write_bytes(b"midi")
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)
    monkeypatch.setattr(app, "get_selected_soundfont", lambda choice=None: "custom.sf2")
    monkeypatch.setattr(app, "load_app_prompt_override", lambda: "override prompt")
    monkeypatch.setattr(app, "MidiFile", lambda path: "midi")
    monkeypatch.setattr(app, "visualize_midi_plotly", lambda midi: "viz")
    monkeypatch.setattr(app, "rerender_available", lambda choice, midi: False)
    monkeypatch.setattr(
        app, "get_soundfont_status_message", lambda choice: "Audio unavailable."
    )

    class FakeEngine:
        def __init__(self, config):
            captured["config"] = config

        def generate(self, request, progress_callback=None):
            captured["request"] = request
            if progress_callback:
                progress_callback(
                    SimpleNamespace(stage="provider_call", message="Generating MIDI...")
                )
            return SimpleNamespace(
                status="complete",
                midi_path=str(midi_path),
                audio_path=None,
                cost=0.25,
                generation_id="fixed_id",
                metadata=SimpleNamespace(soundfont=None),
                warnings=["Dropped 1 overlapping note."],
            )

    monkeypatch.setattr(app, "LoopGenerationEngine", FakeEngine)

    outputs = list(
        app.run_loop(
            key="F#/Gb",
            scale="Major",
            description="warm rhodes loop",
            temp=0.3,
            provider="OpenAI",
            model_choice=OPENAI_MODEL,
            use_thinking=False,
            effort="low",
            soundfont_choice="custom.sf2",
            openai_key=" openai-key ",
            gemini_key=" gemini-key ",
            claude_key=" claude-key ",
            openrouter_key=" openrouter-key ",
        )
    )

    final_output = outputs[-1]

    assert final_output[0] == str(midi_path)
    assert final_output[2] == "viz"
    assert final_output[3] == (
        "Dropped 1 overlapping note.\nAudio rendering was skipped. Audio unavailable."
    )
    assert captured["config"].prompt_override == "override prompt"
    assert captured["config"].provider_credentials.openai_api_key == "openai-key"
    assert captured["config"].provider_credentials.google_api_key == "gemini-key"
    assert captured["config"].provider_credentials.anthropic_api_key == "claude-key"
    assert (
        captured["config"].provider_credentials.openrouter_api_key == "openrouter-key"
    )
    assert captured["request"].provider == "OpenAI"
    assert captured["config"].max_generations is None
    assert captured["request"].effort == "low"
    assert captured["request"].ollama_num_ctx is None
    assert captured["request"].render_audio is False
    assert captured["request"].description == "warm rhodes loop"
    assert captured["request"].key == "F#"


def test_run_loop_reports_core_generation_errors(monkeypatch):
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)
    monkeypatch.setattr(app, "get_selected_soundfont", lambda choice=None: "custom.sf2")

    class FailingEngine:
        def __init__(self, config):
            pass

        def generate(self, request, progress_callback=None):
            raise ValueError("provider failed")

    monkeypatch.setattr(app, "LoopGenerationEngine", FailingEngine)

    outputs = list(
        app.run_loop(
            key="C",
            scale="Major",
            description="warm rhodes loop",
            temp=0.3,
            provider="OpenAI",
            model_choice=OPENAI_MODEL,
            use_thinking=False,
            effort="low",
            soundfont_choice="custom.sf2",
            openai_key="",
            gemini_key="",
            claude_key="",
            openrouter_key="",
        )
    )

    assert outputs[-1][3] == "provider failed"
    assert outputs[-1][4] == {"visible": False}


def test_run_loop_reports_a_loop_core_could_not_save(monkeypatch, capsys):
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)
    monkeypatch.setattr(app, "get_selected_soundfont", lambda choice=None: "custom.sf2")

    class UnsavedEngine:
        def __init__(self, config):
            pass

        def generate(self, request, progress_callback=None):
            return GenerationFailure(
                code="save_failed",
                error=OSError("disk full"),
                loop=None,
                messages=[],
                cost=0.25,
            )

    monkeypatch.setattr(app, "LoopGenerationEngine", UnsavedEngine)

    outputs = list(
        app.run_loop(
            key="C",
            scale="Major",
            description="warm rhodes loop",
            temp=0.3,
            provider="OpenAI",
            model_choice=OPENAI_MODEL,
            use_thinking=False,
            effort="low",
            soundfont_choice="custom.sf2",
            openai_key="",
            gemini_key="",
            claude_key="",
            openrouter_key="",
        )
    )

    final = outputs[-1]
    assert final[0] is None
    assert final[3] == "The loop was generated but could not be saved. disk full"
    assert final[4] == {"visible": False}
    assert final[6] is False
    assert "Total cost: 0.25" in capsys.readouterr().out


def test_run_loop_returns_without_waiting_out_the_poll_timeout(monkeypatch, tmp_path):
    midi_path = tmp_path / "loop.mid"
    midi_path.write_bytes(b"midi")
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)
    monkeypatch.setattr(app, "get_selected_soundfont", lambda choice=None: None)
    monkeypatch.setattr(app, "MidiFile", lambda path: "midi")
    monkeypatch.setattr(app, "visualize_midi_plotly", lambda midi: "viz")
    monkeypatch.setattr(app, "rerender_available", lambda choice, midi: False)
    monkeypatch.setattr(
        app, "get_soundfont_status_message", lambda choice: "Audio unavailable."
    )

    class QuickEngine:
        def __init__(self, config):
            pass

        def generate(self, request, progress_callback=None):
            progress_callback(SimpleNamespace(message="Saving MIDI..."))
            # Finish after the wait loop has consumed the event and is blocked again.
            time.sleep(0.05)
            return SimpleNamespace(
                status="complete",
                midi_path=str(midi_path),
                audio_path=None,
                cost=0,
                generation_id="fixed_id",
                metadata=SimpleNamespace(soundfont=None),
                warnings=[],
            )

    monkeypatch.setattr(app, "LoopGenerationEngine", QuickEngine)

    started = time.monotonic()
    outputs = list(
        app.run_loop(
            key="C",
            scale="Major",
            description="warm rhodes loop",
            temp=0.3,
            provider="OpenAI",
            model_choice=OPENAI_MODEL,
            use_thinking=False,
            effort="low",
            soundfont_choice=None,
            openai_key="",
            gemini_key="",
            claude_key="",
            openrouter_key="",
        )
    )

    # The old loop waited out the 0.5 s poll timeout after the last event.
    assert time.monotonic() - started < 0.4
    assert [output[3] for output in outputs[1:-1]] == ["Saving MIDI..."]
    assert outputs[-1][5] == "fixed_id"


def _run_saved_generation(monkeypatch, render, gr_request=None, during_call=None):
    """Run run_loop against a real saved generation with audio rendering faked.

    during_call, if given, runs inside the fake provider call.
    """
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)
    monkeypatch.setattr(app.gr, "skip", lambda: "skip")
    monkeypatch.setattr(app, "get_selected_soundfont", lambda choice=None: "custom.sf2")
    monkeypatch.setattr(app, "rerender_available", lambda choice, midi: True)
    monkeypatch.setattr(app, "MidiFile", lambda path: "midi")
    monkeypatch.setattr(app, "visualize_midi_plotly", lambda midi: "viz")
    outputs = []

    class SavingEngine:
        def __init__(self, config):
            pass

        def generate(self, request, progress_callback=None):
            if during_call:
                during_call()
            workspace = app.HISTORY_STORE.create_generation_workspace()
            _write_binary_file(Path(workspace.midi_path))
            metadata = app.HISTORY_STORE.finalize_generation(
                workspace,
                prompt=request.description,
                key=request.key,
                scale=request.scale,
                model=request.model,
                provider="Google",
                temperature=request.temperature,
            )
            return SimpleNamespace(
                status="complete",
                midi_path=metadata.midi_path,
                audio_path=None,
                cost=0,
                generation_id=metadata.id,
                metadata=metadata,
                warnings=[],
            )

    def record_render(midi_path, output_path, soundfont_name):
        # The generator is lazy, so outputs holds everything yielded so far.
        assert outputs[-1][0] == midi_path
        assert outputs[-1][2] == "viz"
        return render(midi_path, output_path, soundfont_name)

    monkeypatch.setattr(app, "LoopGenerationEngine", SavingEngine)
    monkeypatch.setattr(app, "midi_to_mp3", record_render)
    for output in app.run_loop(
        key="C",
        scale="Major",
        description="warm rhodes loop",
        temp=0.3,
        provider="OpenAI",
        model_choice=OPENAI_MODEL,
        use_thinking=False,
        effort="low",
        soundfont_choice="custom.sf2",
        openai_key="",
        gemini_key="",
        claude_key="",
        openrouter_key="",
        gr_request=gr_request,
    ):
        outputs.append(output)  # noqa: PERF402 - record_render reads it mid-run
    return outputs


def test_run_loop_shows_midi_before_rendering_and_saves_audio(monkeypatch):
    def render(midi_path, output_path, soundfont_name):
        return _write_binary_file(Path(output_path), b"rendered")

    outputs = _run_saved_generation(monkeypatch, render)

    midi_shown, final = outputs[-2], outputs[-1]
    generation_id = midi_shown[5]
    assert midi_shown[1] is None
    assert midi_shown[3] == "Rendering audio..."
    assert midi_shown[4] == {"visible": False}
    # Still running while audio renders, so a history load can say so.
    assert midi_shown[6] is True
    assert final[6] is False
    # Re-render and History update only once the generation is done.
    assert midi_shown[7:] == ("skip", "skip")
    assert final[7] == {"interactive": True}
    assert final[8]["value"] is None

    saved = app.get_generation(generation_id)
    assert final[0] == final[2] == final[5] == "skip"
    assert final[1] == saved.audio_path
    assert saved.soundfont == "custom.sf2"
    assert final[3] == ""
    assert Path(saved.audio_path).read_bytes() == b"rendered"


def test_run_loop_goes_quiet_once_a_newer_action_owns_the_view(monkeypatch):
    browser = SimpleNamespace(session_hash="session")

    def render(midi_path, output_path, soundfont_name):
        app.claim_view(browser)  # A History load while the audio renders.
        return _write_binary_file(Path(output_path), b"rendered")

    outputs = _run_saved_generation(monkeypatch, render, gr_request=browser)

    # The loaded loop keeps the screen, but the audio still saves to its own loop.
    # Gradio resends a generator's last update when it ends, so it must be a no-op.
    *_, midi_shown, last = outputs
    assert last == app.no_change(len(midi_shown))
    assert midi_shown[3] == "Rendering audio..."
    saved = app.get_generation(midi_shown[5])
    assert Path(saved.audio_path).read_bytes() == b"rendered"


@pytest.mark.parametrize("call_seconds", [0, 0.7])
def test_run_loop_goes_quiet_when_the_view_moves_on_during_the_provider_call(
    monkeypatch, call_seconds
):
    browser = SimpleNamespace(session_hash="session")

    def load_another_loop():
        app.claim_view(browser)
        # Past run_loop's 0.5 s poll, so the wait loop sees the change too.
        time.sleep(call_seconds)

    def render(midi_path, output_path, soundfont_name):
        raise AssertionError("audio renders only for the loop on screen")

    outputs = _run_saved_generation(
        monkeypatch, render, gr_request=browser, during_call=load_another_loop
    )

    # Only the "Working on it..." update reached the screen before the load,
    # and the last update, which Gradio resends, changes nothing.
    first, last = outputs
    assert first[3] == "Working on it..."
    assert last == app.no_change(len(first))


def test_provider_failure_after_the_view_moves_on_is_logged_once(monkeypatch, caplog):
    browser = SimpleNamespace(session_hash="session")

    def fail_after_a_load():
        app.claim_view(browser)
        raise ProviderConnectionError("Google", "provider unavailable")

    with caplog.at_level("WARNING", logger=app.logger.name):
        outputs = _run_saved_generation(
            monkeypatch, None, gr_request=browser, during_call=fail_after_a_load
        )
        # The worker thread logs the failure; give it a moment to land.
        for _ in range(50):
            if "provider unavailable" in caplog.text:
                break
            time.sleep(0.02)

    assert outputs[-1] == app.no_change(len(outputs[0]))
    failures = [r for r in caplog.records if "provider unavailable" in r.getMessage()]
    assert len(failures) == 1


@pytest.mark.parametrize(
    "error",
    [
        AudioRenderingError("FluidSynth timed out"),
        RuntimeError("Unable to allocate a unique audio file name"),
    ],
)
def test_run_loop_keeps_midi_shown_when_audio_rendering_fails(monkeypatch, error):
    def render(midi_path, output_path, soundfont_name):
        raise error

    outputs = _run_saved_generation(monkeypatch, render)

    generation_id = outputs[-2][5]
    final = outputs[-1]
    assert final[0] == final[2] == final[5] == "skip"
    assert final[1] is None
    assert final[3] == f"Audio rendering failed. {error}"
    assert app.get_generation(generation_id).audio_path is None


def test_run_loop_close_does_not_wait_for_in_flight_provider_call(monkeypatch):
    provider_started = Event()
    release_provider = Event()
    provider_finished = Event()
    close_finished = Event()

    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)
    monkeypatch.setattr(app, "get_selected_soundfont", lambda choice=None: "custom.sf2")

    class SlowEngine:
        def __init__(self, config):
            pass

        def generate(self, request, progress_callback=None):
            provider_started.set()
            release_provider.wait()
            provider_finished.set()

    monkeypatch.setattr(app, "LoopGenerationEngine", SlowEngine)
    generator = app.run_loop(
        key="C",
        scale="Major",
        description="warm rhodes loop",
        temp=0.3,
        provider="OpenAI",
        model_choice=OPENAI_MODEL,
        use_thinking=False,
        effort="low",
        soundfont_choice="custom.sf2",
        openai_key="",
        gemini_key="",
        claude_key="",
        openrouter_key="",
    )

    closer = None
    try:
        next(generator)
        next(generator)
        assert provider_started.wait(timeout=1)

        closer = Thread(target=lambda: (generator.close(), close_finished.set()))
        closer.start()

        assert close_finished.wait(timeout=1)
        assert not provider_finished.is_set()
    finally:
        release_provider.set()
        assert provider_finished.wait(timeout=1)
        if closer is not None:
            closer.join(timeout=1)


def test_get_selected_soundfont_prefers_requested_choice(monkeypatch):
    monkeypatch.setattr(
        app,
        "get_soundfont_choices",
        lambda: ["FM-Piano1 20190916.sf2", "custom.sf2"],
    )
    monkeypatch.setattr(
        app,
        "get_default_soundfont",
        lambda: str(Path("soundfonts") / "FM-Piano1 20190916.sf2"),
    )

    selected_soundfont = app.get_selected_soundfont("custom.sf2")

    assert selected_soundfont == "custom.sf2"


def test_default_model_is_the_newest_default_provider_model():
    model_info = app.get_model_info()
    newest_model = next(iter(model_info["models"][app.DEFAULT_PROVIDER]))

    settings = app.get_model_settings(app.DEFAULT_PROVIDER, None)

    assert settings["selected_model"] == newest_model


def test_core_legacy_generation_metadata_defaults_reasoning_to_none():
    metadata = GenerationMetadata.model_validate(
        {
            "id": "legacy",
            "timestamp": "2026-07-21T12:00:00Z",
            "prompt": "legacy prompt",
            "key": "C",
            "scale": "Major",
            "model": "legacy-model",
            "provider": "OpenAI",
            "temperature": 0.1,
            "midi_path": "loop.mid",
        }
    )

    assert metadata.use_thinking is None
    assert metadata.effort is None


def test_model_settings_use_core_supported_effort_values():
    model_info = app.get_model_info()

    for provider, models in model_info["models"].items():
        for model, metadata in models.items():
            effort_options = metadata.get("effort_options", [])
            if effort_options:
                settings = app.get_model_settings(provider, model)
                adds_none = (
                    metadata.get("thinking_off") == "disabled"
                    and "none" not in effort_options
                )

                assert settings["effort_options"] == (
                    ["none", *effort_options] if adds_none else effort_options
                )
                assert settings["effort_value"] == settings["effort_options"][0]


def test_model_settings_follow_core_reasoning_and_temperature_metadata():
    model_info = app.get_model_info()

    for provider, models in model_info["models"].items():
        for model, metadata in models.items():
            settings = app.get_model_settings(provider, model)
            thinking = metadata.get("extended_thinking", False)
            effort_options = metadata.get("effort_options") or []
            toggles = (
                thinking
                and not effort_options
                and metadata.get("thinking_off") == "disabled"
            )

            assert settings["show_effort"] == bool(thinking and effort_options)
            assert settings["show_thinking"] == toggles
            added_none = settings["effort_value"] == "none" and "none" not in (
                effort_options
            )
            # Only the toggle and the "none" Main adds send use_thinking=False.
            assert settings["thinking_value"] == (
                thinking and not toggles and not added_none
            )
            assert settings["show_temperature"] == metadata.get(
                "temperature_supported", True
            )


def test_model_settings_hide_reasoning_for_always_on_models_without_levels(
    monkeypatch,
):
    monkeypatch.setattr(
        app,
        "get_model_info",
        lambda: {
            "models": {
                "Google": {
                    "always-on": {
                        "extended_thinking": True,
                        "thinking_off": "lowest_effort",
                    }
                }
            }
        },
    )

    settings = app.get_model_settings("Google", "always-on")

    assert settings["show_thinking"] is False
    assert settings["show_effort"] is False
    assert settings["thinking_value"] is True


@pytest.mark.parametrize(
    "metadata",
    [
        {"extended_thinking": False},
        {"extended_thinking": True, "thinking_off": "disabled"},
        {"extended_thinking": True, "thinking_off": "lowest_effort"},
    ],
    ids=["no-reasoning", "toggle", "always-on"],
)
@pytest.mark.parametrize("switch_model", [False, True], ids=["initial", "switch"])
def test_hidden_effort_inputs_pass_gradio_preprocessing(
    monkeypatch, metadata, switch_model
):
    models = {"target-model": metadata}
    if switch_model:
        models = {
            "effort-model": {
                "extended_thinking": True,
                "effort_options": ["low", "high"],
                "thinking_off": "lowest_effort",
            },
            **models,
        }
    monkeypatch.setattr(app, "get_model_info", lambda: {"models": {"Google": models}})
    monkeypatch.setattr(app.ollama_api, "get_model_list", lambda request_timeout: [])
    monkeypatch.setattr(app, "load_history", list)
    monkeypatch.setattr(app, "get_selected_soundfont", lambda choice=None: None)
    monkeypatch.setattr(app, "get_soundfont_choices", list)
    monkeypatch.setattr(app, "rerender_available", lambda *args: False)
    monkeypatch.setattr(app, "get_soundfont_status_message", lambda *args: "disabled")
    demo = app.create_demo(playback_status=(False, "disabled"))
    state = SessionState(demo)
    generate = next(fn for fn in demo.fns.values() if fn.fn is app.run_loop)
    sync = next(fn for fn in demo.fns.values() if fn.fn is app.sync_controls_for_model)

    async def preprocess_controls():
        if switch_model:
            await demo.process_api(
                sync,
                ["Google", "target-model", True, "high", None, None, None],
                state=state,
            )
        effort = state[sync.outputs[3]._id]
        assert effort.visible is False
        assert effort.allow_custom_value is False
        inputs = [
            "C",
            "Major",
            "test loop",
            0.1,
            "Google",
            "target-model",
            False,
            effort.value,
            None,
            "",
            "",
            "",
            "",
            0,
        ]
        processed = await demo.preprocess_data(generate, inputs, state)
        assert processed[7] == "low"
        # The same hidden input must also allow subsequent model-control events.
        await demo.process_api(
            sync,
            ["Google", "target-model", False, effort.value, None, None, None],
            state=state,
        )

    asyncio.run(preprocess_controls())


def test_rapid_model_switches_ignore_a_stale_effort_dropdown(monkeypatch):
    effort_model = {
        "extended_thinking": True,
        "effort_options": ["low", "high", "max"],
        "thinking_off": "lowest_effort",
    }
    toggle_model = {"extended_thinking": True, "thinking_off": "disabled"}
    models = {"effort-model": effort_model, "toggle-a": toggle_model}
    models["toggle-b"] = toggle_model
    monkeypatch.setattr(app, "get_model_info", lambda: {"models": {"Google": models}})
    monkeypatch.setattr(app.ollama_api, "get_model_list", lambda request_timeout: [])
    monkeypatch.setattr(app, "load_history", list)
    demo = app.create_demo(playback_status=(False, "disabled"))
    state = SessionState(demo)
    sync_effort = next(
        fn for fn in demo.fns.values() if fn.fn is app.sync_controls_for_effort
    )
    sync_model = next(
        fn for fn in demo.fns.values() if fn.fn is app.sync_controls_for_model
    )
    effort_dropdown = sync_model.outputs[3]

    async def switch_twice_before_the_browser_catches_up():
        await demo.process_api(
            sync_effort,
            ["Google", "effort-model", True, "max", None, "effort", None],
            state=state,
        )
        await demo.process_api(
            sync_model,
            ["Google", "toggle-a", True, "max", None, "effort", None],
            state=state,
        )
        assert state[effort_dropdown._id].choices == [("low", "low")]
        # The browser still sends "max" from before the first switch returned.
        await demo.process_api(
            sync_model,
            ["Google", "toggle-b", False, "max", None, "toggle", None],
            state=state,
        )
        result = await demo.process_api(
            sync_model,
            ["Google", "effort-model", False, "low", None, "toggle", None],
            state=state,
        )
        return result["data"][3]

    # The remembered pick returns once a model supports it again.
    assert asyncio.run(switch_twice_before_the_browser_catches_up())["value"] == "max"


def test_model_settings_show_fixed_temperature_only_while_thinking(monkeypatch):
    monkeypatch.setattr(
        app,
        "get_model_info",
        lambda: {
            "models": {
                "Anthropic": {
                    "toggle-model": {
                        "extended_thinking": True,
                        "thinking_off": "disabled",
                        "thinking_fixed_temperature": 1.0,
                    }
                }
            }
        },
    )

    thinking = app.get_model_settings("Anthropic", "toggle-model", True)
    not_thinking = app.get_model_settings("Anthropic", "toggle-model", False)

    assert thinking["show_temperature"] is True
    assert thinking["temperature_value"] == 1.0
    assert thinking["temperature_interactive"] is False
    assert not_thinking["temperature_value"] == 0.1
    assert not_thinking["temperature_interactive"] is True


def test_effort_models_that_can_disable_thinking_offer_none(monkeypatch):
    monkeypatch.setattr(
        app,
        "get_model_info",
        lambda: {
            "models": {
                "Anthropic": {
                    "adaptive-model": {
                        "extended_thinking": True,
                        "effort_options": ["low", "high"],
                        "thinking_off": "disabled",
                        "thinking_fixed_temperature": 1.0,
                    },
                    "always-on-model": {
                        "extended_thinking": True,
                        "effort_options": ["low", "high"],
                        "thinking_off": "lowest_effort",
                    },
                }
            }
        },
    )

    off = app.get_model_settings("Anthropic", "adaptive-model")
    high = app.get_model_settings("Anthropic", "adaptive-model", effort="high")
    always_on = app.get_model_settings("Anthropic", "always-on-model")

    assert off["effort_options"] == ["none", "low", "high"]
    assert off["effort_value"] == "none"
    assert off["thinking_value"] is False
    assert off["temperature_interactive"] is True
    assert high["thinking_value"] is True
    assert high["temperature_value"] == 1.0
    assert high["temperature_interactive"] is False
    assert always_on["effort_options"] == ["low", "high"]
    assert always_on["thinking_value"] is True


def test_effort_sync_locks_fixed_temperature_and_keeps_slider_mounted(monkeypatch):
    monkeypatch.setattr(
        app,
        "get_model_info",
        lambda: {
            "models": {
                "Anthropic": {
                    "adaptive-model": {
                        "extended_thinking": True,
                        "effort_options": ["low", "high"],
                        "thinking_off": "disabled",
                        "thinking_fixed_temperature": 1.0,
                    },
                    "no-temperature-model": {
                        "extended_thinking": True,
                        "effort_options": ["low", "high"],
                        "thinking_off": "lowest_effort",
                        "temperature_supported": False,
                    },
                }
            }
        },
    )
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)

    _, temperature, thinking, effort, _, _, requested_effort = (
        app.sync_controls_for_effort(
            "Anthropic", "adaptive-model", False, "high", 0.4, "effort"
        )
    )
    _, off_temperature, off_thinking, _, _, _, _ = app.sync_controls_for_effort(
        "Anthropic", "adaptive-model", True, "none", 0.4, "effort"
    )
    _, hidden_temperature, _, _, _, _ = app.sync_controls_for_model(
        "Anthropic", "no-temperature-model", False, "none", 0.4, "effort"
    )

    assert temperature == {"visible": True, "value": 1.0, "interactive": False}
    assert thinking["value"] is True
    assert effort["value"] == "high"
    assert requested_effort == "high"
    # Unlocking restores the user's requested temperature, not a default.
    assert off_temperature == {"visible": True, "value": 0.4, "interactive": True}
    assert off_thinking["value"] is False
    assert hidden_temperature["visible"] == "hidden"


def test_model_switch_keeps_temperature_effort_and_toggle_choices(monkeypatch):
    monkeypatch.setattr(
        app,
        "get_model_info",
        lambda: {
            "models": {
                "Google": {
                    "effort-a": {
                        "extended_thinking": True,
                        "effort_options": ["low", "medium", "high"],
                        "thinking_off": "lowest_effort",
                    },
                    "effort-b": {
                        "extended_thinking": True,
                        "effort_options": ["low", "high"],
                        "thinking_off": "lowest_effort",
                    },
                    "toggle-a": {
                        "extended_thinking": True,
                        "thinking_off": "disabled",
                    },
                    "toggle-b": {
                        "extended_thinking": True,
                        "thinking_off": "disabled",
                    },
                }
            }
        },
    )
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)

    _, temperature, _, effort, control, _ = app.sync_controls_for_model(
        "Google", "effort-b", True, "high", 0.6, "effort"
    )
    _, _, _, missing_effort, _, _ = app.sync_controls_for_model(
        "Google", "effort-b", True, "medium", 0.6, "effort"
    )
    _, _, toggle_kept, _, _, _ = app.sync_controls_for_model(
        "Google", "toggle-b", True, "low", 0.6, "toggle"
    )
    # An effort model's hidden checkbox is True; it must not switch reasoning on.
    _, _, toggle_from_effort, _, _, _ = app.sync_controls_for_model(
        "Google", "toggle-a", True, "high", 0.6, "effort"
    )

    assert temperature["value"] == 0.6
    assert effort["value"] == "high"
    assert control == "effort"
    assert missing_effort["value"] == "low"
    assert toggle_kept["value"] is True
    assert toggle_from_effort["value"] is False


def test_provider_none_effort_keeps_thinking_on_for_core(monkeypatch):
    monkeypatch.setattr(
        app,
        "get_model_info",
        lambda: {
            "models": {
                "OpenAI": {
                    "openai-model": {
                        "extended_thinking": True,
                        "effort_options": ["none", "low"],
                        "thinking_off": "disabled",
                        "temperature_supported": False,
                    }
                }
            }
        },
    )

    settings = app.get_model_settings("OpenAI", "openai-model", effort="none")

    # Core's own "none" is an effort level, sent with use_thinking=True.
    assert settings["effort_value"] == "none"
    assert settings["thinking_value"] is True


def test_model_settings_inspect_only_the_selected_ollama_model(monkeypatch):
    inspected = []
    monkeypatch.setattr(
        app.ollama_api, "get_model_list", lambda request_timeout: ["gpt-oss", "qwen3"]
    )

    def get_model_status(model, request_timeout):
        assert request_timeout == 3.0
        inspected.append(model)
        return app.ollama_api.OllamaModelInspection(
            model,
            {
                "extended_thinking": True,
                "effort_options": ["low", "medium", "high"],
                "temperature_supported": True,
                "thinking_fixed_temperature": None,
                "thinking_off": "lowest_effort",
            },
            None,
        )

    monkeypatch.setattr(app.ollama_api, "get_model_status", get_model_status)

    settings = app.get_model_settings("Ollama", "gpt-oss")

    assert inspected == ["gpt-oss"]
    assert settings["show_effort"] is True
    assert settings["effort_options"] == ["low", "medium", "high"]
    assert settings["thinking_value"] is True
    assert settings["show_temperature"] is True


def test_model_settings_show_no_reasoning_for_uninspectable_ollama_model(
    monkeypatch,
):
    warnings = []
    monkeypatch.setattr(app.gr, "Warning", warnings.append)
    monkeypatch.setattr(
        app.ollama_api, "get_model_list", lambda request_timeout: ["llama3"]
    )
    monkeypatch.setattr(
        app.ollama_api,
        "get_model_status",
        lambda model, request_timeout: app.ollama_api.OllamaModelInspection(
            model, None, ProviderConnectionError("Ollama", "inspection unavailable")
        ),
    )

    settings = app.get_model_settings("Ollama", "llama3")

    assert settings["show_thinking"] is False
    assert settings["show_effort"] is False
    assert settings["thinking_value"] is False
    assert settings["show_temperature"] is True
    assert warnings == [
        "Ollama model inspection failed; reasoning controls are unavailable."
    ]


@pytest.mark.parametrize("effort_options", [None, ["low", "high"]])
def test_wired_reasoning_changes_reuse_session_snapshot(monkeypatch, effort_options):
    calls = []
    models = ["local-model"]

    def discover(request_timeout):
        assert request_timeout == 3.0
        calls.append("list")
        return list(models)

    def inspect(model, request_timeout):
        assert request_timeout == 3.0
        calls.append(model)
        return app.ollama_api.OllamaModelInspection(
            model,
            {
                "extended_thinking": True,
                "thinking_off": "disabled",
                "effort_options": effort_options,
                "thinking_fixed_temperature": 1.0,
            },
            None,
        )

    monkeypatch.setattr(app.ollama_api, "get_model_list", discover)
    monkeypatch.setattr(app.ollama_api, "get_model_status", inspect)
    monkeypatch.setattr(app, "load_history", list)
    demo = app.create_demo(playback_status=(False, "disabled"))
    sessions = [SessionState(demo), SessionState(demo)]
    callbacks = {fn.fn: fn for fn in demo.fns.values()}
    calls.clear()

    async def change_controls():
        provider = callbacks[app.sync_controls_for_provider]
        for state in sessions:
            await demo.process_api(
                provider, ["Ollama", False, None, None, None, None], state=state
            )
        assert calls == ["list", "local-model"] * 2
        assert (
            sessions[0][provider.outputs[5]._id]
            is not sessions[1][provider.outputs[5]._id]
        )
        state = sessions[0]
        callback = callbacks[
            app.sync_controls_for_effort
            if effort_options
            else app.sync_controls_for_thinking
        ]
        result = await demo.process_api(
            callback,
            ["Ollama", "local-model", True, "high", None, None, None],
            state=state,
        )
        assert result["data"][0] == {"__type__": "update"}
        assert result["data"][1]["value"] == 1.0
        assert calls == ["list", "local-model"] * 2
        # Selecting a model refreshes even when its name has not changed.
        models.append("new-model")
        refreshed = await demo.process_api(
            callbacks[app.sync_controls_for_model],
            ["Ollama", "local-model", True, None, None, None, None],
            state=state,
        )
        assert calls == ["list", "local-model"] * 3
        assert [choice[1] for choice in refreshed["data"][0]["choices"]] == models

    asyncio.run(change_controls())


@pytest.mark.parametrize(
    ("snapshot_provider", "snapshot_model"),
    [("Ollama", "old-model"), ("Google", "local-model")],
    ids=["model-mismatch", "provider-mismatch"],
)
def test_reasoning_change_refreshes_mismatched_snapshot(
    monkeypatch, snapshot_provider, snapshot_model
):
    calls = []

    def discover(request_timeout):
        assert request_timeout == 3.0
        calls.append("list")
        return ["local-model"]

    config = {
        "extended_thinking": True,
        "thinking_off": "disabled",
        "thinking_fixed_temperature": 1.0,
    }

    def inspect(model, request_timeout):
        assert request_timeout == 3.0
        calls.append(model)
        return app.ollama_api.OllamaModelInspection(model, config, None)

    monkeypatch.setattr(app.ollama_api, "get_model_list", discover)
    monkeypatch.setattr(app.ollama_api, "get_model_status", inspect)
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)
    stale_snapshot = {
        "provider": snapshot_provider,
        "model": snapshot_model,
        "choices": [(snapshot_model, snapshot_model)],
        "config": {},
    }

    model, temperature, thinking, _, _, snapshot = app.sync_controls_for_thinking(
        "Ollama", "local-model", True, "low", 0.4, "toggle", stale_snapshot
    )

    assert calls == ["list", "local-model"]
    assert model["value"] == "local-model"
    assert model["choices"] == [("local-model", "local-model")]
    assert snapshot["provider"] == "Ollama"
    assert snapshot["model"] == "local-model"
    assert snapshot["config"] == config
    assert temperature["value"] == 1.0
    assert thinking == {"visible": True, "value": True}


@pytest.mark.parametrize("failure", ["list", "inspect"])
def test_failed_snapshot_is_reused_until_selection_refresh(monkeypatch, failure):
    calls = []
    failed = True
    warnings = []

    def discover(request_timeout):
        assert request_timeout == 3.0
        calls.append("list")
        if failed and failure == "list":
            raise ProviderConnectionError("Ollama", "offline")
        return ["local-model"]

    def inspect(model, request_timeout):
        assert request_timeout == 3.0
        calls.append("inspect")
        if failed:
            raise ProviderConnectionError("Ollama", "offline")
        return app.ollama_api.OllamaModelInspection(
            model, {"extended_thinking": True, "thinking_off": "disabled"}, None
        )

    monkeypatch.setattr(app.ollama_api, "get_model_list", discover)
    monkeypatch.setattr(app.ollama_api, "get_model_status", inspect)
    monkeypatch.setattr(app.gr, "Warning", warnings.append)
    initial = app.sync_controls_for_model("Ollama", "local-model")
    snapshot = initial[5]
    expected = ["list"] if failure == "list" else ["list", "inspect"]
    assert calls == expected
    assert snapshot["config"] == {}
    failed = False
    app.sync_controls_for_thinking(
        "Ollama", snapshot["model"], True, "low", 0.4, None, snapshot
    )
    assert calls == expected
    assert len(warnings) == 1
    refreshed = app.sync_controls_for_model(
        "Ollama", "local-model", True, "low", 0.4, None, snapshot
    )
    assert calls == [*expected, "list", "inspect"]
    assert refreshed[5]["config"]["extended_thinking"] is True


def test_get_providers_does_not_inspect_every_ollama_model(monkeypatch):
    monkeypatch.setattr(
        app.ollama_api, "get_model_list", lambda request_timeout: ["llama3"]
    )
    monkeypatch.setattr(
        app.ollama_api,
        "get_ollama_status",
        lambda: (_ for _ in ()).throw(AssertionError("must not inspect models")),
    )

    assert app.get_providers()[-1] == "Ollama"


@pytest.mark.parametrize(
    "error", [ProviderConnectionError("Ollama", "offline"), ImportError("missing SDK")]
)
def test_ollama_listing_failure_keeps_cloud_providers_available(monkeypatch, error):
    warnings = []

    def unavailable(request_timeout):
        assert request_timeout == 3.0
        raise error

    monkeypatch.setattr(app.ollama_api, "get_model_list", unavailable)
    monkeypatch.setattr(app.gr, "Warning", warnings.append)

    assert app.get_providers() == list(app.get_model_info()["models"])
    assert app.get_models_for_provider("Ollama") == []
    assert warnings == ["Ollama discovery failed; check the service and SDK."]


def test_empty_ollama_catalog_does_not_report_discovery_failure(monkeypatch):
    warnings = []
    monkeypatch.setattr(app.ollama_api, "get_model_list", lambda request_timeout: [])
    monkeypatch.setattr(app.gr, "Warning", warnings.append)

    assert "Ollama" not in app.get_providers()
    assert app.get_models_for_provider("Ollama") == []
    assert warnings == []


@pytest.mark.parametrize(
    "error", [ProviderConnectionError("Ollama", "offline"), ImportError("missing SDK")]
)
def test_ollama_inspection_listing_failure_warns_without_guessing(monkeypatch, error):
    warnings = []

    def unavailable(model, request_timeout):
        assert request_timeout == 3.0
        raise error

    monkeypatch.setattr(app.ollama_api, "get_model_status", unavailable)
    monkeypatch.setattr(app.gr, "Warning", warnings.append)

    assert app.get_model_config("Ollama", "llama3") == {}
    assert warnings == ["Ollama discovery failed; check the service and SDK."]


def test_ollama_model_removed_between_listing_and_inspection(monkeypatch):
    warnings = []
    monkeypatch.setattr(
        app.ollama_api, "get_model_status", lambda model, request_timeout: None
    )
    monkeypatch.setattr(app.gr, "Warning", warnings.append)

    assert app.get_model_config("Ollama", "removed") == {}
    assert warnings == ["The selected Ollama model is no longer installed."]


def test_context_size_is_only_shown_for_ollama(monkeypatch):
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)

    assert app.sync_context_size_for_provider("Ollama") == {"visible": True}
    # The selection is kept; run_loop only sends it for Ollama.
    assert app.sync_context_size_for_provider("OpenAI") == {"visible": False}


def test_run_loop_passes_ollama_context_size_to_core(monkeypatch, tmp_path):
    captured = {}
    midi_path = _write_binary_file(tmp_path / "loop.mid")
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)
    monkeypatch.setattr(app, "get_selected_soundfont", lambda choice=None: None)
    monkeypatch.setattr(app, "MidiFile", lambda path: "midi")
    monkeypatch.setattr(app, "visualize_midi_plotly", lambda midi: "viz")

    class FakeEngine:
        def __init__(self, config):
            pass

        def generate(self, request, progress_callback=None):
            captured["request"] = request
            return SimpleNamespace(
                status="complete",
                midi_path=str(midi_path),
                audio_path=None,
                cost=0,
                generation_id="fixed_id",
                metadata=SimpleNamespace(soundfont=None),
                warnings=[],
            )

    monkeypatch.setattr(app, "LoopGenerationEngine", FakeEngine)

    list(
        app.run_loop(
            key="C",
            scale="Major",
            description="local loop",
            temp=0.3,
            provider="Ollama",
            model_choice="llama3",
            use_thinking=False,
            effort="low",
            soundfont_choice=None,
            openai_key="",
            gemini_key="",
            claude_key="",
            openrouter_key="",
            ollama_num_ctx=8192.0,
        )
    )

    assert captured["request"].ollama_num_ctx == 8192
    assert isinstance(captured["request"].ollama_num_ctx, int)

    list(
        app.run_loop(
            key="C",
            scale="Major",
            description="cloud loop",
            temp=0.3,
            provider="OpenAI",
            model_choice=OPENAI_MODEL,
            use_thinking=False,
            effort="low",
            soundfont_choice=None,
            openai_key="",
            gemini_key="",
            claude_key="",
            openrouter_key="",
            ollama_num_ctx=8192,
        )
    )

    assert captured["request"].ollama_num_ctx is None


def test_history_controls_restore_known_effort_model_exactly(monkeypatch):
    monkeypatch.setattr(
        app,
        "get_model_info",
        lambda: {
            "models": {
                "OpenAI": {
                    "reasoning-model": {
                        "extended_thinking": True,
                        "effort_options": ["low", "medium", "high"],
                        "thinking_off": "lowest_effort",
                        "temperature_supported": False,
                    }
                }
            }
        },
    )
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)

    updates = app.get_history_control_updates(
        SimpleNamespace(
            key="F#/Gb",
            scale="minor",
            prompt="restored prompt",
            provider="OpenAI",
            model="reasoning-model",
            temperature=0.7,
            use_thinking=True,
            effort="high",
        )
    )

    assert updates.key == {"value": "F#/Gb"}
    assert updates.scale == {"value": "minor"}
    assert updates.description == {"value": "restored prompt"}
    assert updates.provider["value"] == "OpenAI"
    assert updates.model["value"] == "reasoning-model"
    assert updates.temperature == {
        "visible": "hidden",
        "value": 0.7,
        "interactive": True,
    }
    assert updates.use_thinking == {"visible": False, "value": True}
    assert updates.effort == {
        "choices": ["low", "medium", "high"],
        "value": "high",
        "visible": True,
    }
    assert updates.warnings == ()


def test_history_controls_restore_thinking_off_effort_record_as_lowest_level(
    monkeypatch,
):
    monkeypatch.setattr(
        app,
        "get_model_info",
        lambda: {
            "models": {
                "OpenAI": {
                    "reasoning-model": {
                        "extended_thinking": True,
                        "effort_options": ["none", "low", "high"],
                        "thinking_off": "disabled",
                    }
                }
            }
        },
    )
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)

    updates = app.get_history_control_updates(
        SimpleNamespace(
            key="C",
            scale="Major",
            prompt="older generation",
            provider="OpenAI",
            model="reasoning-model",
            temperature=0.1,
            use_thinking=False,
            effort="high",
        )
    )

    assert updates.use_thinking == {"visible": False, "value": True}
    assert updates.effort["value"] == "none"
    assert updates.requested_temperature == 0.1
    assert updates.reasoning_control == "effort"
    assert updates.warnings == ()


def test_history_controls_warn_and_preserve_key_for_invalid_saved_value(monkeypatch):
    monkeypatch.setattr(
        app,
        "get_model_info",
        lambda: {
            "models": {
                "OpenAI": {
                    "known-model": {
                        "extended_thinking": False,
                        "effort_options": [],
                    }
                }
            }
        },
    )
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)

    updates = app.get_history_control_updates(
        SimpleNamespace(
            key="not-a-key",
            scale="Major",
            prompt="restored prompt",
            provider="OpenAI",
            model="known-model",
            temperature=0.5,
            use_thinking=False,
            effort="low",
        )
    )

    assert updates.key == {}
    assert updates.scale == {"value": "Major"}
    assert updates.description == {"value": "restored prompt"}
    assert updates.warnings == ("Unavailable key: 'not-a-key'.",)


def test_history_controls_restore_known_toggle_model_exactly(monkeypatch):
    monkeypatch.setattr(
        app,
        "get_model_info",
        lambda: {
            "models": {
                "Anthropic": {
                    "toggle-model": {
                        "extended_thinking": True,
                        "thinking_off": "disabled",
                        "thinking_fixed_temperature": 1.0,
                    }
                }
            }
        },
    )
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)

    updates = app.get_history_control_updates(
        SimpleNamespace(
            key="C",
            scale="Major",
            prompt="think deeply",
            provider="Anthropic",
            model="toggle-model",
            temperature=0.4,
            use_thinking=True,
            effort="low",
        )
    )

    assert updates.temperature == {
        "visible": True,
        "value": 1.0,
        "interactive": False,
    }
    assert updates.use_thinking == {"visible": True, "value": True}
    assert updates.effort == {"choices": ["low"], "value": "low", "visible": False}
    assert updates.warnings == ()


def test_history_controls_use_defaults_and_warn_for_legacy_reasoning(monkeypatch):
    monkeypatch.setattr(
        app,
        "get_model_info",
        lambda: {
            "models": {
                "Anthropic": {
                    "toggle-model": {"extended_thinking": True, "effort_options": []}
                }
            }
        },
    )
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)

    updates = app.get_history_control_updates(
        SimpleNamespace(
            key="C",
            scale="Major",
            prompt="legacy",
            provider="Anthropic",
            model="toggle-model",
            temperature=0.2,
            use_thinking=None,
            effort=None,
        )
    )

    assert updates.use_thinking == {"visible": True, "value": False}
    assert updates.effort == {"choices": ["low"], "value": "low", "visible": False}
    assert updates.warnings == ("Reasoning settings weren't saved; defaults applied.",)


@pytest.mark.parametrize("ollama_available", [True, False])
def test_cloud_history_keeps_available_providers(monkeypatch, ollama_available):
    monkeypatch.setattr(
        app, "get_model_info", lambda: {"models": {"Google": {"cloud-model": {}}}}
    )

    def discover_models(request_timeout):
        if not ollama_available:
            raise ProviderConnectionError("Ollama", "offline")
        return ["local-model"]

    monkeypatch.setattr(app.ollama_api, "get_model_list", discover_models)
    updates = app.get_history_control_updates(
        SimpleNamespace(
            key="C",
            scale="Major",
            prompt="cloud history",
            provider="Google",
            model="cloud-model",
            temperature=0.1,
            use_thinking=False,
            effort="low",
        )
    )

    expected_providers = ["Google", "Ollama"] if ollama_available else ["Google"]
    assert updates.provider["choices"] == expected_providers
    assert updates.provider["value"] == "Google"
    assert updates.model["value"] == "cloud-model"
    assert updates.warnings == ()


def test_history_controls_restore_installed_ollama_without_false_unavailable(
    monkeypatch,
):
    calls = []

    def discover(request_timeout):
        assert request_timeout == 3.0
        calls.append("list")
        return ["gemma4:e4b", "other:latest"]

    def inspect(model, request_timeout):
        assert request_timeout == 3.0
        calls.append(model)
        return app.ollama_api.OllamaModelInspection(
            model,
            {
                "extended_thinking": True,
                "effort_options": ["low", "medium", "high"],
            },
            None,
        )

    monkeypatch.setattr(
        app, "get_model_info", lambda: {"models": {"OpenAI": {"current-model": {}}}}
    )
    monkeypatch.setattr(
        app.ollama_api,
        "get_model_list",
        discover,
    )
    monkeypatch.setattr(
        app.ollama_api,
        "get_model_status",
        inspect,
    )
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)

    updates = app.get_history_control_updates(
        SimpleNamespace(
            key="C",
            scale="Major",
            prompt="local history",
            provider="Ollama",
            model="gemma4:e4b",
            temperature=0.5,
            use_thinking=True,
            effort="medium",
        )
    )

    assert updates.provider == {"choices": ["OpenAI", "Ollama"], "value": "Ollama"}
    assert updates.model == {
        "choices": [("gemma4:e4b", "gemma4:e4b"), ("other:latest", "other:latest")],
        "value": "gemma4:e4b",
    }
    assert updates.temperature == {"visible": True, "value": 0.5, "interactive": True}
    assert updates.use_thinking == {"visible": False, "value": True}
    assert updates.effort == {
        "choices": ["low", "medium", "high"],
        "value": "medium",
        "visible": True,
    }
    assert updates.warnings == ()
    assert calls == ["list", "gemma4:e4b"]
    app.sync_controls_for_effort(
        "Ollama", "gemma4:e4b", True, "high", 0.5, "effort", updates.model_snapshot
    )
    assert calls == ["list", "gemma4:e4b"]


def test_history_controls_mark_missing_ollama_model_only(monkeypatch):
    calls = []

    def discover(request_timeout):
        calls.append("list")
        return ["other:latest"]

    monkeypatch.setattr(
        app, "get_model_info", lambda: {"models": {"OpenAI": {"current-model": {}}}}
    )
    monkeypatch.setattr(
        app.ollama_api,
        "get_model_list",
        discover,
    )
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)

    updates = app.get_history_control_updates(
        SimpleNamespace(
            key="C",
            scale="Major",
            prompt="local",
            provider="Ollama",
            model="missing:latest",
            temperature=0.5,
            use_thinking=False,
            effort="low",
        )
    )

    assert updates.provider["choices"][-1] == "Ollama"
    assert updates.model["choices"][-1] == (
        "missing:latest (unavailable)",
        "missing:latest",
    )
    assert updates.warnings == ("Unavailable selection: Ollama / missing:latest.",)
    model, _, thinking, effort, _, snapshot = app.sync_controls_for_thinking(
        "Ollama", "missing:latest", True, "low", 0.5, None, updates.model_snapshot
    )
    assert calls == ["list"]
    assert model == {}
    assert snapshot["model"] == "missing:latest"
    assert thinking["visible"] is False
    assert effort["visible"] is False


def test_history_controls_preserve_ollama_when_service_unreachable(monkeypatch):
    monkeypatch.setattr(
        app, "get_model_info", lambda: {"models": {"OpenAI": {"current-model": {}}}}
    )

    def unavailable(request_timeout):
        raise ProviderConnectionError("Ollama", "offline")

    monkeypatch.setattr(app.ollama_api, "get_model_list", unavailable)
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)

    updates = app.get_history_control_updates(
        SimpleNamespace(
            key="C",
            scale="Major",
            prompt="local",
            provider="Ollama",
            model="gemma4:e4b",
            temperature=0.5,
            use_thinking=False,
            effort="low",
        )
    )

    assert updates.provider["choices"][-1] == ("Ollama (unavailable)", "Ollama")
    assert updates.model["choices"] == [("gemma4:e4b (unavailable)", "gemma4:e4b")]
    assert updates.warnings == (
        "Ollama discovery failed; check the service and SDK.",
        "Unavailable selection: Ollama / gemma4:e4b.",
    )


def test_history_store_uses_the_app_retention_policy():
    assert PRODUCTION_HISTORY_STORE.max_generations is None


def test_prompt_override_uses_the_app_data_directory(monkeypatch, tmp_path):
    override_path = tmp_path / "Prompts" / "loop gen.txt"
    monkeypatch.setattr(app, "PROMPT_OVERRIDE_PATH", override_path)

    assert app.load_app_prompt_override() is None
    assert app.save_prompts("standalone override").startswith(
        "Prompts saved successfully"
    )
    assert override_path.read_text(encoding="utf-8") == "standalone override"
    assert app.load_app_prompt_override() == "standalone override"


def test_save_prompts_preserves_override_on_partial_write_failure(
    monkeypatch, tmp_path
):
    override_path = tmp_path / "loop gen.txt"
    override_path.write_text("old prompt", encoding="utf-8")
    monkeypatch.setattr(app, "PROMPT_OVERRIDE_PATH", override_path)
    named_temporary_file = app.tempfile.NamedTemporaryFile

    def failing_temporary_file(*args, **kwargs):
        prompt_file = named_temporary_file(*args, **kwargs)
        write = prompt_file.write

        def fail_write(text):
            write(text[:3])
            raise OSError("partial write failed")

        monkeypatch.setattr(prompt_file, "write", fail_write)
        return prompt_file

    monkeypatch.setattr(app.tempfile, "NamedTemporaryFile", failing_temporary_file)

    with pytest.raises(OSError, match="partial write failed"):
        app.save_prompts("new prompt")

    assert override_path.read_text(encoding="utf-8") == "old prompt"
    assert list(tmp_path.iterdir()) == [override_path]


def test_save_prompts_preserves_override_on_replace_failure(monkeypatch, tmp_path):
    override_path = tmp_path / "loop gen.txt"
    override_path.write_text("old prompt", encoding="utf-8")
    monkeypatch.setattr(app, "PROMPT_OVERRIDE_PATH", override_path)

    def fail_replace(source, destination):
        assert Path(source).read_text(encoding="utf-8") == "new prompt"
        raise OSError("replacement failed")

    monkeypatch.setattr(Path, "replace", fail_replace)

    with pytest.raises(OSError, match="replacement failed"):
        app.save_prompts("new prompt")

    assert override_path.read_text(encoding="utf-8") == "old prompt"
    assert list(tmp_path.iterdir()) == [override_path]


def test_save_prompts_promotes_closed_complete_file(monkeypatch, tmp_path):
    override_path = tmp_path / "loop gen.txt"
    override_path.write_text("old prompt", encoding="utf-8")
    monkeypatch.setattr(app, "PROMPT_OVERRIDE_PATH", override_path)
    replace = Path.replace

    def check_replace(source, destination):
        assert Path(source).parent == override_path.parent
        assert app.load_app_prompt_override() == "old prompt"
        assert Path(source).read_text(encoding="utf-8") == "new prompt ♫"
        replace(source, destination)

    monkeypatch.setattr(Path, "replace", check_replace)

    assert app.save_prompts("new prompt ♫").startswith("Prompts saved successfully")
    assert app.load_app_prompt_override() == "new prompt ♫"
    assert list(tmp_path.iterdir()) == [override_path]


def test_rerender_current_audio_skips_existing_matching_soundfont(
    monkeypatch, saved_audio_generation
):
    gen = saved_audio_generation
    monkeypatch.setattr(app, "get_selected_soundfont", lambda choice=None: "old.sf2")

    def fail_render(*args, **kwargs):
        raise AssertionError(
            "midi_to_mp3 should not be called when the audio is already current"
        )

    monkeypatch.setattr(app, "midi_to_mp3", fail_render)

    assert app.rerender_current_audio("old.sf2", gen.id) == (
        app.gr.skip(),
        "Audio already rendered with old.sf2.",
    )


@pytest.mark.parametrize("generation_id", [None, "20990101_000000_000000"])
def test_rerender_current_audio_requires_saved_generation(monkeypatch, generation_id):
    monkeypatch.setattr(app, "get_selected_soundfont", lambda choice=None: "custom.sf2")

    def fail_render(*args, **kwargs):
        raise AssertionError("only saved generations are rendered")

    monkeypatch.setattr(app, "midi_to_mp3", fail_render)

    assert app.rerender_current_audio("custom.sf2", generation_id) == (
        app.gr.skip(),
        "No saved generation to re-render.",
    )


@pytest.fixture
def saved_audio_generation():
    workspace = app.HISTORY_STORE.create_generation_workspace()
    _write_binary_file(Path(workspace.midi_path))
    _write_binary_file(Path(workspace.audio_path), b"old audio")
    return app.HISTORY_STORE.finalize_generation(
        workspace,
        prompt="saved prompt",
        key="C",
        scale="minor",
        model=next(iter(app.get_model_info()["models"]["Google"])),
        provider="Google",
        temperature=0.1,
        soundfont="old.sf2",
    )


def test_rerender_current_audio_renders_the_saved_midi_of_the_active_generation(
    monkeypatch, saved_audio_generation
):
    gen = saved_audio_generation
    rendered_midi = []

    monkeypatch.setattr(app, "get_selected_soundfont", lambda choice=None: "custom.sf2")

    def render(midi_path, output_path, soundfont_name):
        rendered_midi.append(midi_path)
        assert output_path != gen.audio_path
        assert Path(gen.audio_path).read_bytes() == b"old audio"
        assert app.get_generation(gen.id).soundfont == "old.sf2"
        _write_binary_file(Path(output_path), b"rendered")
        return output_path

    monkeypatch.setattr(app, "midi_to_mp3", render)

    rerendered_audio_path, status = app.rerender_current_audio("custom.sf2", gen.id)

    saved = app.get_generation(gen.id)
    # The MIDI comes from the saved generation, never from the on-screen file.
    assert rendered_midi == [gen.midi_path]
    assert rerendered_audio_path == saved.audio_path
    assert Path(rerendered_audio_path).name.startswith("loop-")
    assert status == "Rendered audio with custom.sf2."
    assert Path(rerendered_audio_path).read_bytes() == b"rendered"
    assert not Path(gen.audio_path).exists()
    assert saved.soundfont == "custom.sf2"


def test_rerender_result_is_dropped_once_a_newer_action_owns_the_view(
    monkeypatch, saved_audio_generation
):
    gen = saved_audio_generation
    browser = SimpleNamespace(session_hash="session")
    monkeypatch.setattr(app, "get_selected_soundfont", lambda choice=None: "custom.sf2")

    def render(midi_path, output_path, soundfont_name):
        app.claim_view(browser)  # A History load or Generate mid-render.
        return _write_binary_file(Path(output_path), b"rendered")

    monkeypatch.setattr(app, "midi_to_mp3", render)

    assert app.rerender_current_audio("custom.sf2", gen.id, browser) == (
        app.gr.skip(),
        app.gr.skip(),
    )
    saved = app.get_generation(gen.id)
    assert Path(saved.audio_path).read_bytes() == b"rendered"


def test_stop_waiting_and_history_loads_take_over_the_view():
    browser = SimpleNamespace(session_hash="session")
    generation = app.claim_view(browser)

    app.stop_waiting(browser)
    assert not app.owns_view(browser, generation)

    generation = app.claim_view(browser)
    next(app.select_history_item(None, request=browser))
    assert not app.owns_view(browser, generation)


def test_history_load_stays_off_screen_once_generate_takes_over(monkeypatch):
    browser = SimpleNamespace(session_hash="session")
    monkeypatch.setattr(app, "load_history_item", lambda gen_id: ("loaded",) * 19)
    load = app.select_history_item("gen_1", generation_running=True, request=browser)

    paused = next(load)
    app.claim_view(browser)  # Generate clicked while the loop loads

    # Gradio resends a generator's last update when it ends, so it must be a no-op.
    assert list(load) == [app.no_change(len(paused))]


def test_rerender_current_audio_reports_and_logs_core_rendering_error(
    monkeypatch, caplog, saved_audio_generation
):
    gen = saved_audio_generation

    monkeypatch.setattr(app, "get_selected_soundfont", lambda choice=None: "custom.sf2")

    def fail_render(*args, **kwargs):
        _write_binary_file(Path(kwargs["output_path"]), b"partial render")
        raise AudioRenderingError("FluidSynth timed out")

    monkeypatch.setattr(app, "midi_to_mp3", fail_render)

    with caplog.at_level("WARNING", logger=app.logger.name):
        result = app.rerender_current_audio("custom.sf2", gen.id)

    # The player keeps whatever it shows; the status may never be seen if the
    # user loads another loop first, so the failure is logged too.
    assert result == (app.gr.skip(), "FluidSynth timed out")
    assert f"Re-render of {gen.id} failed: FluidSynth timed out" in caplog.text
    assert Path(gen.audio_path).read_bytes() == b"old audio"
    assert app.get_generation(gen.id).soundfont == "old.sf2"


@pytest.mark.parametrize(
    "failure", [OSError("commit failed"), app.AudioUpdateInProgressError("busy")]
)
def test_rerender_current_audio_preserves_state_on_store_failure(
    monkeypatch, saved_audio_generation, failure
):
    gen = saved_audio_generation
    monkeypatch.setattr(app, "get_selected_soundfont", lambda choice=None: "custom.sf2")
    monkeypatch.setattr(app, "is_playback_available", lambda choice=None: (True, None))

    def fail_stage(gen_id):
        raise failure

    monkeypatch.setattr(app.HISTORY_STORE, "stage_generation_audio", fail_stage)
    assert app.rerender_current_audio("custom.sf2", gen.id) == (
        app.gr.skip(),
        str(failure),
    )
    assert (
        app.get_rerender_button_update("custom.sf2", gen.midi_path)["interactive"]
        is True
    )


@pytest.mark.parametrize("rollback_fails", [False, True])
def test_rerender_commit_failure_keeps_current_audio(
    monkeypatch, saved_audio_generation, rollback_fails
):
    gen = saved_audio_generation
    monkeypatch.setattr(app, "get_selected_soundfont", lambda choice=None: "custom.sf2")
    monkeypatch.setattr(
        app,
        "midi_to_mp3",
        lambda midi_path, output_path, soundfont_name: _write_binary_file(
            Path(output_path), b"rendered"
        ),
    )

    replace = core_storage.os.replace
    unlink = core_storage.os.unlink

    def fail_promotion(source, destination):
        if Path(destination).name == "metadata.json":
            raise OSError("metadata promotion failed")
        return replace(source, destination)

    def fail_rollback(path, *args, **kwargs):
        if rollback_fails and Path(path).name.startswith("loop-"):
            raise OSError("audio rollback failed")
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(core_storage.os, "replace", fail_promotion)
    monkeypatch.setattr(core_storage.os, "unlink", fail_rollback)
    message = (
        "Re-render could not be saved (metadata promotion failed). "
        "Kept the current audio."
        if rollback_fails
        else "metadata promotion failed"
    )
    assert app.rerender_current_audio("custom.sf2", gen.id) == (
        app.gr.skip(),
        message,
    )
    assert Path(gen.audio_path).read_bytes() == b"old audio"
    assert app.get_generation(gen.id).soundfont == "old.sf2"

    loaded = app.load_history_item(gen.id)
    assert loaded[1] == gen.audio_path
    assert app.loaded_history_status(gen.id) == ("Loaded generation.", False)

    # A failed commit does not block the next re-render.
    monkeypatch.setattr(core_storage.os, "replace", replace)
    monkeypatch.setattr(core_storage.os, "unlink", unlink)
    rerendered, status = app.rerender_current_audio("custom.sf2", gen.id)
    assert status == "Rendered audio with custom.sf2."
    assert app.get_generation(gen.id).soundfont == "custom.sf2"
    assert Path(rerendered).read_bytes() == b"rendered"


def test_load_history_item_warns_when_saved_soundfont_is_missing(monkeypatch, tmp_path):
    midi_path = _write_binary_file(tmp_path / "loop.mid")
    audio_path = _write_binary_file(tmp_path / "loop.mp3")
    google_model = next(iter(app.get_model_info()["models"]["Google"]))

    monkeypatch.setattr(
        app, "get_soundfont_choices", lambda: ["FM-Piano1 20190916.sf2", "new.sf2"]
    )
    monkeypatch.setattr(
        app,
        "get_default_soundfont",
        lambda: str(Path("soundfonts") / "FM-Piano1 20190916.sf2"),
    )
    monkeypatch.setattr(
        app,
        "get_generation",
        lambda gen_id: SimpleNamespace(
            midi_path=str(midi_path),
            audio_path=str(audio_path),
            soundfont="missing.sf2",
            id=gen_id,
            key="C#",
            scale="minor",
            prompt="saved prompt",
            provider="Google",
            model=google_model,
            temperature=0.6,
            use_thinking=False,
            effort="low",
        ),
    )
    monkeypatch.setattr(app, "MidiFile", lambda path: object())
    monkeypatch.setattr(app, "visualize_midi_plotly", lambda midi: "viz")
    monkeypatch.setattr(
        app, "is_playback_available", lambda soundfont_name=None: (True, None)
    )
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)

    (
        loaded_midi_path,
        loaded_audio_path,
        dropdown_update,
        visualization,
        error_message,
        generation_id,
        rerender_update,
        key_update,
        scale_update,
        description_update,
        provider_update,
        model_update,
        temperature_update,
        thinking_update,
        effort_update,
        requested_temperature,
        requested_effort,
        reasoning_control,
        _model_snapshot,
    ) = app.load_history_item("gen_1")

    assert loaded_midi_path == str(midi_path)
    assert loaded_audio_path == str(audio_path)
    assert dropdown_update["value"] == "FM-Piano1 20190916.sf2"
    assert visualization == "viz"
    assert error_message == "Missing SoundFont: missing.sf2."
    assert generation_id == "gen_1"
    assert rerender_update["interactive"] is True
    assert key_update["value"] == "C#/Db"
    assert scale_update["value"] == "minor"
    assert description_update["value"] == "saved prompt"
    assert provider_update["value"] == "Google"
    assert model_update["value"] == google_model
    assert temperature_update["value"] == 0.6
    assert thinking_update["value"] is True
    assert effort_update["value"] == effort_update["choices"][0]
    assert requested_temperature == 0.6
    assert requested_effort == effort_update["value"]
    assert reasoning_control == "effort"


NO_AUDIO_NOTICE = "No saved audio."
RERENDER_HINT = "No saved audio. Click Re-render Audio to create it."


@pytest.mark.parametrize(
    ("audio_state", "soundfonts", "playback_error", "expected_notice"),
    [
        ("deleted", ["old.sf2"], None, RERENDER_HINT),
        ("never-rendered", ["old.sf2"], None, RERENDER_HINT),
        (
            "deleted",
            [],
            "No SoundFont selected.",
            "No saved audio. Audio unavailable. No SoundFont selected.",
        ),
        (
            "deleted",
            ["old.sf2"],
            "FFmpeg not found.",
            "No saved audio. Audio unavailable. FFmpeg not found.",
        ),
        ("present", ["old.sf2"], None, None),
    ],
    ids=[
        "deleted-mp3",
        "never-rendered",
        "no-soundfont",
        "no-playback",
        "audio-present",
    ],
)
def test_load_history_item_reports_missing_audio_from_real_store(
    monkeypatch,
    saved_audio_generation,
    audio_state,
    soundfonts,
    playback_error,
    expected_notice,
):
    generation = saved_audio_generation
    if audio_state == "deleted":
        Path(generation.audio_path).unlink()
    elif audio_state == "never-rendered":
        workspace = app.HISTORY_STORE.create_generation_workspace()
        _write_binary_file(Path(workspace.midi_path))
        generation = app.HISTORY_STORE.finalize_generation(
            workspace,
            prompt="no audio",
            key="C",
            scale="minor",
            model=generation.model,
            provider="Google",
            temperature=0.1,
            audio_render_succeeded=False,
        )

    monkeypatch.setattr(app, "get_soundfont_choices", lambda: soundfonts)
    monkeypatch.setattr(app, "get_default_soundfont", lambda: "old.sf2")
    monkeypatch.setattr(
        app,
        "is_playback_available",
        lambda soundfont_name=None: (playback_error is None, playback_error),
    )
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)

    result = app.load_history_item(generation.id)
    status = result[4]

    if expected_notice is None:
        assert result[1] == generation.audio_path
        assert NO_AUDIO_NOTICE not in status
    else:
        assert result[1] is None
        assert status.endswith(expected_notice)


def test_load_history_item_error_paths_preserve_parameter_controls(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)
    monkeypatch.setattr(app, "get_soundfont_choices", list)
    monkeypatch.setattr(app, "get_default_soundfont", lambda: None)
    monkeypatch.setattr(
        app, "is_playback_available", lambda soundfont_name=None: (False, None)
    )

    monkeypatch.setattr(app, "get_generation", lambda gen_id: None)
    no_selection = app.load_history_item(None)
    not_found = app.load_history_item("missing")

    monkeypatch.setattr(
        app,
        "get_generation",
        lambda gen_id: SimpleNamespace(
            midi_path=str(tmp_path / "missing.mid"),
            soundfont=None,
        ),
    )
    missing_midi = app.load_history_item("missing-midi")

    for result in (no_selection, not_found, missing_midi):
        assert len(result) == 19
        assert result[-12:] == ({},) * 12


def test_refresh_soundfont_controls_updates_dropdown_choices(monkeypatch):
    midi_path = _write_binary_file(Path("active.mid"))

    monkeypatch.setattr(
        app, "get_soundfont_choices", lambda: ["FM-Piano1 20190916.sf2", "new.sf2"]
    )
    monkeypatch.setattr(app, "get_selected_soundfont", lambda choice=None: "new.sf2")
    monkeypatch.setattr(
        app, "is_playback_available", lambda soundfont_name=None: (True, None)
    )
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)

    try:
        dropdown_update, rerender_update, status_message = (
            app.refresh_soundfont_controls(
                "new.sf2",
                str(midi_path),
            )
        )

        assert dropdown_update["choices"] == ["FM-Piano1 20190916.sf2", "new.sf2"]
        assert dropdown_update["value"] == "new.sf2"
        assert rerender_update["interactive"] is True
        assert status_message == "Found 2 SoundFonts. Selected new.sf2."
    finally:
        midi_path.unlink(missing_ok=True)


def test_refresh_soundfont_controls_shows_concise_dependency_status(monkeypatch):
    monkeypatch.setattr(
        app, "get_soundfont_choices", lambda: ["FM-Piano1 20190916.sf2", "new.sf2"]
    )
    monkeypatch.setattr(app, "get_selected_soundfont", lambda choice=None: "new.sf2")
    monkeypatch.setattr(
        app,
        "is_playback_available",
        lambda soundfont_name=None: (
            False,
            "FluidSynth is not installed or not in PATH",
        ),
    )
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)

    dropdown_update, rerender_update, status_message = app.refresh_soundfont_controls(
        "new.sf2", None
    )

    assert dropdown_update["choices"] == ["FM-Piano1 20190916.sf2", "new.sf2"]
    assert dropdown_update["value"] == "new.sf2"
    assert rerender_update["interactive"] is False
    assert (
        status_message
        == "Audio unavailable. FluidSynth is not installed or not in PATH"
    )


def test_get_rerender_button_update_requires_active_midi(monkeypatch):
    monkeypatch.setattr(app, "get_selected_soundfont", lambda choice=None: "new.sf2")
    monkeypatch.setattr(
        app, "is_playback_available", lambda soundfont_name=None: (True, None)
    )
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)

    rerender_update = app.get_rerender_button_update("new.sf2", None)

    assert rerender_update["interactive"] is False


def test_history_choices_show_context_in_newest_first_order(monkeypatch):
    from datetime import datetime, timedelta, timezone

    class FixedOffsetTimestamp(datetime):
        # Pin the "local" timezone to UTC-5 so the test is host-independent.
        def astimezone(self, tz=None):
            return super().astimezone(tz or timezone(timedelta(hours=-5)))

    entries = [
        SimpleNamespace(
            id=identifier,
            timestamp=FixedOffsetTimestamp(2026, 1, day, 12, 0, tzinfo=UTC),
            prompt="similar prompt " + identifier,
            key="C",
            scale="Major",
            model="model-a",
            provider="OpenAI",
            use_thinking=None,
            effort=None,
        )
        for identifier, day in [("new", 2), ("old", 1)]
    ]
    monkeypatch.setattr(app, "load_history", lambda: entries)
    choices = app.get_history_choices()

    assert [value for _, value in choices] == ["new", "old"]
    assert choices[0][0] == "C Major · Jan 02, 07:00 AM\nmodel-a\nsimilar prompt new"


def test_history_labels_keep_prompt_on_one_bounded_line(monkeypatch):
    from datetime import datetime

    entry = SimpleNamespace(
        id="gen",
        timestamp=datetime(2026, 1, 2, 12, 0, tzinfo=UTC),
        prompt="first line\n\nsecond\tline " + "x" * 200,
        key="C",
        scale="Major",
        model="model-a",
        provider="OpenAI",
        use_thinking=None,
        effort=None,
    )
    monkeypatch.setattr(app, "load_history", lambda: [entry])

    _, model, prompt = app.get_history_choices()[0][0].split("\n")

    assert model == "model-a"
    assert prompt.startswith("first line second line x")
    assert prompt.endswith("...")
    assert len(prompt) == app.HISTORY_PROMPT_MAX_CHARS + len("...")


def test_refresh_history_preserves_only_existing_selection(monkeypatch):
    monkeypatch.setattr(app, "get_history_choices", lambda: [("first", "gen_1")])
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)

    assert app.refresh_history("gen_1")["value"] == "gen_1"
    assert app.refresh_history()["value"] is None
    assert app.refresh_history("missing")["value"] is None
    assert app.toggle_history_sidebar(False, "gen_1")[3]["value"] == "gen_1"
    assert app.toggle_history_sidebar(False, "missing")[3]["value"] is None


def test_hiding_history_leaves_the_list_and_selection_untouched(monkeypatch):
    monkeypatch.setattr(
        app,
        "get_history_choices",
        lambda: (_ for _ in ()).throw(AssertionError("must not reload on hide")),
    )
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)

    assert app.toggle_history_sidebar(True, "gen_1")[3] == {}


def test_toggling_history_cancels_a_pending_delete(monkeypatch):
    monkeypatch.setattr(app, "get_history_choices", lambda: [("first", "gen_1")])
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)

    for is_visible in (True, False):
        assert app.toggle_history_sidebar(
            is_visible, "gen_1", app.DELETE_CONFIRMATION_PROMPT
        )[4:] == ({"visible": True}, {"visible": False}, "")
        assert (
            app.toggle_history_sidebar(is_visible, "gen_1", "Loaded generation.")[-1]
            == {}
        )


def test_delete_requires_confirmation_and_clears_loaded_artifacts(
    monkeypatch, tmp_path
):
    midi_path = _write_binary_file(tmp_path / "loop.mid")
    deleted = []
    monkeypatch.setattr(
        app, "delete_generation", lambda gen_id: deleted.append(gen_id) or True
    )
    monkeypatch.setattr(app, "get_history_choices", lambda: [("remaining", "gen_2")])
    monkeypatch.setattr(app, "get_selected_soundfont", lambda choice=None: "new.sf2")
    monkeypatch.setattr(
        app, "is_playback_available", lambda soundfont_name=None: (True, None)
    )
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)

    assert app.show_delete_confirmation("gen_1")[:2] == (
        {"visible": False},
        {"visible": True},
    )
    assert app.cancel_delete_confirmation()[:2] == (
        {"visible": True},
        {"visible": False},
    )
    assert app.hide_delete_confirmation() == (
        {"visible": True},
        {"visible": False},
    )
    assert deleted == []
    result = app.delete_history_item(
        "gen_1",
        current_generation_id="gen_1",
        soundfont_choice="new.sf2",
        midi_path=str(midi_path),
    )

    assert deleted == ["gen_1"]
    assert result[0] == {"choices": [("remaining", "gen_2")], "value": None}
    assert result[1] == "Deleted generation"
    assert result[2:4] == ({"visible": True}, {"visible": False})
    assert result[4:6] == (None, None)
    assert result[6] == app.empty_piano_roll()
    assert result[7] is None
    assert result[8]["interactive"] is False

    # Deleting another generation leaves the active one's state untouched rather
    # than writing back the value read when the callback started.
    other = app.delete_history_item(
        "gen_2",
        current_generation_id="gen_1",
        soundfont_choice="new.sf2",
        midi_path=str(midi_path),
    )
    assert other[4:7] == ({}, {}, {})
    assert other[7] == app.gr.skip()


def test_history_empty_and_missing_selection(monkeypatch):
    monkeypatch.setattr(app, "load_history", list)
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)

    assert app.get_history_choices() == []
    assert app.refresh_history("missing")["value"] is None
    assert app.show_delete_confirmation(None)[:2] == (
        {"visible": True},
        {"visible": False},
    )
    assert app.load_history_item(None)[4] == "No generation selected"


def test_history_choices_pair_model_with_reasoning_details(monkeypatch):
    monkeypatch.setattr(
        app,
        "get_model_info",
        lambda: {
            "models": {
                "OpenAI": {
                    "effort-model": {
                        "extended_thinking": True,
                        "effort_options": ["low", "medium", "high", "xhigh"],
                    },
                    "effort-off-model": {
                        "extended_thinking": True,
                        "effort_options": ["none", "low", "high"],
                    },
                    "adaptive-off-model": {
                        "extended_thinking": True,
                        "effort_options": ["low", "high"],
                        "thinking_off": "disabled",
                    },
                },
                "Anthropic": {
                    "toggle-model": {
                        "extended_thinking": True,
                        "effort_options": [],
                    }
                },
            }
        },
    )
    history_defaults = {
        "timestamp": __import__("datetime").datetime(2026, 1, 1, 12, 0),
        "prompt": "history reasoning",
        "key": "C",
        "scale": "Major",
        "cost": None,
    }
    monkeypatch.setattr(
        app,
        "load_history",
        lambda: [
            SimpleNamespace(
                **history_defaults,
                id="effort",
                provider="OpenAI",
                model="effort-model",
                use_thinking=True,
                effort="xhigh",
            ),
            SimpleNamespace(
                **history_defaults,
                id="effort-off",
                provider="OpenAI",
                model="effort-off-model",
                use_thinking=False,
                effort="high",
            ),
            SimpleNamespace(
                **history_defaults,
                id="adaptive-off",
                provider="OpenAI",
                model="adaptive-off-model",
                use_thinking=False,
                effort="none",
            ),
            SimpleNamespace(
                **history_defaults,
                id="toggle",
                provider="Anthropic",
                model="toggle-model",
                use_thinking=True,
                effort="low",
            ),
            SimpleNamespace(
                **history_defaults,
                id="legacy",
                provider="OpenAI",
                model="legacy-model",
                use_thinking=None,
                effort=None,
            ),
            SimpleNamespace(
                **history_defaults,
                id="toggle-off",
                provider="Anthropic",
                model="toggle-off-model",
                use_thinking=False,
                effort="low",
            ),
        ],
    )

    rendered_history = " ".join(label for label, _ in app.get_history_choices())

    assert "effort-model (xhigh)" in rendered_history
    assert "effort-off-model (none)" in rendered_history
    assert "adaptive-off-model (none)" in rendered_history
    assert "toggle-model (reasoning)" in rendered_history
    assert "legacy-model (" not in rendered_history
    assert "toggle-off-model (" not in rendered_history


def test_refresh_soundfont_controls_stays_disabled_after_active_delete(monkeypatch):
    monkeypatch.setattr(
        app, "get_soundfont_choices", lambda: ["FM-Piano1 20190916.sf2", "new.sf2"]
    )
    monkeypatch.setattr(app, "get_selected_soundfont", lambda choice=None: "new.sf2")
    monkeypatch.setattr(
        app, "is_playback_available", lambda soundfont_name=None: (True, None)
    )
    monkeypatch.setattr(app.gr, "update", lambda **kwargs: kwargs)

    _, rerender_update, _ = app.refresh_soundfont_controls("new.sf2", None)

    assert rerender_update["interactive"] is False


def test_history_toggle_resizes_piano_roll_after_sidebar_update():
    demo = app.create_demo(playback_status=(True, None))
    dependencies = demo.config["dependencies"]
    toggle_dependency = next(
        dependency
        for dependency in dependencies
        if dependency["api_name"] == "toggle_history_sidebar"
    )
    resize_dependency = next(
        dependency
        for dependency in dependencies
        if dependency["js"] == app.PIANO_ROLL_RESIZE_JS
    )

    piano_roll = next(
        component
        for component in demo.config["components"]
        if component["props"].get("elem_id") == "piano-roll"
    )

    assert piano_roll["type"] == "plot"
    assert resize_dependency["trigger_after"] == toggle_dependency["id"]
    assert resize_dependency["queue"] is False


def test_piano_roll_starts_with_a_figure_so_plotly_loads_at_page_load():
    demo = app.create_demo(playback_status=(True, None))
    piano_roll = next(
        component
        for component in demo.config["components"]
        if component["props"].get("elem_id") == "piano-roll"
    )

    assert piano_roll["props"]["value"] is not None


def test_audio_playback_loops_generated_audio():
    demo = app.create_demo(playback_status=(True, None))
    audio = next(
        component
        for component in demo.config["components"]
        if component["type"] == "audio"
        and component["props"].get("label") == "Playback"
    )

    assert audio["props"]["loop"] is True


def test_midi_output_is_download_only():
    demo = app.create_demo(playback_status=(True, None))
    midi = next(
        component
        for component in demo.config["components"]
        if component["props"].get("label") == "Download Generated MIDI"
    )

    assert midi["props"]["interactive"] is False


def test_audio_playback_rewinds_on_pause():
    demo = app.create_demo(playback_status=(True, None))
    audio = next(
        component
        for component in demo.config["components"]
        if component["type"] == "audio"
        and component["props"].get("label") == "Playback"
    )
    dependency = next(
        dependency
        for dependency in demo.config["dependencies"]
        if dependency["api_name"] == "rewind_playback"
    )

    assert dependency["targets"] == [(audio["id"], "pause")]
    assert dependency["outputs"] == [audio["id"]]
    # Unqueued so the rewind is not held behind a running generation.
    assert dependency["queue"] is False
    assert app.rewind_playback()["playback_position"] == 0


def test_history_sidebar_uses_one_selector_and_confirmed_delete():
    demo = app.create_demo(playback_status=(True, None))
    components = {component["id"]: component for component in demo.config["components"]}
    dependencies = {
        dependency["api_name"]: dependency
        for dependency in demo.config["dependencies"]
        if dependency["api_name"]
    }
    selector = dependencies["select_history_item"]["inputs"][0]

    assert components[selector]["type"] == "radio"
    assert components[selector]["props"]["label"] == "Recent Generations"
    assert dependencies["show_delete_confirmation"]["inputs"] == [selector]
    actions_id, confirmation_id, _ = dependencies["show_delete_confirmation"]["outputs"]
    assert components[actions_id]["type"] == "row"
    assert components[confirmation_id]["type"] == "row"
    assert components[actions_id]["props"]["visible"] is True
    assert components[confirmation_id]["props"]["visible"] is False
    assert dependencies["select_history_item"]["outputs"][:2] == [
        actions_id,
        confirmation_id,
    ]
    # Only user selection loads, not delete/refresh/toggle updates.
    selection = dependencies["select_history_item"]
    assert selection["targets"] == [(selector, "input")]
    assert dependencies["toggle_history_sidebar"]["outputs"][3:6] == [
        selector,
        actions_id,
        confirmation_id,
    ]
    assert (
        dependencies["toggle_history_sidebar"]["inputs"][2]
        == dependencies["toggle_history_sidebar"]["outputs"][6]
    )
    assert dependencies["cancel_delete_confirmation"]["outputs"][:2] == [
        actions_id,
        confirmation_id,
    ]
    assert dependencies["delete_history_item"]["outputs"][2:4] == [
        actions_id,
        confirmation_id,
    ]
    assert dependencies["delete_history_item"]["inputs"][0] == selector
    assert dependencies["refresh_history"]["inputs"] == [selector]
    # Generation refreshes the list itself, clearing the previous selection.
    assert dependencies["run_loop"]["outputs"][-1] == selector
    sidebar_controls = [
        component["props"].get("label") or component["props"].get("value")
        for component in demo.config["components"]
    ]
    assert "Load" not in sidebar_controls
    assert sidebar_controls.index("Delete...") < sidebar_controls.index(
        "Recent Generations"
    )
    assert sidebar_controls.index("History status") < sidebar_controls.index(
        "Recent Generations"
    )
    assert not any(
        component["type"] == "dropdown"
        and component["props"].get("label") == "Select Generation"
        for component in components.values()
    )


def test_rerender_reads_the_active_generation_not_the_shown_midi():
    demo = app.create_demo(playback_status=(True, None))
    components = {component["id"]: component for component in demo.config["components"]}
    dependency = next(
        dependency
        for dependency in demo.config["dependencies"]
        if dependency["api_name"] == "rerender_current_audio"
    )

    # Gradio reads component values at click time but State when the callback
    # starts; mixing the two let a re-render write one loop's MIDI into another.
    assert [components[i]["type"] for i in dependency["inputs"]] == [
        "dropdown",
        "state",
    ]


def test_newest_action_cancels_late_view_updates():
    demo = app.create_demo(playback_status=(True, None))
    dependencies = demo.config["dependencies"]
    by_name = {dependency["api_name"]: dependency for dependency in dependencies}
    generate = by_name["run_loop"]["id"]
    rerender = by_name["rerender_current_audio"]["id"]

    def cancelled_by(trigger):
        return {
            cancelled
            for dependency in dependencies
            if dependency["targets"] == trigger
            for cancelled in dependency["cancels"]
        }

    # Gradio sends cancels from the browser, so only the wiring is testable here.
    # A load never cancels Generate: the cancel goes out when the load ends and
    # would stop a Generate clicked during the load.
    assert cancelled_by(by_name["select_history_item"]["targets"]) == {rerender}
    assert generate in cancelled_by(by_name["stop_waiting"]["targets"])
    # Generate cancels nothing: its cancel would go out when it ends and stop a
    # re-render started on a loop loaded while it rendered.
    assert cancelled_by(by_name["run_loop"]["targets"]) == set()
    # A selection made while a load is pending runs afterwards instead of being
    # dropped, so the view ends on the highlighted loop.
    assert by_name["select_history_item"]["trigger_mode"] == "always_last"

    # No follow-up steps on events that cancel or get cancelled: a cancel can
    # close the browser's event stream just as such a step starts, so its
    # result is never shown, and Gradio runs a cancelled event's .then steps at
    # once with stale inputs.
    cancel_triggers = [d["targets"] for d in dependencies if d["cancels"]]
    involved = {c for d in dependencies for c in d["cancels"]} | {
        d["id"] for d in dependencies if d["targets"] in cancel_triggers
    }
    assert not [d["api_name"] for d in dependencies if d["trigger_after"] in involved]


def test_history_click_disables_rerender_in_the_browser_first():
    demo = app.create_demo(playback_status=(True, None))
    components = {component["id"]: component for component in demo.config["components"]}
    dependencies = demo.config["dependencies"]
    load = next(d for d in dependencies if d["api_name"] == "select_history_item")
    pause = next(d for d in dependencies if d["js"] == app.PAUSE_RERENDER_JS)

    # The server's own disable arrives about 50 ms later; a click in between
    # would re-render the previous loop.
    assert pause["targets"] == load["targets"]
    assert pause["backend_fn"] is False
    button = next(
        component
        for component in components.values()
        if component["props"].get("value") == "Re-render Audio"
    )
    assert f"#{button['props']['elem_id']}" in app.PAUSE_RERENDER_JS


def test_history_load_points_to_a_generation_it_detached():
    assert app.loaded_history_status("gen_1", generation_running=True) == (
        "Loaded generation. Your new loop is still finishing. "
        "Click Refresh to find it in History.",
        False,
    )
    assert app.loaded_history_status("gen_1", generation_running=False) == (
        "Loaded generation.",
        False,
    )


def test_history_selection_pauses_rerender_then_loads(monkeypatch):
    loaded = tuple(f"output {index}" for index in range(app.LOAD_OUTPUT_COUNT))
    loaded = (*loaded[:5], "gen_1", *loaded[6:])
    monkeypatch.setattr(app, "load_history_item", lambda gen_id: loaded)

    paused, done = app.select_history_item("gen_1", generation_running=True)

    # Re-render is off before the load, since it would still target the old loop.
    assert paused[2] == done[2] == app.gr.update(visible=False)
    assert paused[3 + app.LOAD_RERENDER_INDEX] == app.gr.update(interactive=False)
    assert paused[3] == app.gr.skip()
    assert done[3:-2] == loaded
    assert done[-2:] == app.loaded_history_status("gen_1", generation_running=True)


def test_view_callbacks_return_one_value_per_wired_output(monkeypatch):
    demo = app.create_demo(playback_status=(True, None))
    wired = {
        dependency["api_name"]: len(dependency["outputs"])
        for dependency in demo.config["dependencies"]
    }

    def render(midi_path, output_path, soundfont_name):
        return _write_binary_file(Path(output_path), b"rendered")

    def fail():
        raise ValueError("provider failed")

    # Gradio drops extra values with only a warning, so a miscount can go unseen.
    generated = _run_saved_generation(monkeypatch, render)
    failed = _run_saved_generation(monkeypatch, render, during_call=fail)
    assert generated[-1][6] is failed[-1][6] is False
    superseded = app.no_change(app.RUN_LOOP_OUTPUT_COUNT)
    assert {len(values) for values in (*generated, *failed, superseded)} == {
        wired["run_loop"]
    }

    gen_id = generated[-2][5]
    loaded = list(app.select_history_item(gen_id))
    unselected = list(app.select_history_item(None))
    assert loaded[-1][3 + app.LOAD_GENERATION_ID_INDEX] == gen_id
    assert {len(values) for values in (*loaded, *unselected)} == {
        wired["select_history_item"]
    }

    assert len(app.stop_waiting()) == wired["stop_waiting"]
    for selected in (None, gen_id):
        deleted = app.delete_history_item(selected)
        assert len(deleted) == wired["delete_history_item"]


def test_history_load_callback_updates_all_parameter_controls_once():
    demo = app.create_demo(playback_status=(True, None))
    dependency = next(
        dependency
        for dependency in demo.config["dependencies"]
        if dependency["api_name"] == "select_history_item"
    )
    components_by_id = {
        component["id"]: component for component in demo.config["components"]
    }
    load_outputs = dependency["outputs"][3:-2]
    restored_labels = [
        components_by_id[component_id]["props"].get("label")
        for component_id in load_outputs[-12:-4]
    ]

    assert restored_labels == [
        "Key",
        "Scale",
        "Description",
        "Provider",
        "Model",
        "Temperature",
        "Reasoning",
        "Reasoning Effort",
    ]
    assert len(dependency["outputs"]) == len(set(dependency["outputs"]))


def test_provider_sync_does_not_send_the_stale_model_choice():
    demo = app.create_demo(playback_status=(True, None))
    labels = {
        component["id"]: component["props"].get("label")
        for component in demo.config["components"]
    }
    dependency = next(
        dependency
        for dependency in demo.config["dependencies"]
        if dependency["api_name"] == "sync_controls_for_provider"
    )

    # Gradio rejects a dropdown value missing from its current choices.
    assert "Model" not in [labels.get(component) for component in dependency["inputs"]]


def test_model_sync_callbacks_only_run_for_user_input():
    demo = app.create_demo(playback_status=(True, None))
    sync_api_names = {
        "sync_controls_for_provider",
        "sync_controls_for_model",
        "sync_controls_for_thinking",
        "sync_controls_for_effort",
    }
    sync_dependencies = [
        dependency
        for dependency in demo.config["dependencies"]
        if dependency["api_name"] in sync_api_names
    ]

    assert {
        dependency["api_name"] for dependency in sync_dependencies
    } == sync_api_names
    assert all(
        dependency["targets"][0][1] == "input" for dependency in sync_dependencies
    )


@pytest.fixture
def launch_main(monkeypatch, tmp_path):
    """Run main() with Gradio's launch and static-path registry replaced."""
    artifact_root = tmp_path / "app-data" / "generations"
    launched = {}

    class FakeDemo:
        def launch(self, **kwargs):
            launched.update(kwargs)

    monkeypatch.delenv(app.PASSWORD_ENV_VAR, raising=False)
    monkeypatch.setattr(
        app, "HISTORY_STORE", SimpleNamespace(artifact_root=str(artifact_root))
    )
    monkeypatch.setattr(app, "get_selected_soundfont", lambda: None)
    monkeypatch.setattr(
        app, "is_playback_available", lambda soundfont=None: (True, None)
    )
    monkeypatch.setattr(app, "create_demo", lambda playback_status=None: FakeDemo())
    monkeypatch.setattr(
        app.gr,
        "set_static_paths",
        lambda paths: launched.setdefault("static_paths", paths),
    )

    def run(argv, password=None):
        if password is not None:
            monkeypatch.setenv(app.PASSWORD_ENV_VAR, password)
        app.main(argv)
        return launched

    run.artifact_root = str(artifact_root.resolve())
    return run


def test_main_serves_generations_in_place(launch_main):
    launched = launch_main(["--port", "7861"])

    assert launched == {
        "static_paths": [launch_main.artifact_root],
        "server_name": "127.0.0.1",
        "server_port": 7861,
        "allowed_paths": [launch_main.artifact_root],
        "blocked_paths": [app.gr.utils.get_upload_folder()],
        "share": False,
        "auth": None,
        "enable_monitoring": False,
        "css": app.APP_CSS,
    }


@pytest.mark.parametrize(
    ("host", "password", "auth", "notice"),
    [
        ("127.0.0.1", "secret", None, None),
        ("100.87.21.22", None, None, "Network access via Tailscale with no login"),
        ("100.87.21.22", "secret", ("conductor", "secret"), "Login required"),
        ("192.168.1.50", "secret", ("conductor", "secret"), "Login required"),
        ("0.0.0.0", "secret", ("conductor", "secret"), "Login required"),
    ],
)
def test_main_requires_login_beyond_tailscale(
    launch_main, capsys, host, password, auth, notice
):
    launched = launch_main(["--host", host, "--allow-network"], password)

    assert launched["auth"] == auth
    output = capsys.readouterr().out
    if notice:
        assert notice in output
    else:
        assert "Login required" not in output
        assert "Tailscale" not in output


def test_main_enables_monitoring_on_request(launch_main):
    assert launch_main(["--monitoring"])["enable_monitoring"] is True


@pytest.mark.parametrize(
    "argv",
    [
        ["--host", "192.0.2.10"],
        ["--host", "100.87.21.22"],
        ["--host", "0.0.0.0", "--allow-network"],
        ["--host", "192.168.1.50", "--allow-network"],
        ["--host", "mybox.tailnet.ts.net", "--allow-network"],
        ["--host", "fd7a:115c:a1e0::1", "--allow-network"],
        ["--port", "0"],
        ["--port", "65536"],
    ],
)
def test_main_rejects_unsafe_or_invalid_launch_arguments(launch_main, argv):
    with pytest.raises(SystemExit) as exc:
        launch_main(argv)
    assert exc.value.code == 2


def _clear_data_directory_environment(monkeypatch):
    monkeypatch.delenv("CONDUCTOR_MAIN_DATA_DIR", raising=False)
    monkeypatch.delenv("CONDUCTOR_MAIN_SOUNDFONT_DIR", raising=False)
    monkeypatch.delenv("CONDUCTOR_HOME", raising=False)


def test_app_data_dir_defaults_to_the_conductor_main_directory(monkeypatch, tmp_path):
    _clear_data_directory_environment(monkeypatch)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    assert app._resolve_conductor_home() == tmp_path / ".conductor"
    assert app._resolve_app_data_dir() == tmp_path / ".conductor" / "main"
    assert (
        app._resolve_app_soundfont_dir()
        == tmp_path / ".conductor" / "main" / "soundfonts"
    )


def test_app_data_dir_honors_conductor_home(monkeypatch, tmp_path):
    _clear_data_directory_environment(monkeypatch)
    conductor_home = tmp_path / "suite-data"
    monkeypatch.setenv("CONDUCTOR_HOME", str(conductor_home))

    assert app._resolve_conductor_home() == conductor_home
    assert app._resolve_app_data_dir() == conductor_home / "main"


def test_app_data_dir_override_wins_over_conductor_home(monkeypatch, tmp_path):
    _clear_data_directory_environment(monkeypatch)
    app_data_dir = tmp_path / "main-data"
    monkeypatch.setenv("CONDUCTOR_HOME", str(tmp_path / "suite-data"))
    monkeypatch.setenv("CONDUCTOR_MAIN_DATA_DIR", str(app_data_dir))

    assert app._resolve_app_data_dir() == app_data_dir
    assert app._resolve_app_soundfont_dir() == app_data_dir / "soundfonts"


def test_soundfont_dir_override_wins_over_app_data_dir(monkeypatch, tmp_path):
    _clear_data_directory_environment(monkeypatch)
    soundfont_dir = tmp_path / "shared-soundfonts"
    monkeypatch.setenv("CONDUCTOR_MAIN_DATA_DIR", str(tmp_path / "main-data"))
    monkeypatch.setenv("CONDUCTOR_MAIN_SOUNDFONT_DIR", str(soundfont_dir))

    assert app._resolve_app_soundfont_dir() == soundfont_dir


def test_data_directory_overrides_expand_user_home(monkeypatch, tmp_path):
    _clear_data_directory_environment(monkeypatch)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("CONDUCTOR_HOME", "~/suite-data")

    assert app._resolve_conductor_home() == tmp_path / "suite-data"

    monkeypatch.setenv("CONDUCTOR_MAIN_DATA_DIR", "~/main-data")
    monkeypatch.setenv("CONDUCTOR_MAIN_SOUNDFONT_DIR", "~/shared-soundfonts")

    assert app._resolve_app_data_dir() == tmp_path / "main-data"
    assert app._resolve_app_soundfont_dir() == tmp_path / "shared-soundfonts"


def test_app_data_dir_is_independent_of_installed_module_path(monkeypatch, tmp_path):
    _clear_data_directory_environment(monkeypatch)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setattr(
        app,
        "__file__",
        str(tmp_path / "venv" / "Lib" / "site-packages" / "conductor_main" / "app.py"),
    )

    assert app._resolve_app_data_dir() == tmp_path / "home" / ".conductor" / "main"


def test_app_data_dir_honors_environment_override(monkeypatch, tmp_path):
    _clear_data_directory_environment(monkeypatch)
    monkeypatch.setenv("CONDUCTOR_MAIN_DATA_DIR", str(tmp_path))

    assert app._resolve_app_data_dir() == tmp_path
