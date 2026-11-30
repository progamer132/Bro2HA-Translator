"""
loopback_capture.py - High-Performance Windows WASAPI Loopback Audio Capture
Strictly listens to desktop/Discord audio output without touching microphones.
"""

import time
import threading
import numpy as np
import scipy.signal
import pyaudiowpatch as pyaudio

TARGET_SAMPLE_RATE = 16000  # Faster-Whisper required sample rate

def get_wasapi_loopback_devices():
    """
    Returns (devices_list, default_device_info).
    Populates ONLY WASAPI Loopback devices (desktop/headphone audio).
    """
    devices = []
    default_dev = None
    p = pyaudio.PyAudio()
    try:
        try:
            default_dev = p.get_default_wasapi_loopback()
        except Exception as e:
            print(f"[WASAPI] Warning: default loopback query failed: {e}")

        for dev in p.get_loopback_device_info_generator():
            devices.append({
                "index": dev["index"],
                "name": dev["name"],
                "defaultSampleRate": int(dev["defaultSampleRate"]),
                "maxInputChannels": int(dev["maxInputChannels"])
            })
    finally:
        p.terminate()

    return devices, default_dev


def get_default_input_device():
    """Returns the default microphone in the same dict shape as the loopback devices."""
    p = pyaudio.PyAudio()
    try:
        info = p.get_default_input_device_info()
    finally:
        p.terminate()
    return {
        "index": info["index"],
        "name": info["name"],
        "defaultSampleRate": int(info["defaultSampleRate"]),
        "maxInputChannels": int(info["maxInputChannels"]),
    }


class WASAPILoopbackCapture(threading.Thread):
    def __init__(self, device_info, audio_queue, status_callback=None, level_callback=None,
                 silence_pause: float = 0.6):
        super().__init__(daemon=True)
        self.device_info = device_info
        self.audio_queue = audio_queue
        self.status_callback = status_callback
        self.level_callback = level_callback
        self.running = False
        
        # Audio device parameters
        self.dev_index = self.device_info["index"]
        self.native_rate = int(self.device_info["defaultSampleRate"])
        self.channels = int(self.device_info["maxInputChannels"])
        self.chunk_frames = 1024
        
        # Rolling sentence buffer & VAD parameters
        self.sentence_id = 1
        self.silence_threshold = 0.007      # Energy threshold for speech detection
        self.silence_pause = float(silence_pause)  # Silence that finalizes a sentence
        self.max_sentence_duration = 9.5    # Safety cap (9-10s) before forcing sentence commit
        self.min_sentence_duration = 0.4    # Discard clicks/noise shorter than 400ms
        self.draft_interval = 0.85          # Interval (0.8-1.0s) between live in-place drafts
        self.min_draft_duration = 0.6       # Minimum speech accumulated before first draft

    def _push_audio(self, item):
        """
        Pushes audio packet (sentence_id, audio_buffer, is_final) to audio_queue.
        Drops stale non-final drafts if queue is congested, but NEVER drops is_final commits.
        """
        if self.audio_queue.qsize() > 2:
            try:
                temp = []
                while not self.audio_queue.empty():
                    queued = self.audio_queue.get_nowait()
                    if queued is None or (isinstance(queued, tuple) and len(queued) >= 3 and queued[2]):
                        temp.append(queued)
                    else:
                        self.audio_queue.task_done()
                for q_item in temp:
                    self.audio_queue.put_nowait(q_item)
            except Exception:
                pass
        self.audio_queue.put(item)

    def run(self):
        self.running = True
        p = pyaudio.PyAudio()
        stream = None
        
        if self.status_callback:
            self.status_callback(f"Listening: {self.device_info['name']}")

        try:
            # Always open with the device's native sample rate and native channel count
            stream = p.open(
                format=pyaudio.paInt16,
                channels=self.channels,
                rate=self.native_rate,
                input=True,
                input_device_index=self.dev_index,
                frames_per_buffer=self.chunk_frames
            )
            
            sentence_chunks = []
            is_speaking = False
            silence_start = None
            last_draft_time = 0.0
            
            while self.running:
                try:
                    raw_data = stream.read(self.chunk_frames, exception_on_overflow=False)
                except Exception:
                    continue
                    
                if not raw_data:
                    continue
                    
                # 1. Convert int16 bytes to numpy array
                audio_np = np.frombuffer(raw_data, dtype=np.int16)
                
                # Reshape for multi-channel
                if self.channels > 1:
                    audio_np = audio_np.reshape(-1, self.channels)
                    # Downmix to mono float32 in [-1.0, 1.0]
                    mono = np.mean(audio_np, axis=1, dtype=np.float32) / 32768.0
                else:
                    mono = audio_np.astype(np.float32) / 32768.0

                # 2. Resample from native rate to 16,000 Hz for Whisper
                if self.native_rate != TARGET_SAMPLE_RATE:
                    target_length = int(len(mono) * TARGET_SAMPLE_RATE / self.native_rate)
                    chunk_16k = scipy.signal.resample(mono, target_length).astype(np.float32)
                else:
                    chunk_16k = mono

                # 3. Energy-based VAD
                rms = np.sqrt(np.mean(chunk_16k ** 2))
                if self.level_callback:
                    try:
                        self.level_callback(float(rms))
                    except Exception:
                        pass
                now = time.time()
                
                if rms > self.silence_threshold:
                    if not is_speaking:
                        is_speaking = True
                        silence_start = None
                        if not sentence_chunks:
                            last_draft_time = now
                    else:
                        silence_start = None
                        
                    sentence_chunks.append(chunk_16k)
                    current_samples = sum(len(c) for c in sentence_chunks)
                    current_dur = current_samples / TARGET_SAMPLE_RATE
                    
                    # 1. Safety cap: reached 9-10s non-stop monologue
                    if current_dur >= self.max_sentence_duration:
                        audio_buffer = np.concatenate(sentence_chunks)
                        self._push_audio((self.sentence_id, audio_buffer, True))
                        self.sentence_id += 1
                        sentence_chunks = []
                        is_speaking = False
                        silence_start = None
                        last_draft_time = 0.0
                    # 2. Live in-place draft: every 0.8-1.0s, after at least 0.6s audio
                    elif current_dur >= self.min_draft_duration and (now - last_draft_time) >= self.draft_interval:
                        audio_buffer = np.concatenate(sentence_chunks)
                        self._push_audio((self.sentence_id, audio_buffer, False))
                        last_draft_time = now
                else:
                    if is_speaking:
                        sentence_chunks.append(chunk_16k)
                        if silence_start is None:
                            silence_start = now
                        elif now - silence_start >= self.silence_pause:
                            # Natural pause detected (0.75-0.85s): finalize sentence
                            total_samples = sum(len(c) for c in sentence_chunks)
                            total_dur = total_samples / TARGET_SAMPLE_RATE
                            if total_dur >= self.min_sentence_duration:
                                audio_buffer = np.concatenate(sentence_chunks)
                                self._push_audio((self.sentence_id, audio_buffer, True))
                                self.sentence_id += 1
                                
                            is_speaking = False
                            silence_start = None
                            sentence_chunks = []
                            last_draft_time = 0.0

        except Exception as e:
            print(f"[WASAPI] Stream error: {e}")
            if self.status_callback:
                self.status_callback(f"Error: {e}")
        finally:
            self.running = False
            if stream:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception:
                    pass
            p.terminate()
            if self.status_callback:
                self.status_callback("Stopped")

    def stop(self):
        self.running = False
