from types import SimpleNamespace

import pytest
from conductor_core.errors import ProviderConnectionError

from conductor_main import generation_controls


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
        key: generation_controls.normalize_key_for_core(key) for key in expected_keys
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
        key: generation_controls.normalize_key_for_ui(key) for key in expected_keys
    } == expected_keys
    assert generation_controls.normalize_key_for_ui("not-a-key") is None


def test_model_settings_use_core_supported_effort_values():
    model_info = generation_controls.get_model_info()

    for provider, models in model_info["models"].items():
        for model, metadata in models.items():
            effort_options = metadata.get("effort_options", [])
            if effort_options:
                settings = generation_controls.get_model_settings(provider, model)
                adds_none = (
                    metadata.get("thinking_off") == "disabled"
                    and "none" not in effort_options
                )

                assert settings["effort_options"] == (
                    ["none", *effort_options] if adds_none else effort_options
                )
                assert settings["effort_value"] == settings["effort_options"][0]


def test_model_settings_follow_core_reasoning_and_temperature_metadata():
    model_info = generation_controls.get_model_info()

    for provider, models in model_info["models"].items():
        for model, metadata in models.items():
            settings = generation_controls.get_model_settings(provider, model)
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
        generation_controls,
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

    settings = generation_controls.get_model_settings("Google", "always-on")

    assert settings["show_thinking"] is False
    assert settings["show_effort"] is False
    assert settings["thinking_value"] is True


