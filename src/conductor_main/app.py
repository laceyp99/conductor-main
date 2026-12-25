"""
This file is using Gradio for the Conductor application. It makes the generation progress more user friendly by providing a GUI for the user to interact with.

Features:
- Text to MIDI generation with multiple AI providers
- Audio playback of generated MIDI using FluidSynth
- Session history with persistent storage (kept until deleted)
- Toggleable history sidebar panel
"""

import argparse
import ipaddress
import logging
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from queue import Empty, Queue

import gradio as gr
from conductor_core import (
    AudioCommitRecoveryError,
    AudioRenderingError,
    AudioUpdateInProgressError,
    EngineConfig,
    GenerationRequest,
    LoopGenerationEngine,
    ProviderCredentials,
    ProviderError,
)
from conductor_core.music import ENHARMONIC_NOTE_NAMES, get_loop_prompt, get_model_info
from conductor_core.playback import (
    add_soundfont_search_dir,
    get_default_soundfont,
    get_playback_status_message,
    is_playback_available,
    list_soundfonts,
    midi_to_mp3,
)
from conductor_core.providers import ollama as ollama_api
from conductor_core.storage import FilesystemArtifactStore
from mido import MidiFile

from conductor_main.visualization import (
    PIANO_ROLL_HOVER_JS,
    empty_piano_roll,
    visualize_midi_plotly,
)

logger = logging.getLogger(__name__)

DEFAULT_PROVIDER = "Google"
DEFAULT_TEMPERATURE = 0.1
CONDUCTOR_APP_DIRNAME = "main"
HISTORY_PROMPT_MAX_CHARS = 120
DELETE_CONFIRMATION_PROMPT = "Confirm deletion of the selected generation."
# Tailscale assigns tailnet IPv4 addresses from this range, so a bind here is
# reachable only by tailnet peers. Other network binds, including Tailscale
# IPv6 addresses, require a login.
TAILSCALE_NETWORK = ipaddress.ip_network("100.64.0.0/10")
PASSWORD_ENV_VAR = "CONDUCTOR_MAIN_PASSWORD"
LOGIN_USERNAME = "conductor"
# 0 sends no num_ctx, so Ollama's own default applies.
OLLAMA_CONTEXT_SIZE_CHOICES = [("Ollama default", 0)] + [
    (f"{size:,}", size) for size in (1024, 4096, 16384, 65536, 262144)
]
KEY_CHOICES = (
    "C",
    "C#/Db",
    "D",
    "D#/Eb",
    "E",
    "F",
    "F#/Gb",
    "G",
    "G#/Ab",
    "A",
    "A#/Bb",
    "B",
)
SHARP_KEY_ALIASES = {
    "C#/Db": "C#",
    "D#/Eb": "D#",
    "F#/Gb": "F#",
    "G#/Ab": "G#",
    "A#/Bb": "A#",
}
CORE_KEY_TO_UI = {
    key: KEY_CHOICES[pitch_class]
    for pitch_class, keys in enumerate(ENHARMONIC_NOTE_NAMES)
    for key in keys
}
APP_CSS = """
.center-title { text-align: center; font-size: 3em; }
/* Center the title between equal side columns; the button's column never
   shrinks below the button, so a narrow header shifts the title instead of
   overlapping it. */
.app-header {
    display: grid;
    grid-template-columns: 1fr auto minmax(max-content, 1fr);
    align-items: center;
}
.app-header .app-title {
    grid-column: 2;
}
.app-header .history-toggle {
    grid-column: 3;
    justify-self: end;
    width: auto;
}
.history-sidebar {
    background: var(--background-fill-primary);
    border-left: 1px solid var(--border-color-primary);
    color: var(--body-text-color);
    height: 100%;
    overflow-y: auto;
}
.history-list label {
    border: 1px solid var(--border-color-primary);
    border-radius: 8px;
    box-sizing: border-box;
    margin-bottom: 8px;
    min-width: 0;
    padding: 10px;
    width: 100%;
}
/* Keep each entry to its three label lines; overflowing lines end in an ellipsis. */
.history-list label span {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: pre;
}
.history-list label:hover {
    border-color: var(--border-color-accent);
}
.history-list label:has(input:checked) {
    border-color: var(--border-color-accent);
    background: var(--block-background-fill);
}
"""


def _resolve_conductor_home() -> Path:
    """Resolve the shared root for mutable Conductor suite data."""
    conductor_home = os.environ.get("CONDUCTOR_HOME")
    if conductor_home:
        return Path(conductor_home).expanduser()

    return Path.home() / ".conductor"


def _resolve_app_data_dir() -> Path:
    """Resolve the mutable data directory owned by this client."""
    app_data_dir = os.environ.get("CONDUCTOR_MAIN_DATA_DIR")
    if app_data_dir:
        return Path(app_data_dir).expanduser()

    return _resolve_conductor_home() / CONDUCTOR_APP_DIRNAME


def _resolve_app_soundfont_dir() -> Path:
    """Resolve the directory for user-supplied SoundFonts."""
    soundfont_dir = os.environ.get("CONDUCTOR_MAIN_SOUNDFONT_DIR")
    if soundfont_dir:
        return Path(soundfont_dir).expanduser()

    return _resolve_app_data_dir() / "soundfonts"


APP_DATA_DIR = _resolve_app_data_dir()
APP_SOUNDFONT_DIR = _resolve_app_soundfont_dir()
PROMPT_OVERRIDE_PATH = APP_DATA_DIR / "Prompts" / "loop gen.txt"

add_soundfont_search_dir(APP_SOUNDFONT_DIR)
HISTORY_STORE = FilesystemArtifactStore(APP_DATA_DIR / "generations")


def load_history():
    return HISTORY_STORE.load_history()


def normalize_key_for_core(key):
    """Translate combined black-key UI labels to Core's sharp spelling."""
    return SHARP_KEY_ALIASES.get(key, key)


def normalize_key_for_ui(key):
    """Coerce a supported Core key spelling to its 12-note UI choice."""
    if not isinstance(key, str):
        return None

    return CORE_KEY_TO_UI.get(normalize_key_for_core(key))


def get_generation(gen_id):
    return HISTORY_STORE.get_generation(gen_id)


def delete_generation(gen_id):
    return HISTORY_STORE.delete_generation(gen_id)


def format_price_summary(price_value):
    """Format scalar or tiered pricing for dropdown labels."""
    if isinstance(price_value, (int, float)):
        return f"${price_value:.2f}"

    if isinstance(price_value, dict):
        numeric_values = [
            value for value in price_value.values() if isinstance(value, (int, float))
        ]
        if not numeric_values:
            return None

        min_price = min(numeric_values)
        max_price = max(numeric_values)
        if min_price == max_price:
            return f"${min_price:.2f}"
        return f"${min_price:.2f}-${max_price:.2f}"

    return None


def format_model_label(provider, model_name):
    """Build the model dropdown label with pricing when available."""
    if provider == "Ollama":
        return model_name

    model_info = get_model_info()
    provider_models = model_info["models"].get(provider, {})
    model_data = provider_models.get(model_name, {})
    cost = model_data.get("cost")

    if not cost or "input" not in cost or "output" not in cost:
        return model_name

    input_price = format_price_summary(cost["input"])
    output_price = format_price_summary(cost["output"])

    if not input_price or not output_price:
        return model_name

    return f"{model_name} ({input_price} in / {output_price} out per 1M tokens)"


