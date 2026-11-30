"""
app_audio_capture.py - Per-Process Audio Capture for Windows
Uses pycaw to discover audio sessions and proctap.ProcTap (WASAPI process loopback)
to capture specific apps (e.g. Discord, browsers) and mix their streams for VAD & Whisper.
"""

import time
import queue
import threading
import psutil
import numpy as np
import scipy.signal

try:
    import proctap
    if not hasattr(proctap, "ProcTap"):
        proctap.ProcTap = proctap.ProcessAudioCapture
    PROCTAP_AVAILABLE = True
except Exception as e:
    PROCTAP_AVAILABLE = False
    PROCTAP_ERROR = str(e)

from pycaw.pycaw import AudioUtilities

TARGET_SAMPLE_RATE = 16000
PROCTAP_SAMPLE_RATE = 48000

def _visible_window_titles() -> dict:
    """Returns {pid: title} for every visible top-level window that has a title."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    titles = {}
    EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value and pid.value not in titles:
            titles[pid.value] = buf.value
        return True

    try:
        user32.EnumWindows(EnumProc(_cb), 0)
    except Exception as e:
        print(f"[AppAudio] Window enumeration failed: {e}")
    return titles


def get_active_audio_apps():
    """
    Lists apps that can be isolated for translation. Combines:
      * processes that own a Windows audio session (pycaw), flagged 'active' when playing
      * processes with a visible window (so apps that are silent right now still show up)
    Returns a list of dicts sorted with playing apps first:
        {"name", "pids", "active", "has_audio", "title", "exe", "display"}
    """
    import os
    own_pid = os.getpid()
    apps = {}

    def _entry(name):
        return apps.setdefault(name, {
            "name": name, "pids": set(), "active": False,
            "has_audio": False, "title": "", "exe": ""
        })

    try:
        for session in AudioUtilities.GetAllSessions():
            proc = session.Process
            if not proc:
                continue
            try:
                pid = proc.pid
                if pid in (0, 4, own_pid):
                    continue
                name = proc.name()
                entry = _entry(name)
                entry["pids"].add(pid)
                entry["has_audio"] = True
                if session.State == 1:   # 1 = Active (playing right now)
                    entry["active"] = True
            except Exception:
                continue
    except Exception as e:
        print(f"[AppAudio] Error enumerating audio sessions: {e}")

    titles = _visible_window_titles()
    for pid, title in titles.items():
        if pid in (0, 4, own_pid):
            continue
        try:
            proc = psutil.Process(pid)
            name = proc.name()
        except Exception:
            continue
        entry = _entry(name)
        entry["pids"].add(pid)
        if not entry["title"]:
            entry["title"] = title
        if not entry["exe"]:
            try:
                entry["exe"] = proc.exe()
            except Exception:
                pass

    result = []
    for name, data in apps.items():
        pids = sorted(data["pids"])
        if not pids:
            continue
        tag = "Playing" if data["active"] else ("Audio" if data["has_audio"] else "Window")
        result.append({
            "name": name,
            "pids": pids,
            "active": data["active"],
            "has_audio": data["has_audio"],
            "title": data["title"],
            "exe": data["exe"],
            "display": f"{name} ({tag})",
        })

    # Playing first, then apps with audio sessions, then window-only apps; alphabetical inside
    rank = lambda x: (0 if x["active"] else 1 if x["has_audio"] else 2, x["name"].lower())
    result.sort(key=rank)
    return result


class ProcessLoopbackCapture(threading.Thread):
    """
    Captures audio from one or multiple specific application PIDs using proctap.ProcTap.
    Converts and resamples to 16kHz mono float32, mixes streams if multi-app,
    and runs VAD segmentation to feed speech into audio_queue for Whisper.
    """
    def __init__(self, selected_pids: list[int], audio_queue: queue.Queue, status_callback=None, level_callback=None,
                 silence_pause: float = 0.6):
        super().__init__(daemon=True)
        self.selected_pids = list(selected_pids)
        self.audio_queue = audio_queue
        self.status_callback = status_callback
        self.level_callback = level_callback
        self.running = False
        
        # Audio chunks per PID and active ProcTap instances
        self.pid_queues = {}
        self.taps = {}
        self.lock = threading.Lock()
        
        # Rolling sentence buffer & VAD parameters (matching desktop loopback)
        self.sentence_id = 1
        self.silence_threshold = 0.007      # Energy threshold for speech detection
        self.silence_pause = float(silence_pause)  # Silence that finalizes a sentence
        self.max_sentence_duration = 9.5    # Safety cap before forcing sentence commit
        self.min_sentence_duration = 0.4    # Discard clicks/noise shorter than 400ms
        self.draft_interval = 0.85          # Interval between live in-place drafts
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

    def _make_callback(self, pid: int):
        def on_data(data, *args):
            if not self.running:
                return
            if data is None or len(data) == 0:
                return
            try:
                # proctap returns float32 stereo at 48000 Hz (as ndarray or bytes)
                if isinstance(data, np.ndarray):
                    if data.size % 2 != 0:
                        data = data[:data.size - (data.size % 2)]
                    audio_np = data.reshape(-1, 2).astype(np.float32)
                elif isinstance(data, (bytes, bytearray, memoryview)):
                    n_bytes = len(data) - (len(data) % 8)
                    if n_bytes == 0:
                        return
                    audio_np = np.frombuffer(data[:n_bytes], dtype=np.float32).reshape(-1, 2)
                else:
                    return

                # Downmix to mono float32
                mono = np.mean(audio_np, axis=1, dtype=np.float32)
                # Resample 48000 Hz -> 16000 Hz
                target_len = int(len(mono) * TARGET_SAMPLE_RATE / PROCTAP_SAMPLE_RATE)
                if target_len <= 0:
                    return
                chunk_16k = scipy.signal.resample(mono, target_len).astype(np.float32)
                
                with self.lock:
                    q = self.pid_queues.get(pid)
                if q:
                    try:
                        q.put_nowait(chunk_16k)
                    except queue.Full:
                        pass
            except Exception:
                pass
        return on_data

    def attach_pid(self, pid: int) -> bool:
        """
        Attaches a ProcTap capture stream to a specific process PID.
        Initializes the queue and starts background capturing.
        """
        if not psutil.pid_exists(pid):
            print(f"[AppAudio] Warning: PID {pid} does not exist, skipping")
            return False

        proc_name = "Unknown"
        try:
            proc_name = psutil.Process(pid).name()
        except Exception:
            pass

        try:
            with self.lock:
                if pid in self.pid_queues:
                    return True
                self.pid_queues[pid] = queue.Queue(maxsize=40)

            cb = self._make_callback(pid)
            tap = proctap.ProcTap(pid=pid, on_data=cb)
            tap.start()
            with self.lock:
                if isinstance(self.taps, dict):
                    self.taps[pid] = tap
                else:
                    self.taps.append(tap)
            print(f"[AppAudio] Attached ProcTap to PID {pid} ({proc_name})")
            return True
        except Exception as e:
            print(f"[AppAudio] Error attaching ProcTap to PID {pid} ({proc_name}): {e}")
            with self.lock:
                self.pid_queues.pop(pid, None)
            return False

    def detach_pid(self, pid: int) -> None:
        """Detaches and cleans up the ProcTap stream for the specified PID."""
        tap = None
        with self.lock:
            self.pid_queues.pop(pid, None)
            if isinstance(self.taps, dict):
                tap = self.taps.pop(pid, None)
        if tap:
            try:
                tap.stop()
                tap.close()
            except Exception:
                pass
            print(f"[AppAudio] Detached ProcTap from PID {pid}")

    attach = attach_pid
    detach = detach_pid

    def run(self):
        if not PROCTAP_AVAILABLE:
            msg = f"proc-tap not available: {PROCTAP_ERROR}"
            print(f"[AppAudio] {msg}")
            if self.status_callback:
                self.status_callback(msg)
            return

        if not self.selected_pids:
            if self.status_callback:
                self.status_callback("No apps selected")
            return

        self.running = True

        # Initialize ProcTap for each selected PID
        for pid in self.selected_pids:
            self.attach_pid(pid)

        if not self.taps:
            if self.status_callback:
                self.status_callback("Failed to attach to selected app(s)")
            self.running = False
            return

        if self.status_callback:
            self.status_callback(f"Listening to {len(self.taps)} app session(s)")

        # Rolling sentence buffer & speech accumulation state
        sentence_chunks = []
        is_speaking = False
        silence_start = None
        last_draft_time = 0.0

        try:
            while self.running:
                # Collect chunks from active PID queues
                available_chunks = []
                with self.lock:
                    queue_items = list(self.pid_queues.items())

                for pid, q in queue_items:
                    try:
                        chunk = q.get_nowait()
                        available_chunks.append(chunk)
                    except queue.Empty:
                        pass

                if not available_chunks:
                    time.sleep(0.005)
                    continue

                # Mix chunks (sum & clamp to [-1.0, 1.0])
                if len(available_chunks) == 1:
                    mixed_chunk = available_chunks[0]
                else:
                    # Match lengths if slight discrepancy
                    min_len = min(len(c) for c in available_chunks)
                    aligned = [c[:min_len] for c in available_chunks]
                    mixed_chunk = np.clip(np.sum(aligned, axis=0), -1.0, 1.0).astype(np.float32)

                # Energy-based VAD
                rms = np.sqrt(np.mean(mixed_chunk ** 2))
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

                    sentence_chunks.append(mixed_chunk)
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
                        sentence_chunks.append(mixed_chunk)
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
            print(f"[AppAudio] Capture loop error: {e}")
        finally:
            self.running = False
            self._cleanup_taps()
            if self.status_callback:
                self.status_callback("Stopped")

    def _cleanup_taps(self):
        with self.lock:
            if isinstance(self.taps, dict):
                taps_to_clean = list(self.taps.values())
            else:
                taps_to_clean = list(self.taps)
            self.taps.clear()
            self.pid_queues.clear()

        for tap in taps_to_clean:
            try:
                tap.stop()
                tap.close()
            except Exception:
                pass

    def stop(self):
        self.running = False
