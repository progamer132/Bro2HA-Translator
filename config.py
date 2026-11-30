"""
config.py - Settings persistence, theme presets and defaults for Bro2HA Translator.
"""

import os
import copy
import json

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(BASE_DIR, "settings.json")

# Each theme defines the whole palette in one place.
THEMES = {
    "Night Glass": {
        "bg_color": "#070A14",
        "card_color": "#0E1322",
        "border_color": "#1E2638",
        "text_color": "#F3F5FB",
        "muted_color": "#7D8599",
        "accent_color": "#60A5FA",
        "trans_color": "#FDBA74",
    },
    "Midnight": {
        "bg_color": "#0B0D12",
        "card_color": "#151821",
        "border_color": "#232838",
        "text_color": "#E9ECF4",
        "muted_color": "#7C8398",
        "accent_color": "#7C9CFF",
        "trans_color": "#8FE3C5",
    },
    "Graphite": {
        "bg_color": "#101113",
        "card_color": "#1A1B1F",
        "border_color": "#2A2C32",
        "text_color": "#F2F2F4",
        "muted_color": "#8A8D96",
        "accent_color": "#A3A8B8",
        "trans_color": "#E5E7EB",
    },
    "Emerald": {
        "bg_color": "#0A100D",
        "card_color": "#121A15",
        "border_color": "#1F2D24",
        "text_color": "#E7F5EC",
        "muted_color": "#7D9A88",
        "accent_color": "#34D399",
        "trans_color": "#A7F3D0",
    },
    "Violet": {
        "bg_color": "#0E0B14",
        "card_color": "#171221",
        "border_color": "#2A2140",
        "text_color": "#F1EDFA",
        "muted_color": "#8F84A8",
        "accent_color": "#A78BFA",
        "trans_color": "#D8B4FE",
    },
    "Amber": {
        "bg_color": "#120E09",
        "card_color": "#1C160E",
        "border_color": "#3A2E1A",
        "text_color": "#FBF3E4",
        "muted_color": "#A08A64",
        "accent_color": "#FBBF24",
        "trans_color": "#FDE68A",
    },
}

DEFAULT_SETTINGS = {
    "theme": "Night Glass",
    **THEMES["Night Glass"],
    "font_family": "Segoe UI Variable Text, Segoe UI",
    "font_size": 15,
    "opacity": 0.96,
    # "auto" = large-v3-turbo on a CUDA GPU, small on CPU-only machines
    "whisper_model": "auto",
    "src_lang": "auto",
    "tgt_lang": "en",
    # Keep only the last N sentences in each pane (0 = never auto-delete)
    "history_limit": 20,
    # Silence (seconds) that ends a sentence. Lower = faster output, more splits
    "silence_pause": 0.6,
    "window_width": 1120,
    "window_height": 640,
    "split_ratio": 0.5,
    "always_on_top": False,
    # Global hotkeys (keyboard-library syntax). Empty string = disabled.
    "hotkeys": {
        "toggle_click_through": "ctrl+shift+l",
        "clear_chat": "ctrl+shift+x",
        "stop": "ctrl+shift+s",
        "voice_mic": "ctrl+shift+m",
        "speak_last": "ctrl+shift+r",
    },
    # Translation: google (free default) | deepl | openai | anthropic
    "translator_backend": "google",
    "openai_base_url": "https://api.openai.com/v1",
    "openai_model": "gpt-4o-mini",
    "anthropic_model": "claude-haiku-5-5",
    # API keys are optional: environment variables DEEPL_API_KEY, OPENAI_API_KEY, ANTHROPIC_API_KEY also work
    "api_keys": {"deepl": "", "openai": "", "anthropic": ""},
    # Text-to-speech (Windows SAPI voices)
    "tts_enabled": True,
    "tts_voice": "auto",
    "tts_rate": 0,
    "tts_mic_auto": True,   # speak every finished translation of my microphone
}


def load_settings() -> dict:
    settings = copy.deepcopy(DEFAULT_SETTINGS)
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                for k, v in saved.items():
                    if isinstance(v, dict) and isinstance(settings.get(k), dict):
                        settings[k] = {**settings[k], **v}
                    else:
                        settings[k] = v
        except Exception as e:
            print(f"[Config] Error loading settings.json: {e}")
    return settings


def save_settings(settings: dict):
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=4, ensure_ascii=False)
    except Exception as e:
        print(f"[Config] Error saving settings.json: {e}")


def apply_theme(settings: dict, theme_name: str) -> dict:
    """Copies a theme's palette into the settings dict."""
    if theme_name in THEMES:
        settings.update(THEMES[theme_name])
        settings["theme"] = theme_name
    return settings