def test_model_settings_show_fixed_temperature_only_while_thinking(monkeypatch):
    monkeypatch.setattr(
        generation_controls,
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

    thinking = generation_controls.get_model_settings("Anthropic", "toggle-model", True)
    not_thinking = generation_controls.get_model_settings(
        "Anthropic", "toggle-model", False
    )

    assert thinking["show_temperature"] is True
    assert thinking["temperature_value"] == 1.0
    assert thinking["temperature_interactive"] is False
    assert not_thinking["temperature_value"] == 0.1
    assert not_thinking["temperature_interactive"] is True


def test_effort_models_that_can_disable_thinking_offer_none(monkeypatch):
    monkeypatch.setattr(
        generation_controls,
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

    off = generation_controls.get_model_settings("Anthropic", "adaptive-model")
    high = generation_controls.get_model_settings(
        "Anthropic", "adaptive-model", effort="high"
    )
    always_on = generation_controls.get_model_settings("Anthropic", "always-on-model")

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
        generation_controls,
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
    monkeypatch.setattr(generation_controls.gr, "update", lambda **kwargs: kwargs)

    _, temperature, thinking, effort, _, _, requested_effort = (
        generation_controls.sync_controls_for_effort(
            "Anthropic", "adaptive-model", False, "high", 0.4, "effort"
        )
    )
    _, off_temperature, off_thinking, _, _, _, _ = (
        generation_controls.sync_controls_for_effort(
            "Anthropic", "adaptive-model", True, "none", 0.4, "effort"
        )
    )
    _, hidden_temperature, _, _, _, _ = generation_controls.sync_controls_for_model(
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
        generation_controls,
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
    monkeypatch.setattr(generation_controls.gr, "update", lambda **kwargs: kwargs)

    _, temperature, _, effort, control, _ = generation_controls.sync_controls_for_model(
        "Google", "effort-b", True, "high", 0.6, "effort"
    )
    _, _, _, missing_effort, _, _ = generation_controls.sync_controls_for_model(
        "Google", "effort-b", True, "medium", 0.6, "effort"
    )
    _, _, toggle_kept, _, _, _ = generation_controls.sync_controls_for_model(
        "Google", "toggle-b", True, "low", 0.6, "toggle"
    )
    # An effort model's hidden checkbox is True; it must not switch reasoning on.
    _, _, toggle_from_effort, _, _, _ = generation_controls.sync_controls_for_model(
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
        generation_controls,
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

    settings = generation_controls.get_model_settings(
        "OpenAI", "openai-model", effort="none"
    )

    # Core's own "none" is an effort level, sent with use_thinking=True.
    assert settings["effort_value"] == "none"
    assert settings["thinking_value"] is True


def test_model_settings_inspect_only_the_selected_ollama_model(monkeypatch):
    inspected = []
    monkeypatch.setattr(
        generation_controls.ollama_api,
        "get_model_list",
        lambda request_timeout: ["gpt-oss", "qwen3"],
    )

    def get_model_status(model, request_timeout):
        assert request_timeout == 3.0
        inspected.append(model)
        return generation_controls.ollama_api.OllamaModelInspection(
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

    monkeypatch.setattr(
        generation_controls.ollama_api, "get_model_status", get_model_status
    )

    settings = generation_controls.get_model_settings("Ollama", "gpt-oss")

    assert inspected == ["gpt-oss"]
    assert settings["show_effort"] is True
    assert settings["effort_options"] == ["low", "medium", "high"]
    assert settings["thinking_value"] is True
    assert settings["show_temperature"] is True


def test_model_settings_show_no_reasoning_for_uninspectable_ollama_model(
    monkeypatch,
):
    warnings = []
    monkeypatch.setattr(generation_controls.gr, "Warning", warnings.append)
    monkeypatch.setattr(
        generation_controls.ollama_api,
        "get_model_list",
        lambda request_timeout: ["llama3"],
    )
    monkeypatch.setattr(
        generation_controls.ollama_api,
        "get_model_status",
        lambda model, request_timeout: (
            generation_controls.ollama_api.OllamaModelInspection(
                model, None, ProviderConnectionError("Ollama", "inspection unavailable")
            )
        ),
    )

    settings = generation_controls.get_model_settings("Ollama", "llama3")

    assert settings["show_thinking"] is False
    assert settings["show_effort"] is False
    assert settings["thinking_value"] is False
    assert settings["show_temperature"] is True
    assert warnings == [
        "Ollama model inspection failed; reasoning controls are unavailable."
    ]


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
        return generation_controls.ollama_api.OllamaModelInspection(model, config, None)

    monkeypatch.setattr(generation_controls.ollama_api, "get_model_list", discover)
    monkeypatch.setattr(generation_controls.ollama_api, "get_model_status", inspect)
    monkeypatch.setattr(generation_controls.gr, "update", lambda **kwargs: kwargs)
    stale_snapshot = {
        "provider": snapshot_provider,
        "model": snapshot_model,
        "choices": [(snapshot_model, snapshot_model)],
        "config": {},
    }

    model, temperature, thinking, _, _, snapshot = (
        generation_controls.sync_controls_for_thinking(
            "Ollama", "local-model", True, "low", 0.4, "toggle", stale_snapshot
        )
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
        return generation_controls.ollama_api.OllamaModelInspection(
            model, {"extended_thinking": True, "thinking_off": "disabled"}, None
        )

    monkeypatch.setattr(generation_controls.ollama_api, "get_model_list", discover)
    monkeypatch.setattr(generation_controls.ollama_api, "get_model_status", inspect)
    monkeypatch.setattr(generation_controls.gr, "Warning", warnings.append)
    initial = generation_controls.sync_controls_for_model("Ollama", "local-model")
    snapshot = initial[5]
    expected = ["list"] if failure == "list" else ["list", "inspect"]
    assert calls == expected
    assert snapshot["config"] == {}
    failed = False
    generation_controls.sync_controls_for_thinking(
        "Ollama", snapshot["model"], True, "low", 0.4, None, snapshot
    )
    assert calls == expected
    assert len(warnings) == 1
    refreshed = generation_controls.sync_controls_for_model(
        "Ollama", "local-model", True, "low", 0.4, None, snapshot
    )
    assert calls == [*expected, "list", "inspect"]
    assert refreshed[5]["config"]["extended_thinking"] is True


def test_get_providers_does_not_inspect_every_ollama_model(monkeypatch):
    monkeypatch.setattr(
        generation_controls.ollama_api,
        "get_model_list",
        lambda request_timeout: ["llama3"],
    )
    monkeypatch.setattr(
        generation_controls.ollama_api,
        "get_ollama_status",
        lambda: (_ for _ in ()).throw(AssertionError("must not inspect models")),
    )

    assert generation_controls.get_providers()[-1] == "Ollama"


@pytest.mark.parametrize(
    "error", [ProviderConnectionError("Ollama", "offline"), ImportError("missing SDK")]
)
def test_ollama_listing_failure_keeps_cloud_providers_available(monkeypatch, error):
    warnings = []

    def unavailable(request_timeout):
        assert request_timeout == 3.0
        raise error

    monkeypatch.setattr(generation_controls.ollama_api, "get_model_list", unavailable)
    monkeypatch.setattr(generation_controls.gr, "Warning", warnings.append)

    assert generation_controls.get_providers() == list(
        generation_controls.get_model_info()["models"]
    )
    assert generation_controls.get_models_for_provider("Ollama") == []
    assert warnings == ["Ollama discovery failed; check the service and SDK."]


def test_empty_ollama_catalog_does_not_report_discovery_failure(monkeypatch):
    warnings = []
    monkeypatch.setattr(
        generation_controls.ollama_api, "get_model_list", lambda request_timeout: []
    )
    monkeypatch.setattr(generation_controls.gr, "Warning", warnings.append)

    assert "Ollama" not in generation_controls.get_providers()
    assert generation_controls.get_models_for_provider("Ollama") == []
    assert warnings == []


@pytest.mark.parametrize(
    "error", [ProviderConnectionError("Ollama", "offline"), ImportError("missing SDK")]
)
def test_ollama_inspection_listing_failure_warns_without_guessing(monkeypatch, error):
    warnings = []

    def unavailable(model, request_timeout):
        assert request_timeout == 3.0
        raise error

    monkeypatch.setattr(generation_controls.ollama_api, "get_model_status", unavailable)
    monkeypatch.setattr(generation_controls.gr, "Warning", warnings.append)

    assert generation_controls.get_model_config("Ollama", "llama3") == {}
    assert warnings == ["Ollama discovery failed; check the service and SDK."]


def test_ollama_model_removed_between_listing_and_inspection(monkeypatch):
    warnings = []
    monkeypatch.setattr(
        generation_controls.ollama_api,
        "get_model_status",
        lambda model, request_timeout: None,
    )
    monkeypatch.setattr(generation_controls.gr, "Warning", warnings.append)

    assert generation_controls.get_model_config("Ollama", "removed") == {}
    assert warnings == ["The selected Ollama model is no longer installed."]


def test_context_size_is_only_shown_for_ollama(monkeypatch):
    monkeypatch.setattr(generation_controls.gr, "update", lambda **kwargs: kwargs)

    assert generation_controls.sync_context_size_for_provider("Ollama") == {
        "visible": True
    }
    # The selection is kept; run_loop only sends it for Ollama.
    assert generation_controls.sync_context_size_for_provider("OpenAI") == {
        "visible": False
    }


def test_history_controls_restore_known_effort_model_exactly(monkeypatch):
    monkeypatch.setattr(
        generation_controls,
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
    monkeypatch.setattr(generation_controls.gr, "update", lambda **kwargs: kwargs)

    updates = generation_controls.get_history_control_updates(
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
        generation_controls,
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
    monkeypatch.setattr(generation_controls.gr, "update", lambda **kwargs: kwargs)

    updates = generation_controls.get_history_control_updates(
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
        generation_controls,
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
    monkeypatch.setattr(generation_controls.gr, "update", lambda **kwargs: kwargs)

    updates = generation_controls.get_history_control_updates(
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
        generation_controls,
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
    monkeypatch.setattr(generation_controls.gr, "update", lambda **kwargs: kwargs)

    updates = generation_controls.get_history_control_updates(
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
        generation_controls,
        "get_model_info",
        lambda: {
            "models": {
                "Anthropic": {
                    "toggle-model": {"extended_thinking": True, "effort_options": []}
                }
            }
        },
    )
    monkeypatch.setattr(generation_controls.gr, "update", lambda **kwargs: kwargs)

    updates = generation_controls.get_history_control_updates(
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
        generation_controls,
        "get_model_info",
        lambda: {"models": {"Google": {"cloud-model": {}}}},
    )

    def discover_models(request_timeout):
        if not ollama_available:
            raise ProviderConnectionError("Ollama", "offline")
        return ["local-model"]

    monkeypatch.setattr(
        generation_controls.ollama_api, "get_model_list", discover_models
    )
    updates = generation_controls.get_history_control_updates(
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
        return generation_controls.ollama_api.OllamaModelInspection(
            model,
            {
                "extended_thinking": True,
                "effort_options": ["low", "medium", "high"],
            },
            None,
        )

    monkeypatch.setattr(
        generation_controls,
        "get_model_info",
        lambda: {"models": {"OpenAI": {"current-model": {}}}},
    )
    monkeypatch.setattr(
        generation_controls.ollama_api,
        "get_model_list",
        discover,
    )
    monkeypatch.setattr(
        generation_controls.ollama_api,
        "get_model_status",
        inspect,
    )
    monkeypatch.setattr(generation_controls.gr, "update", lambda **kwargs: kwargs)

    updates = generation_controls.get_history_control_updates(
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
    generation_controls.sync_controls_for_effort(
        "Ollama", "gemma4:e4b", True, "high", 0.5, "effort", updates.model_snapshot
    )
    assert calls == ["list", "gemma4:e4b"]


def test_history_controls_mark_missing_ollama_model_only(monkeypatch):
    calls = []

    def discover(request_timeout):
        calls.append("list")
        return ["other:latest"]

    monkeypatch.setattr(
        generation_controls,
        "get_model_info",
        lambda: {"models": {"OpenAI": {"current-model": {}}}},
    )
    monkeypatch.setattr(
        generation_controls.ollama_api,
        "get_model_list",
        discover,
    )
    monkeypatch.setattr(generation_controls.gr, "update", lambda **kwargs: kwargs)

    updates = generation_controls.get_history_control_updates(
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
    model, _, thinking, effort, _, snapshot = (
        generation_controls.sync_controls_for_thinking(
            "Ollama", "missing:latest", True, "low", 0.5, None, updates.model_snapshot
        )
    )
    assert calls == ["list"]
    assert model == {}
    assert snapshot["model"] == "missing:latest"
    assert thinking["visible"] is False
    assert effort["visible"] is False


def test_history_controls_preserve_ollama_when_service_unreachable(monkeypatch):
    monkeypatch.setattr(
        generation_controls,
        "get_model_info",
        lambda: {"models": {"OpenAI": {"current-model": {}}}},
    )

    def unavailable(request_timeout):
        raise ProviderConnectionError("Ollama", "offline")

    monkeypatch.setattr(generation_controls.ollama_api, "get_model_list", unavailable)
    monkeypatch.setattr(generation_controls.gr, "update", lambda **kwargs: kwargs)

    updates = generation_controls.get_history_control_updates(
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