@dataclass(frozen=True)
class HistoryControlUpdates:
    """Coherent form updates derived from one saved generation."""

    key: object
    scale: object
    description: object
    provider: object
    model: object
    temperature: object
    use_thinking: object
    effort: object
    requested_temperature: object
    requested_effort: object
    reasoning_control: object
    model_snapshot: object
    warnings: tuple[str, ...]

    def as_tuple(self):
        """Return updates in the order used by the history-load callback."""
        return (
            self.key,
            self.scale,
            self.description,
            self.provider,
            self.model,
            self.temperature,
            self.use_thinking,
            self.effort,
            self.requested_temperature,
            self.requested_effort,
            self.reasoning_control,
            self.model_snapshot,
        )


def get_history_control_updates(gen):
    """Build form updates, checking saved Ollama models against local discovery."""
    model_info = get_model_info()
    known_models = model_info["models"]
    provider = gen.provider
    model = gen.model
    warnings = []
    ui_key = normalize_key_for_ui(gen.key)
    if ui_key is None:
        key_update = gr.update()
        warnings.append(f"Unavailable key: {gen.key!r}.")
    else:
        key_update = gr.update(value=ui_key)

    provider_choices = list(known_models)
    ollama_models = []
    ollama_available = False
    if provider == "Ollama":
        try:
            ollama_models = ollama_api.get_model_list(request_timeout=3.0)
            ollama_available = True
        except (ProviderError, ImportError):
            warnings.append("Ollama discovery failed; check the service and SDK.")
    else:
        provider_choices = get_providers()
    if ollama_available:
        provider_choices.append("Ollama")
    provider_is_available = provider in known_models or ollama_available
    if not provider_is_available:
        provider_choices.append((f"{provider} (unavailable)", provider))

    if provider_is_available:
        provider_models = (
            ollama_models if provider == "Ollama" else known_models[provider]
        )
        model_choices = [
            (format_model_label(provider, model_name), model_name)
            for model_name in provider_models
        ]
        model_is_available = model in provider_models
    else:
        model_choices = []
        model_is_available = False

    if not model_is_available:
        model_choices.append((f"{model} (unavailable)", model))
        warnings.append(f"Unavailable selection: {provider} / {model}.")

    saved_thinking = getattr(gen, "use_thinking", None)
    saved_effort = getattr(gen, "effort", None)
    reasoning_was_recorded = saved_thinking is not None and saved_effort is not None
    snapshot = {
        "provider": provider,
        "model": model,
        "choices": model_choices,
        "config": get_model_config(provider, model) if model_is_available else {},
    }

    if model_is_available:
        # A saved use_thinking=False on an effort model selects its off level.
        settings = get_model_settings(
            provider,
            model,
            bool(saved_thinking),
            saved_effort if saved_thinking else None,
            snapshot=snapshot,
        )
    else:
        settings = {
            "reasoning_control": None,
            "show_temperature": True,
            "temperature_value": gen.temperature,
            "temperature_interactive": True,
            "show_thinking": True,
            "thinking_value": False,
            "effort_options": [],
            "effort_value": "low",
            "show_effort": True,
        }

    if not reasoning_was_recorded:
        warnings.append("Reasoning settings weren't saved; defaults applied.")

    effort_value = saved_effort if reasoning_was_recorded else settings["effort_value"]
    if model_is_available:
        # Known models derive use_thinking from their reasoning control.
        thinking_value = settings["thinking_value"]
        if settings["show_effort"]:
            effort_value = settings["effort_value"]
    else:
        thinking_value = saved_thinking if reasoning_was_recorded else False
    effort_options = list(settings["effort_options"])
    if effort_value not in effort_options:
        effort_options.append(effort_value)

    return HistoryControlUpdates(
        key=key_update,
        scale=gr.update(value=gen.scale),
        description=gr.update(value=gen.prompt),
        provider=gr.update(choices=provider_choices, value=provider),
        model=gr.update(choices=model_choices, value=model),
        temperature=gr.update(
            visible=get_temperature_visibility(settings["show_temperature"]),
            value=gen.temperature
            if settings["temperature_interactive"]
            else settings["temperature_value"],
            interactive=settings["temperature_interactive"],
        ),
        use_thinking=gr.update(
            visible=settings["show_thinking"],
            value=thinking_value,
        ),
        effort=gr.update(
            choices=effort_options or None,
            value=effort_value,
            visible=settings["show_effort"],
        ),
        # A locked slider shows the fixed value, so keep the prior choice.
        requested_temperature=gen.temperature
        if settings["temperature_interactive"]
        else gr.update(),
        requested_effort=effort_value,
        reasoning_control=settings["reasoning_control"],
        model_snapshot=snapshot,
        warnings=tuple(warnings),
    )


def get_providers():
    """Get list of available providers including Ollama if models are available.

    Returns:
        list: List of provider names.
    """
    model_info = get_model_info()
    providers = list(model_info["models"].keys())
    # get_model_list() lists names without inspecting every installed model.
    try:
        ollama_models = ollama_api.get_model_list(request_timeout=3.0)
    except (ProviderError, ImportError):
        # Ollama is optional; unavailable local discovery must not block startup.
        ollama_models = []
    if ollama_models:
        providers.append("Ollama")
    return providers


def get_models_for_provider(provider):
    """Get list of models for a specific provider.

    Args:
        provider (str): The provider name.

    Returns:
        list: List of model names for the provider.
    """
    if provider == "Ollama":
        try:
            return ollama_api.get_model_list(request_timeout=3.0)
        except (ProviderError, ImportError):
            gr.Warning("Ollama discovery failed; check the service and SDK.")
            return []
    model_info = get_model_info()
    if provider in model_info["models"]:
        return list(model_info["models"][provider].keys())
    return []


def get_model_config(provider, model):
    """Return Core's reasoning and temperature metadata for one model."""
    if provider == "Ollama":
        try:
            inspection = ollama_api.get_model_status(model, request_timeout=3.0)
        except (ProviderError, ImportError):
            gr.Warning("Ollama discovery failed; check the service and SDK.")
            return {}
        if inspection is None:
            gr.Warning("The selected Ollama model is no longer installed.")
            return {}
        if inspection.error is not None:
            gr.Warning(
                "Ollama model inspection failed; reasoning controls are unavailable."
            )
            return {}
        return inspection.capabilities
    return get_model_info()["models"].get(provider, {}).get(model, {})


def get_effort_choices(model_config):
    """Return effort levels, adding "none" when Core can switch thinking off."""
    effort_options = list(model_config.get("effort_options") or [])
    if (
        effort_options
        and model_config.get("thinking_off") == "disabled"
        and "none" not in effort_options
    ):
        # "none" maps to use_thinking=False, Core's official thinking-off setting.
        effort_options.insert(0, "none")
    return effort_options


def get_temperature_visibility(show_temperature):
    """Keep a hidden temperature slider mounted.

    Gradio only paints the slider's fill when its value changes, so a slider
    re-created by visible=False shows an unfilled track until it is moved.
    """
    return True if show_temperature else "hidden"


def get_reasoning_control(model_config):
    """Pick the reasoning control Core's metadata calls for.

    Returns "effort" for models with effort levels ("none", or else the lowest
    level, is the off setting), "toggle" for models that can switch thinking off,
    "always_on" for models that always reason without selectable levels, and
    "none" for models without extended thinking.
    """
    if not model_config.get("extended_thinking"):
        return "none"
    if model_config.get("effort_options"):
        return "effort"
    if model_config.get("thinking_off", "disabled") == "disabled":
        return "toggle"
    return "always_on"


