"""
translators.py - Translation backends.

Every backend exposes:
    translate(text, source_lang, target_lang) -> str
    supports(source_lang, target_lang) -> bool
    draft_ok: bool   (False = too slow for live drafts; only final sentences are translated)

Backends
  google     FastTranslator: Google's public endpoints, no key, free (default)
  deepl      DeepL REST API (DEEPL_API_KEY); no Filipino support, falls back to Google
  openai     Any OpenAI-compatible chat API: OpenAI, OpenRouter, Groq, LM Studio, Ollama...
  anthropic  Anthropic Messages API (ANTHROPIC_API_KEY)

make_translator() wraps the selected backend so that errors fall back to Google.
"""

import re
import json
import requests

UNMASK_PATTERNS = [
    # Whole-word masks only: (pattern, replacement). \1 refers to the captured suffix.
    (r"\bf\*+(ing|ed|er|ers)\b", r"fuck\1"),
    (r"\bf\*+k\b", "fuck"),
    (r"\bf\*+(?![a-zA-Z0-9*])", "fuck"),
    (r"\bb\*+(tch|itch)(es)?\b", r"bitch\2"),
    (r"\bb\*+es\b", "bitches"),
    (r"\bb\*+h\b", "bitch"),
    (r"\bb\*+(?![a-zA-Z0-9*])", "bitch"),
    (r"\bs\*+tty\b", "shitty"),
    (r"\bs\*+t\b", "shit"),
    (r"\bs\*+(?![a-zA-Z0-9*])", "shit"),
    (r"\ba\*+hole\b", "asshole"),
    (r"\ba\*+s\b", "ass"),
    (r"\bd\*+k\b", "dick"),
    (r"\bc\*+t\b", "cunt"),
    (r"\bp\*+y\b", "pussy"),
]

def unmask_profanity(text: str) -> str:
    """Unmasks asterisks in common swear words so translation is 100% unfiltered."""
    if not text:
        return ""
    for pat, rep in UNMASK_PATTERNS:
        text = re.sub(pat, rep, text, flags=re.IGNORECASE)
    # Remove only standalone asterisks; masks inside words are left untouched
    text = re.sub(r"(?<!\w)\*+(?!\w)", "", text)
    return text.strip()


