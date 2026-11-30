"""
tts.py - Text-to-speech through Windows' built-in SAPI 5 voices (offline, no extra packages).

Speaker runs in its own thread. speak() queues a message; stop() cancels the current
utterance and everything queued. Messages are spoken in the order they were queued.

Voices come from Windows: Settings > Time & language > Speech. Install more voices there
(for example Filipino or Ukrainian) and they appear in the voice list automatically.
"""

import queue
import threading
import time

# Windows LCIDs (hex) for the languages the app translates into
LANG_LCID = {
    "en": "409", "ru": "419", "uk": "422", "tl": "464", "es": "40a", "fr": "40c",
    "de": "407", "pl": "415", "ja": "411", "zh": "804", "pt": "416",
}

SVSF_ASYNC = 1
SVSF_PURGE_BEFORE_SPEAK = 2
SRSE_IS_SPEAKING = 2


def _lcid_of(token) -> str:
    try:
        return token.GetAttribute("Language").split(";")[0].strip().lower()
    except Exception:
        return ""


def list_voices() -> list:
    """Returns [(name, lcid_hex)] for every installed SAPI voice. Safe to call from the GUI thread."""
    import comtypes
    import comtypes.client
    comtypes.CoInitialize()
    try:
        voice = comtypes.client.CreateObject("SAPI.SpVoice")
        out = []
        for tok in voice.GetVoices():
            out.append((tok.GetDescription(), _lcid_of(tok)))
        return out
    except Exception as e:
        print(f"[TTS] Could not list voices: {e}")
        return []
    finally:
        comtypes.CoUninitialize()


class Speaker:
    def __init__(self):
        self.enabled = True
        self.voice_name = "auto"   # "auto" = pick a voice for the message language
        self.rate = 0              # SAPI rate: -10 (slow) .. 10 (fast)
        self._q = queue.Queue()
        self._gen = 0              # bumped by stop(); older messages are dropped
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, name="TTS", daemon=True)
        self._thread.start()

    # ---- public API
    def speak(self, text: str, lang: str = "en"):
        if not self.enabled or not text or not text.strip():
            return
        with self._lock:
            self._q.put((self._gen, text.strip(), lang))

    def stop(self):
        with self._lock:
            self._gen += 1
            while True:
                try:
                    self._q.get_nowait()
                except queue.Empty:
                    break

    def is_speaking(self) -> bool:
        return not self._q.empty()

    def shutdown(self):
        self.stop()
        self._q.put(None)

    # ---- worker
    def _pick_token(self, voice, lang: str):
        tokens = list(voice.GetVoices())
        if self.voice_name and self.voice_name != "auto":
            for tok in tokens:
                if tok.GetDescription() == self.voice_name:
                    return tok
        lcid = LANG_LCID.get((lang or "en").split("-")[0].lower(), "409")
        for tok in tokens:
            if _lcid_of(tok) == lcid:
                return tok
        return None

    def _run(self):
        try:
            import comtypes
            import comtypes.client
            comtypes.CoInitialize()
            voice = comtypes.client.CreateObject("SAPI.SpVoice")
        except Exception as e:
            print(f"[TTS] SAPI unavailable: {e}")
            return

        while True:
            item = self._q.get()
            if item is None:
                break
            gen, text, lang = item
            if gen != self._gen:
                continue
            try:
                tok = self._pick_token(voice, lang)
                if tok is not None:
                    voice.Voice = tok
                voice.Rate = int(self.rate)
                voice.Speak(text, SVSF_ASYNC)
                # Wait for the utterance, but honour stop() immediately
                while voice.Status.RunningState == SRSE_IS_SPEAKING:
                    if gen != self._gen:
                        voice.Speak("", SVSF_PURGE_BEFORE_SPEAK | SVSF_ASYNC)
                        break
                    time.sleep(0.05)
            except Exception as e:
                print(f"[TTS] Speak failed: {e}")