def get_model_settings(
    provider,
    model_choice,
    use_thinking=False,
    effort=None,
    requested_temperature=None,
    snapshot=None,
):
    """Resolve the provider/model UI settings for dependent controls.

    The requested effort and temperature carry over when the selected model
    supports them; a fixed thinking temperature only overrides what is shown.
    """
    if snapshot is None:
        snapshot = get_model_snapshot(provider, model_choice)
    selected_model = snapshot["model"]
    model_config = snapshot["config"]
    reasoning_control = get_reasoning_control(model_config)
    effort_options = get_effort_choices(model_config)
    if effort in effort_options:
        effort_value = effort
    else:
        effort_value = effort_options[0] if effort_options else "low"
    adds_none = "none" in effort_options and "none" not in (
        model_config.get("effort_options") or []
    )

    # Effort models send use_thinking=True with the selected level, including
    # a provider's own "none"; only the "none" Main adds sends use_thinking=False.
    if reasoning_control == "toggle":
        thinking_value = bool(use_thinking)
    elif reasoning_control == "effort":
        thinking_value = not (adds_none and effort_value == "none")
    else:
        thinking_value = reasoning_control == "always_on"

    fixed_temperature = model_config.get("thinking_fixed_temperature")
    temperature_is_fixed = thinking_value and fixed_temperature is not None
    if requested_temperature is None:
        requested_temperature = DEFAULT_TEMPERATURE

    return {
        "selected_model": selected_model,
        "reasoning_control": reasoning_control,
        "show_temperature": model_config.get("temperature_supported", True),
        "temperature_value": fixed_temperature
        if temperature_is_fixed
        else requested_temperature,
        "temperature_interactive": not temperature_is_fixed,
        "show_thinking": reasoning_control == "toggle",
        "thinking_value": thinking_value,
        "effort_options": effort_options,
        "effort_value": effort_value,
        "show_effort": reasoning_control == "effort",
    }


def get_model_snapshot(provider, model_choice):
    """Discover a catalog and inspect its selected model once for this session."""
    models = get_models_for_provider(provider)
    model = model_choice if model_choice in models else next(iter(models), None)
    return {
        "provider": provider,
        "model": model,
        "choices": [(format_model_label(provider, name), name) for name in models],
        "config": get_model_config(provider, model) if model else {},
    }


def sync_model_capabilities(
    provider,
    model_choice,
    use_thinking=False,
    effort=None,
    requested_temperature=None,
    previous_control=None,
    snapshot=None,
    *,
    refresh=True,
):
    """Synchronize model selection and dependent controls from one explicit code path.

    The toggle state carries over only between toggle models; the hidden
    checkbox of other controls does not hold a user choice.
    """
    refresh = (
        refresh
        or snapshot is None
        or snapshot["provider"] != provider
        or snapshot["model"] != model_choice
    )
    if refresh:
        snapshot = get_model_snapshot(provider, model_choice)
    settings = get_model_settings(
        provider,
        model_choice,
        bool(use_thinking) and previous_control == "toggle",
        effort,
        requested_temperature,
        snapshot,
    )

    return (
        gr.update(choices=snapshot["choices"], value=settings["selected_model"])
        if refresh
        else gr.update(),
        gr.update(
            visible=get_temperature_visibility(settings["show_temperature"]),
            value=settings["temperature_value"],
            interactive=settings["temperature_interactive"],
        ),
        gr.update(
            visible=settings["show_thinking"],
            value=settings["thinking_value"],
        ),
        gr.update(
            # Hidden inputs still undergo Gradio dropdown validation.
            choices=settings["effort_options"] or [settings["effort_value"]],
            value=settings["effort_value"],
            visible=settings["show_effort"],
        ),
        settings["reasoning_control"],
        snapshot,
    )


def sync_controls_for_provider(provider, *control_values):
    """Refresh dependent controls when the provider changes.

    The model dropdown is not an input: Gradio rejects its previous value
    once its choices belong to another provider, so the first model is used.
    """
    return sync_model_capabilities(provider, None, *control_values)


def sync_controls_for_model(*control_values):
    """Refresh dependent controls when the selected model changes."""
    return sync_model_capabilities(*control_values)


def sync_controls_for_thinking(*control_values):
    """Refresh dependent controls when the reasoning toggle changes."""
    return sync_model_capabilities(*control_values, refresh=False)


def sync_controls_for_effort(*control_values):
    """Refresh dependent controls when the reasoning effort changes.

    Also returns the picked effort, which later model events carry over.
    """
    return (
        *sync_model_capabilities(*control_values, refresh=False),
        control_values[3],
    )


def sync_context_size_for_provider(provider):
    """Show Ollama's advanced settings only for Ollama; keep the selection."""
    return gr.update(visible=provider == "Ollama")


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


# Failures a render can raise; AudioCommitRecoveryError is an OSError.
AUDIO_RENDER_ERRORS = (
    AudioRenderingError,
    AudioUpdateInProgressError,
    OSError,
    ValueError,
)


def render_saved_audio(midi_path, soundfont, generation_id):
    """Render a saved generation's MIDI to MP3 and return the saved audio path.

    Core renders into a uniquely named staging path and commits it to the
    generation's metadata, so a failure leaves the saved audio untouched and a
    re-render never reuses a served URL. Raises one of AUDIO_RENDER_ERRORS on
    failure.
    """
    with HISTORY_STORE.stage_generation_audio(generation_id) as stage:
        midi_to_mp3(midi_path, output_path=stage.path, soundfont_name=soundfont)
        return stage.commit(soundfont=soundfont).audio_path


# The newest action that took over each browser session's loop view: Generate,
# a History load, or Stop Waiting. Gradio's cancels can reach the server after
# the newer action has already updated the screen, so older Generate or
# Re-render work checks this before every update and stays silent once it no
# longer owns the view. One small entry per session; a local app has few.
_VIEW_OWNERS: dict[str, object] = {}


def claim_view(request):
    """Make the calling action the owner of its session's view; return its token."""
    token = object()
    if request is not None:
        _VIEW_OWNERS[request.session_hash] = token
    return token


def current_view_owner(request):
    """Return the token of the action that owns the session's view, if any."""
    return None if request is None else _VIEW_OWNERS.get(request.session_hash)


def owns_view(request, token):
    """Return whether no newer action has taken over the session's view."""
    return request is None or current_view_owner(request) is token


def no_change(output_count):
    """Return an update that leaves every output as it is.

    When a generator ends, Gradio sends its last yield to the browser again. A
    generator that lost the view yields this before returning, so that repeat
    cannot bring back an update the newer action has replaced.
    """
    return (gr.skip(),) * output_count


RUN_LOOP_OUTPUT_COUNT = 9


def rerender_current_audio(
    soundfont_choice, generation_id, request: gr.Request | None = None
):
    """Re-render the active generation's saved MIDI with the selected SoundFont.

    Reads the MIDI path, SoundFont, and audio from the saved generation instead
    of the on-screen files: Gradio captures component values at click time but
    State when the callback starts, so a load in between could otherwise render
    one generation's MIDI into another. Returns (audio, status); audio is
    gr.skip() unless a new render was saved, so a failure never replaces the
    player with an older snapshot. A re-render does not take over the view, so
    one clicked during Generate leaves it on screen, but a newer action that
    does makes this result silent; the render itself still saves.
    """
    view = current_view_owner(request)
    result = rerender_saved_generation(soundfont_choice, generation_id)
    return result if owns_view(request, view) else (gr.skip(), gr.skip())


