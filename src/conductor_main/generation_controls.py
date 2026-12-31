"""Generation form controls derived from Core's model metadata.

Discovers providers and models, decides which reasoning and temperature controls
a model needs, and restores the form from a saved generation. Nothing here reads
saved files or changes the loop on screen; app.py wires these to components.
"""

from dataclasses import dataclass

import gradio as gr
from conductor_core import ProviderError
from conductor_core.music import ENHARMONIC_NOTE_NAMES, get_model_info
from conductor_core.providers import ollama as ollama_api

DEFAULT_TEMPERATURE = 0.1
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


def normalize_key_for_core(key):
    """Translate combined black-key UI labels to Core's sharp spelling."""
    return SHARP_KEY_ALIASES.get(key, key)


def normalize_key_for_ui(key):
    """Coerce a supported Core key spelling to its 12-note UI choice."""
    if not isinstance(key, str):
        return None

    return CORE_KEY_TO_UI.get(normalize_key_for_core(key))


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
    """Include Ollama only when discovery returns installed models."""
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
    """List registered cloud models or discover installed Ollama models."""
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