class FastTranslator:
    name = "google"
    draft_ok = True

    """
    Persistent HTTP keep-alive session calling Google's lightweight endpoints
    with automatic fallbacks and error diagnostics.
    """
    def __init__(self):
        self.session = requests.Session()
        self.user_agent = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/122.0.0.0 Safari/537.36"
        )
        self.session.headers.update({"User-Agent": self.user_agent})
        adapter = requests.adapters.HTTPAdapter(pool_connections=10, pool_maxsize=10, max_retries=1)
        self.session.mount("https://", adapter)
        self.primary_url = "https://translate.googleapis.com/translate_a/single"
        self.fallback_url = "https://clients5.google.com/translate_a/t"

    def _parse_primary(self, text: str) -> str:
        data = json.loads(text)
        if isinstance(data, list) and len(data) > 0 and isinstance(data[0], list):
            parts = [item[0] for item in data[0] if item and len(item) > 0 and isinstance(item[0], str)]
            return "".join(parts)
        return ""

    def _parse_fallback(self, text: str) -> str:
        data = json.loads(text)
        if isinstance(data, list):
            if not data:
                return ""
            if isinstance(data[0], str):
                return " ".join(data)
            elif isinstance(data[0], list):
                parts = []
                for item in data:
                    if isinstance(item, list) and len(item) > 0 and isinstance(item[0], str):
                        parts.append(item[0])
                    elif isinstance(item, str):
                        parts.append(item)
                return " ".join(parts)
        elif isinstance(data, str):
            return data
        return ""

    def translate(self, text: str, source_lang: str, target_lang: str) -> str:
        if not text or not text.strip():
            return ""
        src = "auto" if source_lang == "auto" else source_lang.strip().lower()
        tgt = target_lang.strip().lower()
        if src == tgt and src != "auto":
            return text

        # 1. Primary: translate.googleapis.com
        try:
            params = {
                "client": "gtx",
                "sl": src,
                "tl": tgt,
                "dt": "t",
                "q": text
            }
            resp = self.session.get(self.primary_url, params=params, timeout=2.5)
            if resp.status_code == 200 and resp.text and resp.text.strip().startswith("["):
                translated = self._parse_primary(resp.text)
                if translated:
                    unmasked = unmask_profanity(translated)
                    return re.sub(r'\s+', ' ', unmasked).strip()
            else:
                body_prev = resp.text[:120].replace('\n', ' ') if resp.text else "<empty>"
                print(f"[Translator] Primary endpoint returned status {resp.status_code}: {body_prev}")
        except Exception as e:
            print(f"[Translator] Primary endpoint error: {e}")

        # 2. Fallback 1: clients5.google.com
        try:
            params_fb = {
                "client": "dict-chrome-ex",
                "sl": src,
                "tl": tgt,
                "q": text
            }
            resp = self.session.get(self.fallback_url, params=params_fb, timeout=2.5)
            if resp.status_code == 200 and resp.text and resp.text.strip():
                translated = self._parse_fallback(resp.text)
                if translated:
                    unmasked = unmask_profanity(translated)
                    return re.sub(r'\s+', ' ', unmasked).strip()
            else:
                body_prev = resp.text[:120].replace('\n', ' ') if resp.text else "<empty>"
                print(f"[Translator] Fallback 1 returned status {resp.status_code}: {body_prev}")
        except Exception as e:
            print(f"[Translator] Fallback 1 error: {e}")

        # 3. Fallback 2: Fresh session across clients endpoints or deep_translator
        try:
            fresh_session = requests.Session()
            fresh_session.headers.update({"User-Agent": self.user_agent})
            for host in ["clients1.google.com", "clients2.google.com", "clients3.google.com"]:
                try:
                    resp = fresh_session.get(
                        f"https://{host}/translate_a/t",
                        params={"client": "dict-chrome-ex", "sl": src, "tl": tgt, "q": text},
                        timeout=2.5
                    )
                    if resp.status_code == 200 and resp.text and resp.text.strip():
                        translated = self._parse_fallback(resp.text)
                        if translated:
                            unmasked = unmask_profanity(translated)
                            return re.sub(r'\s+', ' ', unmasked).strip()
                except Exception:
                    continue

            # Fallback to deep_translator
            from deep_translator import GoogleTranslator
            translated = GoogleTranslator(source=src, target=tgt).translate(text)
            if translated:
                unmasked = unmask_profanity(translated)
                return re.sub(r'\s+', ' ', unmasked).strip()
        except Exception as e3:
            print(f"[Translator] Fallback 2 error: {e3}")

        return re.sub(r'\s+', ' ', text).strip()



LANG_NAMES = {
    "en": "English", "ru": "Russian", "uk": "Ukrainian", "tl": "Filipino (Tagalog)",
    "es": "Spanish", "fr": "French", "de": "German", "pl": "Polish",
    "ja": "Japanese", "zh": "Chinese", "pt": "Brazilian Portuguese",
    "auto": "the detected source language",
}

# DeepL codes (EN needs a regional variant for targets)
DEEPL_TARGET = {"en": "EN-US", "ru": "RU", "uk": "UK", "es": "ES", "fr": "FR", "de": "DE",
                "pl": "PL", "ja": "JA", "zh": "ZH", "pt": "PT-BR"}
DEEPL_SOURCE = {"en": "EN", "ru": "RU", "uk": "UK", "es": "ES", "fr": "FR", "de": "DE",
                "pl": "PL", "ja": "JA", "zh": "ZH", "pt": "PT"}


def _short(code: str) -> str:
    return (code or "auto").split("-")[0].lower()


class DeepLBackend:
    name = "deepl"
    draft_ok = True

    def __init__(self, api_key: str, timeout: float = 4.0):
        self.api_key = api_key
        self.timeout = timeout
        # Keys ending in ':fx' belong to the free tier
        self.url = ("https://api-free.deepl.com/v2/translate" if api_key.endswith(":fx")
                    else "https://api.deepl.com/v2/translate")
        self.session = requests.Session()

    def supports(self, src, tgt) -> bool:
        return _short(tgt) in DEEPL_TARGET and (_short(src) == "auto" or _short(src) in DEEPL_SOURCE)

    def translate(self, text, src, tgt) -> str:
        body = {"text": [text], "target_lang": DEEPL_TARGET[_short(tgt)]}
        if _short(src) != "auto":
            body["source_lang"] = DEEPL_SOURCE[_short(src)]
        r = self.session.post(self.url, json=body, timeout=self.timeout,
                              headers={"Authorization": f"DeepL-Auth-Key {self.api_key}"})
        r.raise_for_status()
        return r.json()["translations"][0]["text"].strip()


