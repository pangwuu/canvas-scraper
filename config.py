"""
config.py — Loads and validates configuration from config.json and environment variables.
"""

import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

CONFIG_PATH = Path("config.json")

REQUIRED_ENV_VARS = ["CANVAS_API_TOKEN", "CANVAS_BASE_URL"]

DEFAULTS = {
    "planning_horizon_days": 28,
    "default_hours_per_assignment": 2,
    "gemini_model": "gemini-2.0-flash",
    "daily_study_window_start": "09:00",
    "timezone": "Australia/Sydney",
    "watched_course_ids": [],
    "due_date_overrides": {},
}


def load_config() -> dict:
    """
    Load and validate configuration.

    Returns a merged dict of config.json settings and environment variables.
    Raises FileNotFoundError or ValueError on missing/invalid config.
    """
    if not CONFIG_PATH.exists():
        raise FileNotFoundError(
            "config.json not found. Copy config.example.json to config.json and fill in your settings."
        )

    with open(CONFIG_PATH) as f:
        config = json.load(f)

    # Inject environment variables
    config["canvas_api_token"] = os.getenv("CANVAS_API_TOKEN", "")
    config["canvas_base_url"] = os.getenv("CANVAS_BASE_URL", "").rstrip("/")
    config["google_credentials_path"] = os.getenv("GOOGLE_CREDENTIALS_PATH", "./credentials.json")
    # GEMINI_API_KEY is passed explicitly to genai.configure() in main.py
    config["gemini_api_key"] = os.getenv("GEMINI_API_KEY", "")

    # Validate required env vars
    missing = [v for v in REQUIRED_ENV_VARS if not config.get(v.lower())]
    if missing:
        raise ValueError(
            f"Missing required environment variable(s): {', '.join(missing)}. "
            "Check your .env file."
        )

    # Apply defaults for optional config keys
    for key, value in DEFAULTS.items():
        config.setdefault(key, value)

    return config
