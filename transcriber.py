"""
transcriber.py - High-Speed Uncensored Faster-Whisper + Keep-Alive Google Translate
Features:
- 100% Uncensored: Dynamically suppresses asterisk tokens in tokenizer so Whisper cannot censor words.
- Anti-hallucination guards & repetition safety net without initial_prompt poisoning.
- Parallelized: Emits original text immediately, translates asynchronously via persistent requests.Session.
- Period stripping: Strips periods while preserving ?, ! and decimal numbers.
- Unmasks asterisks in English translation.
- Console diagnostics: [Device: cuda | Model: small | Whisper: XXms | Translate: XXms]
"""

import cuda_setup

import re
import time
import queue
import threading
import numpy as np
from concurrent.futures import ThreadPoolExecutor
import ctranslate2
from faster_whisper import WhisperModel

def is_repetition_hallucination(text: str) -> bool:
    """
    Detects if any 1-to-4 word phrase repeats 4 or more times consecutively,
    ignoring commas, periods, and extra whitespace.
    """
    if not text:
        return False
    words = re.findall(r"[\w'-]+", text.lower())
    n = len(words)
    if n < 4:
        return False
    for k in range(1, 5):
        if 4 * k > n:
            break
        for i in range(n - 4 * k + 1):
            phrase = words[i : i + k]
            if (words[i + k : i + 2 * k] == phrase and
                words[i + 2 * k : i + 3 * k] == phrase and
                words[i + 3 * k : i + 4 * k] == phrase):
                return True
    return False

from translators import FastTranslator