def _interpreter_prompt(src, tgt) -> str:
    return ("You are a real-time interpreter. Translate the user's message from "
            f"{LANG_NAMES.get(_short(src), src)} to {LANG_NAMES.get(_short(tgt), tgt)}. "
            "Output only the translation, with no quotes, notes or explanations.")


class OpenAICompatBackend:
    """Works with any server that implements POST {base_url}/chat/completions
    (OpenAI, OpenRouter, Groq, LM Studio, Ollama's /v1 endpoint, ...)."""
    name = "openai"
    draft_ok = False

    def __init__(self, api_key: str, base_url: str, model: str, timeout: float = 15.0):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.session = requests.Session()

    def supports(self, src, tgt) -> bool:
        return True

    def translate(self, text, src, tgt) -> str:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        body = {
            "model": self.model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": _interpreter_prompt(src, tgt)},
                {"role": "user", "content": text},
            ],
        }
        r = self.session.post(f"{self.base_url}/chat/completions", json=body,
                              headers=headers, timeout=self.timeout)
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"].strip()


class AnthropicBackend:
    """Anthropic Messages API."""
    name = "anthropic"
    draft_ok = False
    API = "https://api.anthropic.com/v1/messages"

    def __init__(self, api_key: str, model: str, timeout: float = 15.0):
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.session = requests.Session()

    def supports(self, src, tgt) -> bool:
        return True

    def translate(self, text, src, tgt) -> str:
        body = {
            "model": self.model,
            "max_tokens": 400,
            "system": _interpreter_prompt(src, tgt),
            "messages": [{"role": "user", "content": text}],
        }
        r = self.session.post(self.API, json=body, timeout=self.timeout, headers={
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        })
        r.raise_for_status()
        parts = [b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text"]
        return "".join(parts).strip()


class FallbackTranslator:
    """Primary backend with Google as the safety net for errors and unsupported languages."""

    def __init__(self, primary, fallback: "FastTranslator"):
        self.primary = primary
        self.fallback = fallback
        self.draft_ok = getattr(primary, "draft_ok", True)
        self.name = primary.name

    def translate(self, text, src, tgt) -> str:
        if self.primary.supports(src, tgt):
            try:
                out = self.primary.translate(text, src, tgt)
                if out:
                    return re.sub(r"\s+", " ", unmask_profanity(out)).strip()
            except Exception as e:
                print(f"[Translator] {self.primary.name} failed, using Google: {e}")
        return self.fallback.translate(text, src, tgt)


def make_translator(cfg: dict, google: "FastTranslator" = None):
    """Builds the translator selected in settings. Returns the Google translator when that is chosen
    or when the selected backend has no key / cannot start."""
    import os
    google = google or FastTranslator()
    backend = (cfg.get("translator_backend") or "google").lower()
    keys = cfg.get("api_keys", {}) or {}

    def key_for(name: str, env: str) -> str:
        return (keys.get(name) or os.environ.get(env, "")).strip()

    try:
        if backend == "deepl":
            k = key_for("deepl", "DEEPL_API_KEY")
            if k:
                return FallbackTranslator(DeepLBackend(k), google)
        elif backend == "openai":
            base = cfg.get("openai_base_url", "https://api.openai.com/v1")
            k = key_for("openai", "OPENAI_API_KEY")
            local = "localhost" in base or "127.0.0.1" in base
            if k or local:
                model = cfg.get("openai_model", "gpt-4o-mini")
                return FallbackTranslator(OpenAICompatBackend(k, base, model), google)
        elif backend == "anthropic":
            k = key_for("anthropic", "ANTHROPIC_API_KEY")
            if k:
                model = cfg.get("anthropic_model", "claude-haiku-5-5")
                return FallbackTranslator(AnthropicBackend(k, model), google)
    except Exception as e:
        print(f"[Translator] Could not start '{backend}': {e}; using Google")
    return google