def rerender_saved_generation(soundfont_choice, generation_id):
    """Do the work of rerender_current_audio; returns (audio, status)."""
    gen = get_generation(generation_id) if generation_id else None
    if gen is None:
        return gr.skip(), "No saved generation to re-render."

    if not Path(gen.midi_path).exists():
        return gr.skip(), f"MIDI file not found: {gen.midi_path}"

    selected_soundfont = get_selected_soundfont(soundfont_choice)
    if not selected_soundfont:
        return gr.skip(), get_soundfont_status_message(soundfont_choice)

    if (
        gen.soundfont == selected_soundfont
        and gen.audio_path
        and Path(gen.audio_path).exists()
    ):
        return gr.skip(), f"Audio already rendered with {selected_soundfont}."

    try:
        persisted_audio_path = render_saved_audio(
            gen.midi_path, selected_soundfont, gen.id
        )
    except AudioCommitRecoveryError as exc:
        # Core left the saved audio and metadata unchanged, so keep playing it.
        logger.warning("Re-render of %s could not be saved: %s", gen.id, exc)
        return (
            gr.skip(),
            f"Re-render could not be saved ({exc.commit_error}). "
            "Kept the current audio.",
        )
    except AUDIO_RENDER_ERRORS as exc:
        # Log as well: the status is dropped if the user loads another loop first.
        logger.warning("Re-render of %s failed: %s", gen.id, exc)
        return gr.skip(), str(exc)

    return persisted_audio_path, f"Rendered audio with {selected_soundfont}."


def load_app_prompt_override():
    """Load the app-owned prompt override if the user has saved one."""
    if not PROMPT_OVERRIDE_PATH.exists():
        return None

    with PROMPT_OVERRIDE_PATH.open("r", encoding="utf-8") as prompt_file:
        return prompt_file.read()


def get_prompt_editor_text():
    """Return the prompt text shown in the Prompt Editor."""
    return load_app_prompt_override() or get_loop_prompt()


def save_prompts(loop_gen_text):
    """This function saves any changes to the loop generation prompt to the text file.

    Args:
        loop_gen_text (str): The loop generation prompt text.

    Returns:
        str: A message indicating the status of the save operation.
    """
    PROMPT_OVERRIDE_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=PROMPT_OVERRIDE_PATH.parent,
            delete=False,
        ) as prompt_file:
            temporary_path = Path(prompt_file.name)
            prompt_file.write(loop_gen_text)
        temporary_path.replace(PROMPT_OVERRIDE_PATH)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
    return (
        "Prompts saved successfully at "
        + datetime.now(UTC).astimezone().strftime("%I:%M:%S %p on %B %d, %Y")
        + "."
    )


def report_generation_outcome(future):
    """Log a finished provider call, even when the UI already stopped waiting.

    Runs on the worker thread, so the cost or failure of a call the user
    detached from (Stop Waiting, a History load) is still recorded.
    """
    exc = future.exception()
    if exc is not None:
        logger.warning("Generation failed: %s", exc)
    else:
        print(f"Total cost: {future.result().cost}")


def run_loop(
    key,
    scale,
    description,
    temp,
    provider,
    model_choice,
    use_thinking,
    effort,
    soundfont_choice,
    openai_key,
    gemini_key,
    claude_key,
    openrouter_key,
    ollama_num_ctx=None,
    gr_request: gr.Request | None = None,
):
    """Run the loop generation process based on user inputs and selected model.

    This is a generator function that yields progress updates while the API call runs
    in a background thread. Gradio can stop waiting for the generator, but that does
    not cancel the in-flight provider request.

    Args:
        key (str): The key for the loop that the user selects from the dropdown.
        scale (str): The scale for the loop that the user selects from the Major/minor dropdown.
        description (str): A description of the loop that the user input in the text box.
        temp (float): The sampling temperature for the model that the user selects from the slider.
        provider (str): The selected provider; Core routes the request to it.
        model_choice (str): The model that the user selects from the dropdown.
        use_thinking (bool): Whether to enable extended thinking for supported models.
        effort (str): The reasoning effort level for models with effort options.
         soundfont_choice (str): The selected SoundFont filename for audio rendering.
        openai_key (str): The OpenAI API key that the user inputs in the text box.
        gemini_key (str): The Gemini API key that the user inputs in the text box.
        claude_key (str): The Claude API key that the user inputs in the text box.
        openrouter_key (str): The OpenRouter API key that the user inputs in the text box.
        ollama_num_ctx (int | None): Optional Ollama context window size; 0 or None
            keeps Ollama's default. Sent only when provider is Ollama.

    Yields:
         tuple: (file_path, audio_path, visualization, status_message, stop_button_update,
             generation_id, generation_running, rerender_update, history_update)
             - intermediate yields show progress
             and keep the stop-waiting control visible. Once Core returns, one yield
             shows the MIDI and piano roll and hides the control; when audio is
             available, a last yield adds the rendered audio. generation_running
             stays True until the last yield, so a history load can say the
             generation is still finishing. The last yield also updates Re-render
             and the History list. Once a newer action owns the view, it
             yields one update that changes nothing and stops; Core still saves
             the MIDI, and audio already being rendered is still saved.
    """
    view = claim_view(gr_request)
    future = None
    try:
        selected_soundfont = get_selected_soundfont(soundfont_choice)
        credentials = ProviderCredentials(
            openai_api_key=openai_key.strip()
            if openai_key and openai_key.strip()
            else None,
            google_api_key=gemini_key.strip()
            if gemini_key and gemini_key.strip()
            else None,
            anthropic_api_key=claude_key.strip()
            if claude_key and claude_key.strip()
            else None,
            openrouter_api_key=openrouter_key.strip()
            if openrouter_key and openrouter_key.strip()
            else None,
        )
        engine = LoopGenerationEngine(
            EngineConfig.from_defaults(
                artifact_root=HISTORY_STORE.artifact_root,
                provider_credentials=credentials,
                prompt_override=load_app_prompt_override(),
            )
        )
        request = GenerationRequest(
            key=normalize_key_for_core(key),
            scale=scale,
            description=description,
            provider=provider,
            model=model_choice,
            temperature=temp,
            use_thinking=use_thinking,
            effort=effort,
            # The client renders audio after showing MIDI; see below.
            render_audio=False,
            ollama_num_ctx=int(ollama_num_ctx)
            if provider == "Ollama" and ollama_num_ctx
            else None,
        )
        progress_events = Queue()

        def handle_progress(event):
            progress_events.put(event)

        # Yield initial status and show the stop-waiting button.
        yield (
            None,
            None,
            empty_piano_roll(),
            "Working on it...",
            gr.update(visible=True),
            None,
            True,
            gr.skip(),
            gr.skip(),
        )

        # Run the synchronous Core engine in a background thread so the UI can stop waiting.
        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(
            engine.generate,
            request,
            handle_progress,
        )
        # Core emits progress events synchronously inside generate(), so this None
        # always lands after the last event and wakes the loop as soon as it is done.
        future.add_done_callback(lambda _: progress_events.put(None))
        future.add_done_callback(report_generation_outcome)
        try:
            # Yield at least every 0.5 s so Gradio can interrupt the wait.
            while True:
                try:
                    progress_event = progress_events.get(timeout=0.5)
                except Empty:
                    status_message = "Generating MIDI..."
                else:
                    if progress_event is None:
                        break
                    status_message = progress_event.message
                if not owns_view(gr_request, view):
                    yield no_change(RUN_LOOP_OUTPUT_COUNT)
                    return
                # The first yield already cleared the plot; don't resend it.
                yield (
                    None,
                    None,
                    gr.skip(),
                    status_message,
                    gr.update(visible=True),
                    None,
                    True,
                    gr.skip(),
                    gr.skip(),
                )

            # Raises if the provider call failed; a failed save is returned instead.
            result = future.result()
        finally:
            # Generator cancellation raises GeneratorExit at a yield. Do not wait for an
            # in-flight provider call here: Stop Waiting only detaches the UI and the
            # provider request may still complete and incur cost in the background.
            executor.shutdown(wait=False)

        if result.status == "failed":
            raise RuntimeError(
                f"The loop was generated but could not be saved. {result.error}"
            ) from result.error

        visualization = visualize_midi_plotly(MidiFile(result.midi_path))
        warnings = list(result.warnings)
        render_audio = rerender_available(soundfont_choice, result.midi_path)
        if not render_audio:
            warnings.append(
                "Audio rendering was skipped. "
                + get_soundfont_status_message(soundfont_choice)
            )

        if not owns_view(gr_request, view):
            yield no_change(RUN_LOOP_OUTPUT_COUNT)
            return
        # Show the saved MIDI before rendering audio. Stop Waiting is hidden from
        # here on because its handler would clear this generation from the screen.
        yield (
            result.midi_path,
            None,
            visualization,
            "\n".join([*warnings, "Rendering audio..."] if render_audio else warnings),
            gr.update(visible=False),
            result.generation_id,
            render_audio,
            *(
                (gr.skip(), gr.skip())
                if render_audio
                else finished_generation_view(soundfont_choice, result.midi_path)
            ),
        )
        if not render_audio:
            return

        audio_path = None
        try:
            audio_path = render_saved_audio(
                result.midi_path, selected_soundfont, result.generation_id
            )
        # Audio is optional: any render failure is a warning, so the outer handler
        # never clears the MIDI that is already on screen. Log it as well: the
        # status is dropped if the user loads another loop first.
        except Exception as exc:
            logger.warning("Audio for %s failed: %s", result.generation_id, exc)
            warnings.append(f"Audio rendering failed. {exc}")

        if not owns_view(gr_request, view):
            yield no_change(RUN_LOOP_OUTPUT_COUNT)
            return
        # Leave the MIDI, piano roll, and generation ID as they are.
        yield (
            gr.skip(),
            audio_path,
            gr.skip(),
            "\n".join(warnings),
            gr.skip(),
            gr.skip(),
            False,
            *finished_generation_view(soundfont_choice, result.midi_path),
        )

    except Exception as e:
        if not owns_view(gr_request, view):
            # report_generation_outcome already logged a provider failure.
            if future is None or not future.done() or future.exception() is not e:
                logger.warning("Generation failed after the view moved on: %s", e)
            yield no_change(RUN_LOOP_OUTPUT_COUNT)
            return
        # Catch any exception and yield the error message, hide the stop-waiting button.
        yield (
            None,
            None,
            empty_piano_roll(),
            str(e),
            gr.update(visible=False),
            None,
            False,
            *finished_generation_view(soundfont_choice, None),
        )


