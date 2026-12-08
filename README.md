<div align="center">

<img src="icon.png" alt="Bro2HA Translator Logo" width="128" height="128" />

# Bro2HA Translator

### Real-Time In-Game & Desktop Speech Translation for Windows & macOS

[![Platform: Windows](https://img.shields.io/badge/Platform-Windows%2010%20%7C%2011-0078D6?style=flat-square&logo=windows&logoColor=white)](https://github.com)
[![Platform: macOS](https://img.shields.io/badge/Platform-macOS%2013%2B-000000?style=flat-square&logo=apple&logoColor=white)](#-macos)
[![Python: 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![STT: Faster--Whisper](https://img.shields.io/badge/STT-faster--whisper%20(CUDA%20%2F%20CPU)-76B900?style=flat-square&logo=nvidia&logoColor=white)](https://github.com/SYSTRAN/faster-whisper)
[![UI: PyQt6](https://img.shields.io/badge/GUI-PyQt6%20%26%20Cupertino%20Vibrancy-41CD52?style=flat-square&logo=qt&logoColor=white)](https://riverbankcomputing.com/software/pyqt/)
[![TTS: Windows SAPI 5](https://img.shields.io/badge/TTS-Offline%20Windows%20SAPI5-grey?style=flat-square)](https://github.com)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue?style=flat-square)](LICENSE)

*Translate what your foreign teammates are saying in Discord or games in real time — with zero background noise pollution, live bilingual transcriptions, and gamer-ready overlay pass-through.*

<img src="docs/screenshots/live-translation.png" alt="Live bilingual transcript" width="840" />

<img src="docs/screenshots/source-picker.png" alt="Choosing a sound source" width="560" /> <img src="docs/screenshots/settings.png" alt="Settings" width="270" />

<sub>Screenshots from the macOS version with sample phrases.</sub>

[macOS](#-macos) • [Features](#-key-features) • [Architecture](#-how-it-works) • [Quick Setup](#-quick-setup-1-click) • [Manual Installation](#-manual-installation) • [Controls & Hotkeys](#-controls--hotkeys) • [Translation Engines](#-translation-engines) • [Settings Deep Dive](#-configuration--settings) • [Troubleshooting](#-troubleshooting--faq)

---

</div>

## 💡 What is Bro2HA Translator?

**Bro2HA Translator** is a lightweight, low-latency live captioning and speech translation application built for Windows and macOS. It is designed specifically for gamers, streamers, and remote teams who play or communicate with non-English speakers (Russian, Ukrainian, Filipino/Tagalog, Spanish, French, German, Polish, Japanese, Chinese, and more).

Unlike standard speech-to-text tools that capture your entire desktop output (and get confused by background gunfire, explosions, footsteps, and Spotify music), Bro2HA Translator features **per-application WASAPI loopback capture**. It isolates and listens **strictly to the sound of one target application** (e.g. Discord, Telegram, a browser, or an in-game voice process) while completely ignoring all other audio on your system.

---

## ✨ Key Features

### 🎯 Surgical Per-Process Audio Capture
- **Isolate Any App:** Pick Discord, Steam voice, Chrome, or any active window from an auto-updating live process list.
- **Zero Audio Cross-Contamination:** Background games, music, and system alerts are 100% ignored.
- **Whole-PC Mode:** One-click toggle to listen to all audio output across the entire system when watching streams, videos, or foreign movies.
- **Translate My Voice (Microphone Mode):** One-click or hotkey toggle to transcribe your own microphone, translate your thoughts, and optionally speak the translation out loud via TTS.

### ⚡ Accelerated On-Device Speech Recognition (`faster-whisper`)
- **NVIDIA GPU Acceleration:** Automatically loads `faster-whisper` on CUDA (`int8_float16` / `float16`), delivering transcription times as fast as 150–250ms per sentence.
- **Automatic Fallback:** Runs smoothly on CPU using `int8` quantization if no compatible NVIDIA GPU is present.
- **Automatic Model Selection:** Defaults to the ultra-accurate `large-v3-turbo` on CUDA GPUs, and lightweight `small` on CPU. You can also manually choose between `tiny`, `base`, `small`, `medium`, `large-v3-turbo`, or `large-v3`.
- **100% Uncensored:** Suppresses asterisk masking tokens in the Whisper tokenizer so gaming callouts and swear words are transcribed verbatim without artificial censorship.
- **Anti-Hallucination Safety Net:** Discards phantom repetition loops and silent background hum before it reaches the UI.

### 🌐 Flexible Multi-Engine Translation Hub
- **Google Translate (Default & Free):** Uses an optimized persistent keep-alive session with multi-endpoint failover (`translate.googleapis.com` ➔ `clients5.google.com` ➔ `clients1-3` ➔ `deep-translator`). Requires no API keys and costs nothing.
- **DeepL API:** High-speed, natural translations using DeepL Free or Pro keys. Automatically falls back to Google for unsupported languages (such as Filipino/Tagalog).
- **OpenAI-Compatible Local & Cloud LLMs:** Direct support for OpenAI (`gpt-4o-mini`), OpenRouter, Groq, or local inference servers like **LM Studio** and **Ollama**.
- **Anthropic Claude:** Native integration with the Anthropic Messages API (`claude-haiku-5-5`, etc.).
- **Automatic Error Redirection:** If a custom API key runs out of quota or suffers network dropouts, translation automatically falls back to Google without dropping phrases.

### 🗣️ Offline Text-to-Speech (TTS)
- **Built-in Windows SAPI 5:** 100% offline text-to-speech with zero extra heavy machine learning dependencies.
- **Row-by-Row Speech (🔊):** Click the speaker icon on any translation row to hear it pronounced.
- **Voice Mic Auto-Speak:** When speaking into your microphone, your translated speech can be spoken out loud immediately to communicate two-way across language barriers.
- **Configurable Speech Rate & Language Matching:** Automatically matches the installed Windows voice to the target language LCID.

### 🎮 Gamer-First Overlay & Aesthetics
- **Apple Cupertino / Cyberpunk Aesthetic:** Dark translucent canvas (`WA_TranslucentBackground`) with smooth rounded corners, razor-thin hairline borders, and subtle macOS-style scrollbars.
- **6 Handcrafted Themes:** *Night Glass*, *Midnight*, *Graphite*, *Emerald*, *Violet*, and *Amber*.
- **Click-Through Transparency (`Ctrl + Shift + L`):** Turns the translator into a non-clickable ghost HUD that overlays directly over your fullscreen or borderless game without intercepting mouse clicks.
- **Always-on-Top (`📌`):** Keeps captions visible above games and streaming tools.
- **Live Voice Memos Equalizer:** Minimalist 4-bar audio activity indicator built right into the top toolbar.
- **Smart Auto-Scroll:** Stays glued to the latest sentence as long as you are at the bottom; stops scrolling automatically if you scroll up to inspect older messages.
- **Rolling History Limit:** Configurable buffer (`history_limit`, default 20) keeps the window uncluttered and memory minimal during multi-hour gaming sessions.

---

## 🏗️ Architecture

```mermaid
flowchart TD
    subgraph AudioCapture["1. Audio Ingestion (WASAPI)"]
        A1["Single App Mode\n(proc-tap + pycaw)"] --> M["Resample & Downmix\n(16kHz Mono Float32)"]
        A2["Whole-PC Mode\n(PyAudioWPatch Loopback)"] --> M
        A3["Microphone Mode\n(PyAudio Default Input)"] --> M
    end

    subgraph VAD["2. Voice Activity Detection & Chunking"]
        M --> V1{"RMS Energy > Threshold?"}
        V1 -- Yes --> V2["Accumulate Speech Chunks"]
        V2 -- "Every 0.85s (≥0.6s speech)" --> D1["Draft Packet (is_final=False)"]
        V1 -- "Silence ≥ 0.60s or Cap ≥ 9.5s" --> F1["Final Sentence (is_final=True)"]
    end

    subgraph STT["3. Speech-to-Text (CTranslate2)"]
        D1 --> W["faster-whisper Engine\n(CUDA int8_float16 / CPU int8)"]
        F1 --> W
        W --> T1["Original Text\n(Asterisks Unmasked & De-hallucinated)"]
    end

    subgraph Translation["4. Translation Routing"]
        T1 --> R{"Selected Backend"}
        R -- Default / Free --> G["Google FastTranslator\n(Keep-Alive + Failover)"]
        R -- API Key --> D["DeepL REST API"]
        R -- LLM --> O["OpenAI / Ollama / LM Studio"]
        R -- Claude --> C["Anthropic Messages API"]
        D -- On Error --> G
        O -- On Error --> G
        C -- On Error --> G
        G --> OUT["English Translated Sentence"]
    end

    subgraph Presentation["5. Presentation & Playback"]
        T1 --> UI["PyQt6 Synchronized Split-Screen\n(Left: Original | Right: Translated)"]
        OUT --> UI
        OUT -.-> TTS["Offline Windows SAPI 5\n(Per-row 🔊 or Auto-Mic)"]
    end
```

---

## 🍎 macOS

Works on Apple Silicon and Intel Macs with **macOS 13 Ventura or newer**. Python does not need to be installed.

```bash
git clone https://github.com/progamer132/Bro2HA-Translator.git
cd Bro2HA-Translator
./run.command
```

You can also double-click `run.command` in Finder. If you downloaded a ZIP and macOS blocks the file, run `bash run.command` in Terminal from the project folder.

The first start downloads Python and the libraries, and the first recognition downloads the Whisper model.

Permissions (System Settings › Privacy & Security), granted to Terminal:
- **Screen & System Audio Recording**: computer sound and single-app capture. Restart the app after allowing it.
- **Microphone**: "Translate my voice".

Differences from Windows: recognition runs on the CPU, the app list does not show which app is playing, read-aloud uses macOS voices. Default hotkeys use the **Control** key.

---

## 🚀 Quick Setup (1-Click)

The repository includes automated setup scripts that configure Python dependencies and create a dedicated Windows Desktop shortcut.

1. Ensure **[Python 3.10+](https://www.python.org/downloads/)** is installed on your Windows machine.
   > ⚠️ **Important:** During Python installation, make sure to check **"Add python.exe to PATH"**.
2. Download or clone this repository and extract it to a folder of your choice.
3. Double-click **`setup.bat`**.
   - It will install all required Python packages from `requirements.txt`.
   - It will execute `create_shortcut.ps1` to generate a **Bro2HA Translator** shortcut directly on your Windows Desktop (linked to `pythonw.exe` with the custom app icon).
4. Launch the application from your Desktop shortcut!
   - On the first start, `faster-whisper` will automatically download the Whisper model (~1.6 GB for `large-v3-turbo` on GPU, or ~0.5 GB for `small` on CPU) from Hugging Face into your local cache.

---

## 💻 Manual Installation

If you prefer installing dependencies manually inside a command prompt or virtual environment:

```powershell
# 1. Clone repository
git clone https://github.com/your-username/Bro2HA-Translator.git
cd Bro2HA-Translator

# 2. Install dependencies
python -m pip install --upgrade pip
pip install -r requirements.txt

# 3. Launch application
python app.py
```

*Alternatively, run `run.bat` at any time.*

---

## 🎮 Controls & Hotkeys

All hotkeys can be customized or rebound in **Settings (⚙) ➔ Hotkeys**.

| Action | Default Shortcut | Mouse / Interface Control | Description |
|:---|:---:|:---:|:---|
| **Click-Through Mode** | <kbd>Ctrl</kbd> + <kbd>Shift</kbd> + <kbd>L</kbd> | Settings Toggle | Makes window pass-through so clicks hit the game underneath |
| **Clear Transcript** | <kbd>Ctrl</kbd> + <kbd>Shift</kbd> + <kbd>X</kbd> | `Clear chat` button | Wipes both left and right conversation streams |
| **Stop Capture** | <kbd>Ctrl</kbd> + <kbd>Shift</kbd> + <kbd>S</kbd> | Header `● Stop` button | Stops recording audio and returns to the source picker |
| **Translate My Voice**| <kbd>Ctrl</kbd> + <kbd>Shift</kbd> + <kbd>M</kbd> | Sidebar `🎙` button | Toggles microphone speech-to-text mode |
| **Speak Last Message**| <kbd>Ctrl</kbd> + <kbd>Shift</kbd> + <kbd>R</kbd> | Row `🔊` button | Reads aloud the latest translation via Windows SAPI 5 |
| **Pin Always on Top** | — | Header `📌 Pin` button | Keeps translator above all fullscreen borderless windows |
| **Copy Text** | — | Row `Copy` button | Copies original or translated text to clipboard |
| **Move Window** | — | Click & drag header | Drags the frameless window anywhere across monitors |
| **Resize Window** | — | Drag bottom-right corner| Smoothly adjusts window dimensions |

---

## 🌐 Translation Engines

You can select and configure translation engines in **Settings (⚙) ➔ Translation Engine**.

```
┌────────────────────────────────────────────────────────────────────────┐
│ Translation Engine: [ Google (Free Default) ⌄ ]                        │
│ API Keys can be entered below or set in your Windows environment.      │
│ DeepL API Key:     [ •••••••••••••••••••••••••••••••• ]                │
│ OpenAI / Base URL: [ https://api.openai.com/v1      ]                │
│ OpenAI API Key:    [ •••••••••••••••••••••••••••••••• ]                │
│ Anthropic API Key: [ •••••••••••••••••••••••••••••••• ]                │
└────────────────────────────────────────────────────────────────────────┘
```

1. **Google (Default):**
   - No setup required, zero cost, instant response.
   - Includes automatic retry and failover across Google's public translation endpoints.
2. **DeepL:**
   - Add your key in the settings panel or set `DEEPL_API_KEY` in your environment.
   - Supports both DeepL Free (`...:fx`) and DeepL Pro.
3. **OpenAI / OpenRouter / Groq / Local LLMs:**
   - Set `openai_base_url` to `https://api.openai.com/v1`, `https://openrouter.ai/api/v1`, or a local endpoint like `http://localhost:1234/v1` (LM Studio) / `http://localhost:11434/v1` (Ollama).
   - Enter your `OPENAI_API_KEY` (leave blank if running a local model without auth).
4. **Anthropic Claude:**
   - Enter your `ANTHROPIC_API_KEY` or export it in your environment. Defaults to `claude-haiku-5-5` for fast turnaround.

---

## ⚙️ Configuration & Settings

Settings are stored in `settings.json` in the root folder. You can configure them either through the visual Settings UI or by editing the file directly:

```json
{
    "theme": "Night Glass",
    "font_family": "Segoe UI Variable Text, Segoe UI",
    "font_size": 15,
    "opacity": 0.96,
    "whisper_model": "auto",
    "src_lang": "auto",
    "tgt_lang": "en",
    "history_limit": 20,
    "silence_pause": 0.6,
    "window_width": 1120,
    "window_height": 640,
    "always_on_top": false,
    "translator_backend": "google",
    "tts_enabled": true,
    "tts_voice": "auto",
    "tts_rate": 0,
    "tts_mic_auto": true
}
```

### Parameter Reference
- `whisper_model`: `"auto"` (recommended — selects `large-v3-turbo` if CUDA GPU detected, else `small`), or explicitly `"tiny"`, `"base"`, `"small"`, `"medium"`, `"large-v3-turbo"`, `"large-v3"`.
- `beam_size`: Beam search width (`1` = fastest on low-end machines, `2` = balanced accuracy on GPU, `5` = maximum accuracy).
- `silence_pause`: Silence duration in seconds (default `0.6s`) required to finalize a sentence. Lower values produce faster output; higher values allow more natural pauses inside compound thoughts.
- `history_limit`: Number of rows kept in view (`20` by default). Set to `0` to keep unlimited history.
- `tts_mic_auto`: Automatically speaks your translated microphone output through Windows TTS so you don't have to press a button during gameplay.

---

## 📁 Repository Structure

```
Bro2HA-Translator/
│
├── app.py                  # PyQt6 GUI: main window, navigation rail, custom styling, app state
├── ui_components.py        # Custom UI widgets: level meter, app row, hotkey editor, settings modal
├── config.py               # Settings manager and color palettes (Night Glass, Midnight, Emerald...)
├── transcriber.py          # Multithreaded faster-whisper worker, VAD chunking, asterisk unmasking
├── translators.py          # Translation engine adapters: Google, DeepL, OpenAI-compat, Anthropic
├── tts.py                  # Windows SAPI 5 offline text-to-speech engine & worker thread
├── app_audio_capture.py    # Per-process audio capture using proc-tap + pycaw + process discovery
├── loopback_capture.py     # Whole-desktop audio loopback capture (WASAPI) and microphone input
├── cuda_setup.py           # Automatic registration of pip-installed NVIDIA cuBLAS / cuDNN DLLs
│
├── requirements.txt        # Python dependency manifest
├── setup.bat               # 1-click installer: installs requirements & creates desktop shortcut
├── run.bat                 # Direct startup batch file
├── create_shortcut.bat     # Helper batch file to trigger create_shortcut.ps1
├── create_shortcut.ps1     # PowerShell script creating Desktop shortcut with pythonw.exe & icon.ico
├── icon.ico                # Multi-resolution Windows executable icon
├── icon.png                # High-resolution application logo
└── settings.json           # Active application configuration state
```

---

## 🔧 Troubleshooting & FAQ

### 1. "CUDA is not found / using CPU instead"
- Bro2HA Translator includes `cuda_setup.py`, which automatically searches for and registers `nvidia-cublas-cu12` and `nvidia-cudnn-cu12` installed by pip into Windows DLL paths.
- Ensure your NVIDIA drivers are up to date from [nvidia.com/drivers](https://www.nvidia.com/Download/index.aspx).
- If your GPU has less than 4GB of VRAM, switch the Whisper model in Settings from `large-v3-turbo` to `small` or `base`.

### 2. "The target app doesn't appear in the Single Application list"
- Windows WASAPI sessions only register when an application has initialized an audio stream.
- Play a short sound in the target app (e.g. click a sound test in Discord or play a video in your browser), then click **Refresh** in the source picker.

### 3. "How do I add more TTS voices?"
- Bro2HA Translator uses native Windows SAPI voices so it works 100% offline without network lag.
- To install additional foreign language voices (e.g. Ukrainian, Filipino, Spanish, Japanese):
  1. Open Windows **Settings** ➔ **Time & Language** ➔ **Speech**.
  2. Click **Add voices** and select your desired language.
  3. Restart Bro2HA Translator; the new voice will automatically appear in Settings under Text-to-Speech.

### 4. "Clicks don't register on my game while the translator is open"
- Press <kbd>Ctrl</kbd> + <kbd>Shift</kbd> + <kbd>L</kbd> to toggle **Click-Through Mode**.
- When enabled, mouse clicks pass directly through the caption window into your game. Press <kbd>Ctrl</kbd> + <kbd>Shift</kbd> + <kbd>L</kbd> again whenever you want to interact with the translator.

---

## 👥 Contributors

- **[@progamer132](https://github.com/progamer132)** — Creator & Maintainer
- **[@mercooler666](https://github.com/mercooler666)** — Contributor

---

## 📜 License

This project is licensed under the **MIT License**. See the [LICENSE](LICENSE) file for full details.

---

<div align="center">
Built with ❤️ for multilingual gaming squads and global communities.
</div>
