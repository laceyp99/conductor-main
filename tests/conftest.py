"""Isolation applied to every test."""

import pytest

from conductor_main import app, generation_controls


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
    monkeypatch.setattr(
        generation_controls.ollama_api, "get_model_list", lambda request_timeout: []
    )
    monkeypatch.setattr(
        generation_controls.ollama_api,
        "get_model_status",
        lambda model, request_timeout: None,
    )