def stop_waiting(request: gr.Request | None = None):
    """Detach the view from a running generation and clear it.

    Claims the view so the generation's next update is dropped even if
    Gradio's cancel reaches the server after this one.
    """
    claim_view(request)
    return (
        None,
        None,
        empty_piano_roll(),
        "Stopped waiting. The provider request may still finish in the background.",
        gr.update(visible=False),
        None,
        False,
        gr.update(interactive=False),
    )


def finished_generation_view(soundfont_choice, midi_path):
    """Return run_loop's last Re-render and History updates.

    run_loop sets these itself instead of in .then steps: Gradio runs a
    cancelled event's .then steps at once with stale inputs. The refreshed list
    has no selection, so the previous loop can be selected again.
    """
    return get_rerender_button_update(soundfont_choice, midi_path), refresh_history()


def toggle_history_sidebar(is_visible, selected_id, status=None):
    """Toggle the history sidebar while preserving a valid selection.

    Hiding leaves the list untouched; showing reloads it and keeps the
    selection while its generation still exists. Either way a pending delete
    confirmation is cancelled, along with its prompt.
    """
    new_visible = not is_visible
    button_text = "Hide History" if new_visible else "History"
    return (
        new_visible,
        button_text,
        gr.update(visible=new_visible),
        refresh_history(selected_id) if new_visible else gr.update(),
        *hide_delete_confirmation(),
        "" if status == DELETE_CONFIRMATION_PROMPT else gr.update(),
    )


def format_history_reasoning(gen, model_info):
    """Format persisted reasoning metadata for a history card."""
    use_thinking = getattr(gen, "use_thinking", None)
    effort = getattr(gen, "effort", None)
    if use_thinking is None or effort is None:
        return ""

    provider = getattr(gen, "provider", None)
    model_config = model_info["models"].get(provider, {}).get(gen.model, {})
    reasoning_control = get_reasoning_control(model_config)

    if reasoning_control == "effort":
        # use_thinking=False is "none", or the lowest level Core sends instead.
        return effort if use_thinking else get_effort_choices(model_config)[0]
    if reasoning_control != "none":
        return "reasoning" if use_thinking else ""
    if use_thinking:
        return "reasoning"
    if effort != "low":
        return effort
    return ""


def get_history_choices():
    """Return newest-first, identifiable entries for the single history selector."""
    history = load_history()
    model_info = get_model_info() if history else None
    choices = []
    for gen in history:
        # Core returns UTC; show the saved time in the local timezone.
        timestamp = gen.timestamp.astimezone().strftime("%b %d, %I:%M %p")
        # Collapse line breaks so the prompt stays on its own label line; CSS
        # adds the visible ellipsis, and the cap only bounds the label size.
        prompt = " ".join(gen.prompt.split())
        if len(prompt) > HISTORY_PROMPT_MAX_CHARS:
            prompt = prompt[:HISTORY_PROMPT_MAX_CHARS] + "..."
        reasoning = format_history_reasoning(gen, model_info)
        model = f"{gen.model} ({reasoning})" if reasoning else gen.model
        label = f"{gen.key} {gen.scale} · {timestamp}\n{model}\n{prompt}"
        choices.append((label, gen.id))
    return choices


GENERATION_STILL_FINISHING = (
    "Your new loop is still finishing. Click Refresh to find it in History."
)


def loaded_history_status(gen_id, generation_running=False):
    """Report the load, and point to a generation the load detached from the view.

    Returns (status, generation_running); loading always ends the old wait.
    """
    status = "Loaded generation." if gen_id else "Generation was not loaded."
    if generation_running:
        status = f"{status} {GENERATION_STILL_FINISHING}"
    return status, False


def show_delete_confirmation(gen_id):
    """Require a separate confirmation before deleting a selected generation."""
    if not gen_id:
        return (
            gr.update(visible=True),
            gr.update(visible=False),
            "Select a generation to delete.",
        )
    return (
        gr.update(visible=False),
        gr.update(visible=True),
        DELETE_CONFIRMATION_PROMPT,
    )


def hide_delete_confirmation():
    return gr.update(visible=True), gr.update(visible=False)


def select_history_item(
    gen_id, generation_running=False, request: gr.Request | None = None
):
    """Load a History selection as one event: pause the view, then load.

    Claims the view, so a running generation or re-render stops updating the
    screen; the event also cancels a re-render to clear its loading indicator.
    It must stay one event: when that cancel lands, Gradio can close the
    browser's event stream, and a follow-up step started in that moment never
    receives its result.

    The first yield closes a pending delete, hides Stop Waiting, and disables
    Re-render, because a re-render started mid-load would still read the
    previous generation ID. The second yields load_history_item's outputs,
    then the History status and the cleared generation_running flag. It hides
    Stop Waiting again in case a generation update arrived in between. If a
    Generate claimed the view during the load, the loaded result is dropped.
    """
    view = claim_view(request)
    paused = [gr.skip()] * LOAD_OUTPUT_COUNT
    paused[LOAD_RERENDER_INDEX] = gr.update(interactive=False)
    yield (
        *hide_delete_confirmation(),
        gr.update(visible=False),
        *paused,
        gr.skip(),
        gr.skip(),
    )
    try:
        loaded = load_history_item(gen_id)
    except Exception as exc:
        # Unreadable metadata must not leave the paused view stuck.
        logger.warning("Could not load generation %s: %s", gen_id, exc)
        loaded = unloaded_view(f"Could not load generation {gen_id}: {exc}")
    # A Generate clicked during the load owns the view now; leave it alone.
    if not owns_view(request, view):
        yield no_change(LOAD_OUTPUT_COUNT + 5)
        return
    yield (
        gr.skip(),
        gr.skip(),
        gr.update(visible=False),
        *loaded,
        *loaded_history_status(loaded[LOAD_GENERATION_ID_INDEX], generation_running),
    )


