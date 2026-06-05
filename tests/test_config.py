"""
tests/test_config.py — Tests for config.py

Covers:
  - Valid config loads and merges env vars correctly
  - Trailing slash stripped from CANVAS_BASE_URL
  - FileNotFoundError on missing config.json
  - ValueError on missing CANVAS_API_TOKEN
  - ValueError on missing CANVAS_BASE_URL
  - Config-file values override defaults
  - All defaults applied when optional keys are absent
"""

import json
from unittest.mock import patch

import pytest

import config as config_module


class TestLoadConfig:
    def test_valid_config_loads_successfully(self, tmp_path, monkeypatch):
        config_file = tmp_path / "config.json"
        config_file.write_text(json.dumps({"study_hours_per_day": {"monday": 3}}))

        monkeypatch.setenv("CANVAS_API_TOKEN", "mytoken")
        monkeypatch.setenv("CANVAS_BASE_URL", "https://canvas.example.com")
        monkeypatch.setenv("GEMINI_API_KEY", "AIzaSy-fake-key")

        with patch.object(config_module, "CONFIG_PATH", config_file):
            result = config_module.load_config()

        assert result["canvas_api_token"] == "mytoken"
        assert result["gemini_api_key"] == "AIzaSy-fake-key"
        assert result["study_hours_per_day"] == {"monday": 3}

    def test_trailing_slash_stripped_from_base_url(self, tmp_path, monkeypatch):
        config_file = tmp_path / "config.json"
        config_file.write_text("{}")

        monkeypatch.setenv("CANVAS_API_TOKEN", "tok")
        monkeypatch.setenv("CANVAS_BASE_URL", "https://canvas.example.com/")

        with patch.object(config_module, "CONFIG_PATH", config_file):
            result = config_module.load_config()

        assert result["canvas_base_url"] == "https://canvas.example.com"

    def test_missing_config_json_raises_file_not_found(self, tmp_path, monkeypatch):
        monkeypatch.setenv("CANVAS_API_TOKEN", "tok")
        monkeypatch.setenv("CANVAS_BASE_URL", "https://canvas.example.com")

        with patch.object(config_module, "CONFIG_PATH", tmp_path / "missing.json"):
            with pytest.raises(FileNotFoundError, match="config.json"):
                config_module.load_config()

    def test_missing_canvas_api_token_raises_value_error(self, tmp_path, monkeypatch):
        config_file = tmp_path / "config.json"
        config_file.write_text("{}")

        monkeypatch.delenv("CANVAS_API_TOKEN", raising=False)
        monkeypatch.setenv("CANVAS_BASE_URL", "https://canvas.example.com")

        with patch.object(config_module, "CONFIG_PATH", config_file):
            with pytest.raises(ValueError, match="CANVAS_API_TOKEN"):
                config_module.load_config()

    def test_missing_canvas_base_url_raises_value_error(self, tmp_path, monkeypatch):
        config_file = tmp_path / "config.json"
        config_file.write_text("{}")

        monkeypatch.setenv("CANVAS_API_TOKEN", "tok")
        monkeypatch.delenv("CANVAS_BASE_URL", raising=False)

        with patch.object(config_module, "CONFIG_PATH", config_file):
            with pytest.raises(ValueError, match="CANVAS_BASE_URL"):
                config_module.load_config()

    def test_defaults_applied_when_optional_keys_absent(self, tmp_path, monkeypatch):
        config_file = tmp_path / "config.json"
        config_file.write_text("{}")

        monkeypatch.setenv("CANVAS_API_TOKEN", "tok")
        monkeypatch.setenv("CANVAS_BASE_URL", "https://canvas.example.com")

        with patch.object(config_module, "CONFIG_PATH", config_file):
            result = config_module.load_config()

        assert result["planning_horizon_days"] == 28
        assert result["default_hours_per_assignment"] == 2
        assert result["gemini_model"] == "gemini-2.0-flash"
        assert result["daily_study_window_start"] == "09:00"
        assert result["timezone"] == "Australia/Sydney"
        assert result["watched_course_ids"] == []
        assert result["due_date_overrides"] == {}

    def test_config_file_values_override_defaults(self, tmp_path, monkeypatch):
        config_data = {
            "planning_horizon_days": 14,
            "default_hours_per_assignment": 5,
            "gemini_model": "gemini-1.5-pro",
        }
        config_file = tmp_path / "config.json"
        config_file.write_text(json.dumps(config_data))

        monkeypatch.setenv("CANVAS_API_TOKEN", "tok")
        monkeypatch.setenv("CANVAS_BASE_URL", "https://canvas.example.com")

        with patch.object(config_module, "CONFIG_PATH", config_file):
            result = config_module.load_config()

        assert result["planning_horizon_days"] == 14
        assert result["default_hours_per_assignment"] == 5
        assert result["gemini_model"] == "gemini-1.5-pro"

    def test_google_credentials_path_defaults_to_local_file(self, tmp_path, monkeypatch):
        config_file = tmp_path / "config.json"
        config_file.write_text("{}")

        monkeypatch.setenv("CANVAS_API_TOKEN", "tok")
        monkeypatch.setenv("CANVAS_BASE_URL", "https://canvas.example.com")
        monkeypatch.delenv("GOOGLE_CREDENTIALS_PATH", raising=False)

        with patch.object(config_module, "CONFIG_PATH", config_file):
            result = config_module.load_config()

        assert result["google_credentials_path"] == "./credentials.json"

    def test_google_credentials_path_overridable_via_env(self, tmp_path, monkeypatch):
        config_file = tmp_path / "config.json"
        config_file.write_text("{}")

        monkeypatch.setenv("CANVAS_API_TOKEN", "tok")
        monkeypatch.setenv("CANVAS_BASE_URL", "https://canvas.example.com")
        monkeypatch.setenv("GOOGLE_CREDENTIALS_PATH", "/home/user/gcreds.json")

        with patch.object(config_module, "CONFIG_PATH", config_file):
            result = config_module.load_config()

        assert result["google_credentials_path"] == "/home/user/gcreds.json"