class TranscriberWorker(threading.Thread):
    def __init__(self, audio_queue, orig_callback, trans_callback, status_callback=None,
                 source_lang="auto", target_lang="en", model_name="auto", device_callback=None,
                 beam_size=2, translator=None):
        super().__init__(daemon=True)
        self.audio_queue = audio_queue
        self.orig_callback = orig_callback      # Emitted immediately when Whisper finishes
        self.trans_callback = trans_callback    # Emitted when translation finishes
        self.status_callback = status_callback
        self.device_callback = device_callback
        self.source_lang = source_lang.strip().lower()
        self.target_lang = target_lang.strip().lower()
        self.model_name = model_name
        self.beam_size = max(1, int(beam_size))
        self.running = False
        self.model = None
        self.device_used = "cpu"
        self.compute_type = "int8"
        self.asterisk_token_ids = [-1]
        
        self.latest_finalized_sentence_id = 0
        self.last_draft_sid = -1
        self.last_draft_text = ""
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Translator")
        self.translator = translator or FastTranslator()

    def set_languages(self, source_lang, target_lang):
        self.source_lang = source_lang.strip().lower()
        self.target_lang = target_lang.strip().lower()
        print(f"[Transcriber] Language updated: {self.source_lang} -> {self.target_lang}")

    def switch_model(self, model_name: str):
        """Switches Whisper model dynamically (e.g. tiny, base, small, large-v3-turbo)."""
        if model_name != self.model_name:
            self.model_name = model_name
            self._load_model()

    def _extract_asterisk_tokens(self):
        """Suppresses all token IDs containing '*' so Whisper physically cannot censor words."""
        self.asterisk_token_ids = [-1]
        try:
            vocab = self.model.hf_tokenizer.get_vocab()
            for tok_str, tok_id in vocab.items():
                if "*" in tok_str:
                    self.asterisk_token_ids.append(tok_id)
        except Exception as e:
            print(f"[Transcriber] Token suppression warning: {e}")

    def resolve_model_name(self) -> str:
        if self.model_name and self.model_name != "auto":
            return self.model_name
        return "large-v3-turbo" if ctranslate2.get_cuda_device_count() > 0 else "small"

    def _warm_up(self):
        """Runs one silent decode so the first real sentence does not pay CUDA init cost."""
        try:
            self.model.transcribe(np.zeros(8000, dtype=np.float32), language="ru",
                                  beam_size=1, without_timestamps=True, vad_filter=False)
        except Exception as e:
            print(f"[Transcriber] Warm-up skipped: {e}")

    def _load_model(self):
        """Loads Faster-Whisper on CUDA (int8_float16 / float16) with CPU int8 fallback."""
        self.loaded_model_name = self.resolve_model_name()
        cuda_available = ctranslate2.get_cuda_device_count() > 0
        if cuda_available:
            for ct in ["int8_float16", "float16"]:
                try:
                    if self.status_callback:
                        self.status_callback(f"Loading Whisper {self.loaded_model_name} (CUDA {ct})...")
                    self.model = WhisperModel(self.loaded_model_name, device="cuda", compute_type=ct)
                    self.device_used = "cuda"
                    self.compute_type = ct
                    self._extract_asterisk_tokens()
                    self._warm_up()
                    if self.status_callback:
                        self.status_callback(f"Model ready (CUDA {ct})")
                    if self.device_callback:
                        self.device_callback(self.device_used)
                    print(f"[Transcriber] Loaded {self.model_name} on CUDA ({ct}) | Suppressed {len(self.asterisk_token_ids)} asterisk tokens")
                    return
                except Exception as e:
                    print(f"[Transcriber] CUDA {ct} init failed: {e}")

        # CPU Fallback: a large model is far too slow on CPU, so 'auto' drops to small
        if self.model_name == "auto":
            self.loaded_model_name = "small"
        try:
            if self.status_callback:
                self.status_callback(f"Loading Whisper {self.loaded_model_name} (CPU int8)...")
            self.model = WhisperModel(self.loaded_model_name, device="cpu", compute_type="int8")
            self.device_used = "cpu"
            self.compute_type = "int8"
            self._extract_asterisk_tokens()
            if self.status_callback:
                self.status_callback("Model ready (CPU int8)")
            if self.device_callback:
                self.device_callback(self.device_used)
            print(f"[Transcriber] Loaded {self.model_name} on CPU (int8)")
        except Exception as e:
            print(f"[Transcriber] Model load fatal error: {e}")
            if self.status_callback:
                self.status_callback(f"Load error: {e}")

    def _async_translate(self, sentence_id: int, clean_orig: str, effective_src: str, target_lang: str,
                         audio_dur_s: float, whisper_ms: int, is_final: bool):
        # Ignore late draft responses if a newer sentence was already finalized
        if not is_final and sentence_id <= self.latest_finalized_sentence_id:
            return
        # LLM backends are too slow for per-draft calls: they translate finals only
        if not is_final and not getattr(self.translator, "draft_ok", True):
            return

        t1 = time.time()
        clean_trans = self.translator.translate(clean_orig, effective_src, target_lang)
        trans_ms = int((time.time() - t1) * 1000)

        if not is_final and sentence_id <= self.latest_finalized_sentence_id:
            return

        if is_final:
            self.latest_finalized_sentence_id = max(self.latest_finalized_sentence_id, sentence_id)
            if sentence_id == self.last_draft_sid:
                self.last_draft_sid = -1
                self.last_draft_text = ""

        status_str = "FINAL" if is_final else "DRAFT"
        print(f"[Sentence #{sentence_id} | {status_str} | Audio: {audio_dur_s:.1f}s | Whisper: {whisper_ms}ms | Translate: {trans_ms}ms]")

        if self.trans_callback:
            self.trans_callback(sentence_id, clean_trans, is_final)

    def run(self):
        self.running = True
        self._load_model()
        if not self.model:
            return

        while self.running:
            try:
                item = self.audio_queue.get(timeout=0.3)
            except queue.Empty:
                continue

            if item is None:
                break

            if isinstance(item, tuple) and len(item) == 3:
                sentence_id, audio_segment, is_final = item
            else:
                sentence_id, audio_segment, is_final = 0, item, True

            try:
                # Prevent stale draft lag: ignore drafts for already finalized sentences
                if not is_final and sentence_id <= self.latest_finalized_sentence_id:
                    continue

                # Lookahead in queue: collapse older drafts if newer item for same/newer sentence is waiting
                if not is_final:
                    try:
                        while not self.audio_queue.empty():
                            next_item = self.audio_queue.get_nowait()
                            if next_item is None:
                                self.audio_queue.put_nowait(None)
                                break
                            if isinstance(next_item, tuple) and len(next_item) == 3:
                                next_sid, next_audio, next_final = next_item
                                if next_sid >= sentence_id:
                                    self.audio_queue.task_done()
                                    sentence_id, audio_segment, is_final = next_sid, next_audio, next_final
                                    if next_final:
                                        break
                                else:
                                    self.audio_queue.put_nowait(next_item)
                                    break
                            else:
                                self.audio_queue.task_done()
                                sentence_id, audio_segment, is_final = 0, next_item, True
                                break
                    except Exception:
                        pass

                # RMS audio energy floor check to drop background hum or faint silence
                rms = float(np.sqrt(np.mean(audio_segment ** 2))) if len(audio_segment) > 0 else 0.0
                if rms < 0.005:
                    continue

                t0 = time.time()
                audio_dur_s = len(audio_segment) / 16000.0
                # Explicit language code (only None if auto)
                lang_param = None if self.source_lang == "auto" else self.source_lang

                # Decoding with configured beam size and anti-loop guards
                segments, info = self.model.transcribe(
                    audio_segment,
                    language=lang_param,
                    initial_prompt=None,
                    suppress_tokens=self.asterisk_token_ids,
                    beam_size=self.beam_size,
                    temperature=0.0,
                    condition_on_previous_text=False,
                    repetition_penalty=1.2,
                    no_repeat_ngram_size=3,
                    compression_ratio_threshold=2.2,
                    log_prob_threshold=-1.0,
                    no_speech_threshold=0.6,
                    word_timestamps=False,
                    without_timestamps=True,
                    vad_filter=True,
                    vad_parameters={"min_silence_duration_ms": 300, "threshold": 0.55}
                )

                # Filter hallucinated, low-probability, or repetitive segments
                texts = []
                for s in segments:
                    if not s.text or not s.text.strip():
                        continue
                    if s.no_speech_prob is not None and s.no_speech_prob > 0.6:
                        continue
                    if s.compression_ratio is not None and s.compression_ratio > 2.2:
                        continue
                    if s.avg_logprob is not None and s.avg_logprob < -1.0:
                        continue
                    texts.append(s.text.strip())

                if not texts:
                    continue

                raw_text = " ".join(texts).strip()
                # Keep sentence structure and punctuation for translation
                clean_orig = re.sub(r'\s+', ' ', raw_text).strip()
                if not clean_orig:
                    continue

                # Hard repetition safety net: drop chunk if any 1-4 word phrase repeats >= 4 times
                if is_repetition_hallucination(clean_orig):
                    print(f"[Transcriber] Dropped hallucination loop: {clean_orig}")
                    continue

                if is_final:
                    self.latest_finalized_sentence_id = max(self.latest_finalized_sentence_id, sentence_id)
                elif sentence_id <= self.latest_finalized_sentence_id:
                    continue

                whisper_ms = int((time.time() - t0) * 1000)

                # 1. PARALLELIZATION: Emit original text immediately!
                if self.orig_callback:
                    self.orig_callback(sentence_id, clean_orig, is_final)

                # 2. Prevent rate-limit spam: skip sending duplicate translation if draft text hasn't changed
                if not is_final:
                    if sentence_id == self.last_draft_sid and clean_orig == self.last_draft_text:
                        continue
                    self.last_draft_sid = sentence_id
                    self.last_draft_text = clean_orig
                else:
                    if sentence_id == self.last_draft_sid:
                        self.last_draft_sid = -1
                        self.last_draft_text = ""

                # 3. Dispatch translation asynchronously
                detected_lang = getattr(info, "language", "auto")
                effective_src = detected_lang if self.source_lang == "auto" else self.source_lang

                self.executor.submit(
                    self._async_translate,
                    sentence_id,
                    clean_orig,
                    effective_src,
                    self.target_lang,
                    audio_dur_s,
                    whisper_ms,
                    is_final
                )

            except Exception as e:
                print(f"[Transcriber] Loop error: {e}")
            finally:
                self.audio_queue.task_done()

    def stop(self):
        self.running = False
        self.executor.shutdown(wait=False)