def cancel_delete_confirmation():
    return gr.update(visible=True), gr.update(visible=False), ""


# Positions in load_history_item's result, used by select_history_item.
LOAD_OUTPUT_COUNT = 19
LOAD_GENERATION_ID_INDEX = 5
LOAD_RERENDER_INDEX = 6


def unloaded_view(status, soundfont=None):
    """Build load_history_item's outputs for a generation that did not load."""
    return (
        None,
        None,
        get_soundfont_dropdown_update(soundfont),
        empty_piano_roll(),
        status,
        None,
        get_rerender_button_update(soundfont, None),
        *(gr.update() for _ in range(12)),
    )


def load_history_item(gen_id):
    """Load a history item into the main view.

    Args:
        gen_id (str): The generation ID to load.

    Returns:
        tuple: (midi_path, audio_path, soundfont_update, visualization, status_message,
               generation_id, rerender_update, key_update, scale_update, description_update, provider_update, model_update,
               temperature_update, thinking_update, effort_update,
               requested_temperature, requested_effort, reasoning_control, model_snapshot)
    """
    if not gen_id:
        return unloaded_view("No generation selected")

    gen = get_generation(gen_id)
    if not gen:
        return unloaded_view(f"Generation {gen_id} not found")

    # Check if files exist
    if not Path(gen.midi_path).exists():
        return unloaded_view(f"MIDI file not found: {gen.midi_path}", gen.soundfont)

    warnings = []
    saved_soundfont = gen.soundfont
    if saved_soundfont:
        saved_soundfont_name = Path(gen.soundfont).name
        if saved_soundfont_name not in get_soundfont_choices():
            warnings.append(f"Missing SoundFont: {saved_soundfont_name}.")

    control_updates = get_history_control_updates(gen)
    warnings.extend(control_updates.warnings)

    # Load visualization
    try:
        midi = MidiFile(gen.midi_path)
        visualization = visualize_midi_plotly(midi)
    except Exception:
        visualization = empty_piano_roll()

    # Get audio path if it exists
    audio_path = (
        gen.audio_path if gen.audio_path and Path(gen.audio_path).exists() else None
    )
    # One notice covers both a deleted MP3 and a never-rendered generation, since
    # the fix is the same. Only point to Re-render Audio when the button is
    # enabled; otherwise name what blocks it.
    if audio_path is None:
        warnings.append("No saved audio.")
        if rerender_available(saved_soundfont, gen.midi_path):
            warnings.append("Click Re-render Audio to create it.")
        else:
            warnings.append(get_soundfont_status_message(saved_soundfont))

    return (
        gen.midi_path,
        audio_path,
        get_soundfont_dropdown_update(saved_soundfont),
        visualization,
        " ".join(warnings),
        gen.id,
        get_rerender_button_update(saved_soundfont, gen.midi_path),
        *control_updates.as_tuple(),
    )


def delete_history_item(
    gen_id,
    current_generation_id=None,
    soundfont_choice=None,
    midi_path=None,
):
    """Delete a confirmed item and clear loaded artifacts only if it was active."""
    if not gen_id:
        return (
            gr.update(choices=get_history_choices(), value=None),
            "No generation selected",
            gr.update(visible=True),
            gr.update(visible=False),
            gr.update(),
            gr.update(),
            gr.update(),
            gr.skip(),
            get_rerender_button_update(soundfont_choice, midi_path),
        )

    success = delete_generation(gen_id)
    choices = get_history_choices()
    deleted_active = success and gen_id == current_generation_id
    return (
        gr.update(choices=choices, value=None if success else gen_id),
        "Deleted generation" if success else "Failed to delete generation",
        gr.update(visible=True),
        gr.update(visible=False),
        None if deleted_active else gr.update(),
        None if deleted_active else gr.update(),
        empty_piano_roll() if deleted_active else gr.update(),
        None if deleted_active else gr.skip(),
        get_rerender_button_update(
            soundfont_choice, None if deleted_active else midi_path
        ),
    )


def refresh_history(selected_id=None):
    """Refresh entries and preserve selection only while its generation exists."""
    choices = get_history_choices()
    selection = (
        selected_id if any(value == selected_id for _, value in choices) else None
    )
    return gr.update(choices=choices, value=selection)


def rewind_playback():
    """Rewind paused audio so the next Play starts from the beginning."""
    return gr.update(playback_position=0)


# Runs in the browser on a History click, before the load request is sent.
# select_history_item also disables Re-render, but that update arrives about
# 50 ms later, and a click in between would re-render the previous loop.
PAUSE_RERENDER_JS = """
() => {
    const button = document.querySelector("#rerender-button");
    if (button) {
        button.disabled = true;
    }
}
"""


PIANO_ROLL_RESIZE_JS = """
() => {
    const resizePianoRoll = () => {
        const pianoRoll = document.querySelector("#piano-roll .js-plotly-plot");
        if (pianoRoll && window.Plotly?.Plots?.resize) {
            window.Plotly.Plots.resize(pianoRoll);
        }
        window.dispatchEvent(new Event("resize"));
    };

    requestAnimationFrame(() => requestAnimationFrame(resizePianoRoll));
    setTimeout(resizePianoRoll, 150);
}
"""


def create_demo(playback_status=None):
    """Build and return the Gradio demo."""
    default_soundfont = get_selected_soundfont()
    if playback_status is None:
        playback_status = is_playback_available(default_soundfont)

    playback_available, _playback_error = playback_status

    with gr.Blocks(analytics_enabled=False) as demo:
        # State for sidebar visibility
        sidebar_visible = gr.State(value=False)
        current_generation_id = gr.State(value=None)
        # True from Generate until run_loop's last yield; see loaded_history_status.
        generation_running = gr.State(value=False)

        # Header with title centered on the original full-width layout
        with gr.Row(elem_classes=["app-header"]):
            gr.Markdown(
                "<h1 class='center-title'>Conductor</h1>", elem_classes=["app-title"]
            )
            history_toggle_btn = gr.Button(
                "History",
                size="sm",
                min_width=0,
                elem_classes=["history-toggle"],
            )

        # Main content area with sidebar
        with gr.Row():
            # Main content column
            with gr.Column(scale=3):
                # Text to MIDI Tab for generating loops based on user input
                with gr.Tab(label="Text to MIDI"):
                    gr.Markdown("Generate a loop based on your description.")
                    with gr.Row(), gr.Accordion("API Keys", open=False):
                        openai_key_input = gr.Textbox(
                            lines=1, type="password", label="OpenAI API Key", value=""
                        )
                        gemini_key_input = gr.Textbox(
                            lines=1, type="password", label="Gemini API Key", value=""
                        )
                        claude_key_input = gr.Textbox(
                            lines=1, type="password", label="Claude API Key", value=""
                        )
                        openrouter_key_input = gr.Textbox(
                            lines=1,
                            type="password",
                            label="OpenRouter API Key",
                            value="",
                        )
                    with gr.Row():
                        with gr.Column():
                            gr.Markdown("## Loop Parameters")
                            key_input = gr.Dropdown(
                                choices=KEY_CHOICES,
                                label="Key",
                                value="C",
                            )
                            mode_input = gr.Dropdown(
                                choices=["Major", "minor"], label="Scale", value="Major"
                            )
                            description_input = gr.Textbox(
                                label="Description", value="A rhythmic sad pop song"
                            )
                        with gr.Column():
                            generation_heading = gr.Markdown("## Generation Parameters")
                            default_provider = DEFAULT_PROVIDER
                            # No model choice selects the provider's first model,
                            # which is its newest in Core's registry.
                            default_snapshot = get_model_snapshot(
                                default_provider, None
                            )
                            default_settings = get_model_settings(
                                default_provider, None, False, snapshot=default_snapshot
                            )
                            # The user's last free temperature, kept while a
                            # model shows a fixed one, and the active control.
                            requested_temperature = gr.State(DEFAULT_TEMPERATURE)
                            # The user's last chosen effort. Model events read this
                            # rather than the dropdown, whose value can be stale
                            # against narrowed choices during rapid switching.
                            requested_effort = gr.State(
                                default_settings["effort_value"]
                            )
                            reasoning_control = gr.State(
                                default_settings["reasoning_control"]
                            )
                            model_snapshot = gr.State(default_snapshot)
                            provider_input = gr.Dropdown(
                                choices=get_providers(),
                                label="Provider",
                                value=default_provider,
                            )
                            model_choice_input = gr.Dropdown(
                                choices=default_snapshot["choices"],
                                label="Model",
                                value=default_settings["selected_model"],
                            )
                            temp_input = gr.Slider(
                                0.0,
                                1.0,
                                step=0.1,
                                value=default_settings["temperature_value"],
                                label="Temperature",
                                visible=get_temperature_visibility(
                                    default_settings["show_temperature"]
                                ),
                                interactive=default_settings["temperature_interactive"],
                            )
                            thinking_checkbox = gr.Checkbox(
                                label="Reasoning",
                                value=default_settings["thinking_value"],
                                visible=default_settings["show_thinking"],
                            )
                            effort_input = gr.Dropdown(
                                choices=default_settings["effort_options"]
                                or [default_settings["effort_value"]],
                                label="Reasoning Effort",
                                value=default_settings["effort_value"],
                                visible=default_settings["show_effort"],
                            )
                            with gr.Accordion(
                                "Advanced Settings",
                                open=False,
                                visible=default_provider == "Ollama",
                            ) as advanced_settings:
                                num_ctx_input = gr.Dropdown(
                                    choices=OLLAMA_CONTEXT_SIZE_CHOICES,
                                    label="Ollama Context Size",
                                    value=0,
                                )
                    with gr.Row():
                        prog_button = gr.Button("Generate Loop", variant="primary")
                        stop_waiting_button = gr.Button(
                            "Stop Waiting", variant="stop", visible=False
                        )

                    # Output section
                    with gr.Row(), gr.Column():
                        # Download only: re-render works on saved generations.
                        prog_output = gr.File(
                            label="Download Generated MIDI", interactive=False
                        )
                        # Audio playback component
                        audio_output = gr.Audio(
                            label="Playback",
                            type="filepath",
                            interactive=False,
                            loop=True,
                        )
                        # Show playback status if not available
                        if not playback_available:
                            gr.Markdown(
                                f"*{get_soundfont_status_message(default_soundfont)}*",
                                elem_classes=["warning-text"],
                            )

                    with gr.Row(equal_height=False):
                        soundfont_input = gr.Dropdown(
                            choices=get_soundfont_choices(),
                            label="SoundFont",
                            value=default_soundfont,
                            interactive=True,
                        )
                        with gr.Column():
                            refresh_soundfonts_button = gr.Button("Refresh SoundFonts")
                            rerender_button = gr.Button(
                                "Re-render Audio",
                                interactive=rerender_available(default_soundfont, None),
                                elem_id="rerender-button",
                            )

                    # A blank grid makes Gradio load Plotly while the page is
                    # idle, so the first generation's roll draws without delay.
                    vis_output = gr.Plot(
                        value=empty_piano_roll(),
                        label="MIDI Visualization",
                        elem_id="piano-roll",
                    )
                    error_message = gr.Textbox(label="Status", interactive=False)

                    # Selection events refresh discovery; reasoning edits reuse
                    # this session's capabilities and preserve supported choices.
                    control_inputs = [
                        provider_input,
                        model_choice_input,
                        thinking_checkbox,
                        requested_effort,
                        requested_temperature,
                        reasoning_control,
                        model_snapshot,
                    ]
                    control_outputs = [
                        model_choice_input,
                        temp_input,
                        thinking_checkbox,
                        effort_input,
                        reasoning_control,
                        model_snapshot,
                    ]
                    provider_input.input(
                        sync_controls_for_provider,
                        inputs=[
                            control
                            for control in control_inputs
                            if control is not model_choice_input
                        ],
                        outputs=control_outputs,
                        show_progress="minimal",
                        show_progress_on=generation_heading,
                    )
                    model_choice_input.input(
                        sync_controls_for_model,
                        inputs=control_inputs,
                        outputs=control_outputs,
                        show_progress="minimal",
                        show_progress_on=generation_heading,
                    )
                    thinking_checkbox.input(
                        sync_controls_for_thinking,
                        inputs=control_inputs,
                        outputs=control_outputs,
                        show_progress="hidden",
                    )
                    effort_input.input(
                        sync_controls_for_effort,
                        inputs=[
                            effort_input if control is requested_effort else control
                            for control in control_inputs
                        ],
                        outputs=[*control_outputs, requested_effort],
                        show_progress="hidden",
                    )
                    # A locked slider takes no input, so this holds the free value.
                    temp_input.input(
                        lambda value: value,
                        inputs=temp_input,
                        outputs=requested_temperature,
                        show_progress="hidden",
                    )
                    # .change also covers provider updates from loading history.
                    provider_input.change(
                        sync_context_size_for_provider,
                        inputs=provider_input,
                        outputs=advanced_settings,
                        show_progress="hidden",
                    )
                    rerender_event = rerender_button.click(
                        rerender_current_audio,
                        # The active generation ID, not the on-screen MIDI, picks
                        # what to render; see rerender_current_audio.
                        inputs=[soundfont_input, current_generation_id],
                        outputs=[audio_output, error_message],
                    )
                    refresh_soundfonts_button.click(
                        refresh_soundfont_controls,
                        inputs=[soundfont_input, prog_output],
                        outputs=[soundfont_input, rerender_button, error_message],
                    )
                    audio_output.pause(
                        rewind_playback,
                        outputs=[audio_output],
                        queue=False,
                        show_progress="hidden",
                    )

                # Prompt Editor Tab to allow users to edit the system prompts used in the generation process
                with gr.Tab(label="Prompt Editor"):
                    gr.Markdown("## Edit System Prompt")
                    loop_gen_text = get_prompt_editor_text()
                    # Create text boxes for the user to edit the prompts
                    gr.Markdown("### Loop Generation Prompt")
                    gr.Markdown(
                        "This prompt is used to generate the loop based on the description."
                    )
                    loop_gen_input = gr.Textbox(lines=30, value=loop_gen_text)
                    save_button = gr.Button("Save Prompt")
                    save_status = gr.Textbox(label="Status", interactive=False)
                    # When the user clicks the save button, save the current prompts in the textboxes to the text files
                    save_button.click(
                        save_prompts,
                        inputs=[loop_gen_input],
                        outputs=[save_status],
                    )

            # History sidebar (initially hidden)
            with gr.Column(
                scale=1,
                # Room for the model line beside the radio and label padding.
                min_width=360,
                visible=False,
                elem_classes=["history-sidebar"],
            ) as history_sidebar:
                history_heading = gr.Markdown("## History")

                with gr.Row() as history_actions:
                    delete_btn = gr.Button("Delete...", size="sm", variant="stop")
                    refresh_btn = gr.Button("Refresh", size="sm")
                with gr.Row(visible=False) as delete_confirmation:
                    confirm_delete_btn = gr.Button(
                        "Confirm Delete", size="sm", variant="stop"
                    )
                    cancel_delete_btn = gr.Button("Cancel", size="sm")
                history_status = gr.Textbox(label="History status", interactive=False)
                history_list = gr.Radio(
                    label="Recent Generations",
                    choices=get_history_choices(),
                    interactive=True,
                    elem_classes=["history-list"],
                )

        # History sidebar toggle
        history_toggle_event = history_toggle_btn.click(
            toggle_history_sidebar,
            inputs=[sidebar_visible, history_list, history_status],
            outputs=[
                sidebar_visible,
                history_toggle_btn,
                history_sidebar,
                history_list,
                history_actions,
                delete_confirmation,
                history_status,
            ],
            show_progress="hidden",
        )
        history_toggle_event.then(fn=None, js=PIANO_ROLL_RESIZE_JS, queue=False)

        # When the user clicks the button, run the loop generation function based on the current inputs.
        # Capture the event so the stop-waiting button can detach the UI from the in-flight request.
        # The newest action owns the view (see claim_view), so a running
        # re-render goes quiet on its own. No cancels: Gradio sends a click's
        # cancels only after its step finishes, so a cancel here would stop a
        # re-render started while this generation was still rendering. No .then
        # steps: Gradio runs a cancelled event's .then steps at once with stale
        # inputs.
        gen_event = prog_button.click(
            run_loop,
            inputs=[
                key_input,
                mode_input,
                description_input,
                temp_input,
                provider_input,
                model_choice_input,
                thinking_checkbox,
                effort_input,
                soundfont_input,
                openai_key_input,
                gemini_key_input,
                claude_key_input,
                openrouter_key_input,
                num_ctx_input,
            ],
            outputs=[
                prog_output,
                audio_output,
                vis_output,
                error_message,
                stop_waiting_button,
                current_generation_id,
                generation_running,
                rerender_button,
                history_list,
            ],
            # Keep the loading indicator off History and Re-render, so either
            # can still be used while a generation runs.
            show_progress_on=[
                prog_output,
                audio_output,
                vis_output,
                error_message,
            ],
        )
        # Stop Waiting detaches the UI from the API response wait and hides itself.
        stop_waiting_button.click(
            stop_waiting,
            outputs=[
                prog_output,
                audio_output,
                vis_output,
                error_message,
                stop_waiting_button,
                current_generation_id,
                generation_running,
                rerender_button,
            ],
            cancels=[gen_event],
        )
        # Browser-only, so it adds no server step that a cancel could race.
        history_list.input(fn=None, js=PAUSE_RERENDER_JS, queue=False)
        # .input fires only on user selection, not on programmatic list updates.
        # The newest action owns the view (see claim_view), so a running
        # generation or re-render cannot change the loop being loaded; the work
        # itself still finishes and saves. Gradio sends this event's cancels only
        # after the load finishes and cancels by function, so cancelling Generate
        # would also stop one clicked during the load. Only Re-render, which is
        # disabled for the whole load, is cancelled, to clear its indicator.
        # always_last runs a selection made while a load is pending instead of
        # dropping it, so the view always ends on the highlighted loop. Keep this
        # one event with no .then steps; see select_history_item.
        history_list.input(
            select_history_item,
            inputs=[history_list, generation_running],
            outputs=[
                history_actions,
                delete_confirmation,
                stop_waiting_button,
                prog_output,
                audio_output,
                soundfont_input,
                vis_output,
                error_message,
                current_generation_id,
                rerender_button,
                key_input,
                mode_input,
                description_input,
                provider_input,
                model_choice_input,
                temp_input,
                thinking_checkbox,
                effort_input,
                requested_temperature,
                requested_effort,
                reasoning_control,
                model_snapshot,
                history_status,
                generation_running,
            ],
            show_progress="minimal",
            show_progress_on=history_heading,
            cancels=[rerender_event],
            trigger_mode="always_last",
        )

        delete_btn.click(
            show_delete_confirmation,
            inputs=[history_list],
            outputs=[history_actions, delete_confirmation, history_status],
            show_progress="hidden",
        )
        cancel_delete_btn.click(
            cancel_delete_confirmation,
            outputs=[history_actions, delete_confirmation, history_status],
            show_progress="hidden",
        )
        confirm_delete_btn.click(
            delete_history_item,
            inputs=[
                history_list,
                current_generation_id,
                soundfont_input,
                prog_output,
            ],
            outputs=[
                history_list,
                history_status,
                history_actions,
                delete_confirmation,
                prog_output,
                audio_output,
                vis_output,
                current_generation_id,
                rerender_button,
            ],
        )

        refresh_btn.click(
            refresh_history,
            inputs=[history_list],
            outputs=[history_list],
            show_progress="minimal",
            show_progress_on=history_heading,
        )

        demo.load(fn=None, js=PIANO_ROLL_HOVER_JS)

    return demo


def classify_host(host):
    """Return "loopback", "tailscale", or "network" for a bind address.

    Hostnames other than localhost cannot be classified from the name, so they
    count as "network".
    """
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return "loopback" if host.lower() == "localhost" else "network"
    if address.is_loopback:
        return "loopback"
    if address in TAILSCALE_NETWORK:
        return "tailscale"
    return "network"


def main(argv=None):
    """Run the Gradio app."""
    parser = argparse.ArgumentParser(description="Run the Conductor Main UI.")
    parser.add_argument("--host", default="127.0.0.1", help="Address to bind to")
    parser.add_argument(
        "--port", type=int, help="Port to listen on (Gradio default: 7860)"
    )
    parser.add_argument(
        "--allow-network",
        action="store_true",
        help=(
            "Allow binding to a network address. Tailscale IPv4 addresses need no "
            f"login unless {PASSWORD_ENV_VAR} is set; any other network address "
            "requires it"
        ),
    )
    parser.add_argument(
        "--monitoring",
        action="store_true",
        help="Enable Gradio's traffic monitoring dashboard (URL printed at startup)",
    )
    args = parser.parse_args(argv)
    if args.port is not None and not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    access = classify_host(args.host)
    if access != "loopback" and not args.allow_network:
        parser.error("binding to a network address requires --allow-network")
    password = os.environ.get(PASSWORD_ENV_VAR) or None
    if access == "network" and not password:
        parser.error(
            f"binding to {args.host} requires {PASSWORD_ENV_VAR}; only loopback and "
            f"Tailscale IPv4 ({TAILSCALE_NETWORK}) addresses run without a login"
        )
    auth = (LOGIN_USERNAME, password) if access != "loopback" and password else None

    # Surface conductor_core (and app) log records on the console. Core only
    # emits records; configuring handlers is the application's responsibility.
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
    )

    default_soundfont = get_selected_soundfont()
    playback_status = is_playback_available(default_soundfont)
    playback_available, _ = playback_status
    if not playback_available:
        print(f"Warning: {get_playback_status_message(default_soundfont)}")

    if auth:
        print(
            f"Login required (username '{LOGIN_USERNAME}'). Traffic is plain HTTP "
            "and unencrypted on the network."
        )
    elif access == "tailscale":
        print(
            "Network access via Tailscale with no login: anyone on your tailnet "
            "can use this app and your API keys."
        )

    # Serve generations from disk instead of copying them into Gradio's cache,
    # so a deleted generation's URLs stop working. Core names every audio
    # render uniquely, so a re-render never reuses a served URL.
    artifact_root = str(Path(HISTORY_STORE.artifact_root).resolve())
    gr.set_static_paths([artifact_root])
    demo = create_demo(playback_status=playback_status)
    demo.launch(
        server_name=args.host,
        server_port=args.port,
        allowed_paths=[artifact_root],
        blocked_paths=[gr.utils.get_upload_folder()],
        share=False,
        auth=auth,
        enable_monitoring=args.monitoring,
        css=APP_CSS,
    )


if __name__ == "__main__":
    main()
