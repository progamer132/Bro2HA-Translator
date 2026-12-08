"""
mac_audio.py - macOS audio capture.

Computer sound and single-app sound come from ScreenCaptureKit (macOS 13+, needs the
"Screen & System Audio Recording" permission). The microphone comes from PortAudio.
Exposes the same names as loopback_capture.py and app_audio_capture.py.
"""

import os
import queue
import threading
import time

import numpy as np
import objc
import scipy.signal
import sounddevice as sd
import ScreenCaptureKit as SCK
from AppKit import NSWorkspace, NSApplicationActivationPolicyRegular
from CoreMedia import (CMSampleBufferGetDataBuffer, CMBlockBufferGetDataLength,
                       CMBlockBufferCopyDataBytes, CMTimeMake)
from Foundation import NSObject
from libdispatch import dispatch_queue_create

TARGET_SAMPLE_RATE = 16000
PERMISSION_HINT = ("Error: allow Terminal in System Settings > Privacy & Security > "
                   "Screen & System Audio Recording, then restart the app")


# ---------------------------------------------------------------- sources

def get_wasapi_loopback_devices():
    """macOS has no loopback devices: ScreenCaptureKit captures the whole system."""
    dev = {"kind": "system", "name": "Computer sound"}
    return [dev], dev


def get_default_input_device():
    info = sd.query_devices(kind="input")
    return {"kind": "mic", "index": info["index"], "name": info["name"],
            "defaultSampleRate": int(info["default_samplerate"])}


def get_active_audio_apps():
    """Regular (Dock) applications. macOS does not report which of them is playing."""
    result = []
    for app in NSWorkspace.sharedWorkspace().runningApplications():
        pid = int(app.processIdentifier())
        if pid == os.getpid() or app.activationPolicy() != NSApplicationActivationPolicyRegular:
            continue
        name = str(app.localizedName() or app.bundleIdentifier() or pid)
        url = app.bundleURL()
        result.append({"name": name, "pids": [pid], "active": False, "has_audio": False,
                       "title": "", "exe": str(url.path()) if url else "", "display": name})
    result.sort(key=lambda a: a["name"].lower())
    return result


# ---------------------------------------------------------------- segmentation

class _SegmentingCapture(threading.Thread):
    """
    Cuts a 16 kHz mono stream into sentences and puts (sentence_id, audio, is_final)
    into audio_queue. Same thresholds as the Windows capture threads.
    """
    _next_sentence_id = 1  # shared, so ids keep growing when the source is switched

    def __init__(self, audio_queue, status_callback=None, level_callback=None, silence_pause=0.6):
        super().__init__(daemon=True)
        self.audio_queue = audio_queue
        self.status_callback = status_callback
        self.level_callback = level_callback
        self.silence_pause = float(silence_pause)
        self.running = False
        self._stop_requested = threading.Event()
        self._chunks = queue.Queue(maxsize=400)

    def stop(self):
        self._stop_requested.set()
        self.running = False

    def _status(self, msg):
        if self.status_callback:
            self.status_callback(msg)

    def _feed(self, chunk):
        try:
            self._chunks.put_nowait(chunk)
        except queue.Full:
            pass

    def _push(self, audio, is_final):
        # Drop stale drafts when recognition lags behind, never final sentences
        if self.audio_queue.qsize() > 2:
            kept = []
            while not self.audio_queue.empty():
                item = self.audio_queue.get_nowait()
                if item is None or item[2]:
                    kept.append(item)
                else:
                    self.audio_queue.task_done()
            for item in kept:
                self.audio_queue.put_nowait(item)
        self.audio_queue.put((_SegmentingCapture._next_sentence_id, audio, is_final))
        if is_final:
            _SegmentingCapture._next_sentence_id += 1

    def _segment(self):
        chunks, samples, silence_start, last_draft = [], 0, None, 0.0
        while not self._stop_requested.is_set():
            try:
                chunk = self._chunks.get(timeout=0.05)
            except queue.Empty:
                chunk = None
            now = time.time()
            speech = False
            if chunk is not None:
                rms = float(np.sqrt(np.mean(chunk ** 2)))
                if self.level_callback:
                    self.level_callback(rms)
                speech = rms > 0.007
                if speech or chunks:
                    if not chunks:
                        last_draft = now
                    chunks.append(chunk)
                    samples += len(chunk)
            if not chunks:
                continue
            if speech:
                silence_start = None
            elif silence_start is None:
                silence_start = now

            duration = samples / TARGET_SAMPLE_RATE
            paused = silence_start is not None and now - silence_start >= self.silence_pause
            if paused or duration >= 9.5:
                if duration >= 0.4:
                    self._push(np.concatenate(chunks), True)
                chunks, samples, silence_start = [], 0, None
            elif speech and duration >= 0.6 and now - last_draft >= 0.85:
                self._push(np.concatenate(chunks), False)
                last_draft = now


# ---------------------------------------------------------------- ScreenCaptureKit

class _StreamOutput(NSObject, protocols=[objc.protocolNamed("SCStreamOutput"),
                                         objc.protocolNamed("SCStreamDelegate")]):
    def stream_didOutputSampleBuffer_ofType_(self, stream, sample_buffer, kind):
        if kind != SCK.SCStreamOutputTypeAudio:
            return
        block = CMSampleBufferGetDataBuffer(sample_buffer)
        if block is None:
            return
        length = CMBlockBufferGetDataLength(block)
        err, data = CMBlockBufferCopyDataBytes(block, 0, length, None)
        if err == 0 and length:
            self.owner._feed(np.frombuffer(bytes(data), dtype=np.float32).copy())

    def stream_didStopWithError_(self, stream, error):
        self.owner._status(f"Error: capture stopped: {error.localizedDescription()}")
        self.owner.stop()


def _wait(start, timeout=15.0):
    """Runs an Objective-C call that reports through a completion handler."""
    done, box = threading.Event(), []

    def handler(*args):
        box.extend(args)
        done.set()

    start(handler)
    if not done.wait(timeout):
        raise TimeoutError("macOS did not answer")
    return box


class _ScreenAudioCapture(_SegmentingCapture):
    pids = None  # None = whole system

    def _start_stream(self):
        content, error = _wait(SCK.SCShareableContent.getShareableContentWithCompletionHandler_)
        if error is not None or not content.displays():
            raise PermissionError(str(error))
        display = content.displays()[0]
        if self.pids is None:
            content_filter = SCK.SCContentFilter.alloc().initWithDisplay_excludingWindows_(display, [])
        else:
            apps = [a for a in content.applications() if a.processID() in self.pids]
            if not apps:
                raise LookupError("the app is not available for capture, open one of its windows")
            content_filter = SCK.SCContentFilter.alloc() \
                .initWithDisplay_includingApplications_exceptingWindows_(display, apps, [])

        config = SCK.SCStreamConfiguration.alloc().init()
        config.setCapturesAudio_(True)
        config.setExcludesCurrentProcessAudio_(True)
        config.setSampleRate_(TARGET_SAMPLE_RATE)
        config.setChannelCount_(1)
        # Video cannot be turned off, so make it as cheap as possible
        config.setWidth_(2)
        config.setHeight_(2)
        config.setMinimumFrameInterval_(CMTimeMake(1, 1))

        self._output = _StreamOutput.alloc().init()
        self._output.owner = self
        stream = SCK.SCStream.alloc().initWithFilter_configuration_delegate_(content_filter, config, self._output)
        self._queue = dispatch_queue_create(b"bro2ha.audio", None)
        for kind in (SCK.SCStreamOutputTypeScreen, SCK.SCStreamOutputTypeAudio):
            ok, error = stream.addStreamOutput_type_sampleHandlerQueue_error_(self._output, kind, self._queue, None)
            if not ok:
                raise RuntimeError(str(error))
        error = _wait(stream.startCaptureWithCompletionHandler_)[0]
        if error is not None:
            raise PermissionError(str(error))
        return stream

    def run(self):
        self.running = True
        stream = None
        try:
            stream = self._start_stream()
            self._status("Listening")
            self._segment()
        except PermissionError as e:
            print(f"[MacAudio] {e}")
            self._status(PERMISSION_HINT)
        except Exception as e:
            print(f"[MacAudio] {e}")
            self._status(f"Error: {e}")
        finally:
            self.running = False
            if stream is not None:
                try:
                    _wait(stream.stopCaptureWithCompletionHandler_, 3.0)
                except Exception:
                    pass


class ProcessLoopbackCapture(_ScreenAudioCapture):
    def __init__(self, selected_pids, audio_queue, status_callback=None, level_callback=None,
                 silence_pause=0.6):
        super().__init__(audio_queue, status_callback, level_callback, silence_pause)
        self.pids = set(selected_pids)


# ---------------------------------------------------------------- microphone / system entry point

class _MicCapture(_SegmentingCapture):
    def __init__(self, device_info, *args):
        super().__init__(*args)
        self.device_info = device_info

    def run(self):
        self.running = True
        rate = self.device_info["defaultSampleRate"]

        def on_audio(data, frames, _time, _status):
            mono = data[:, 0].copy()
            if rate != TARGET_SAMPLE_RATE:
                mono = scipy.signal.resample(mono, int(len(mono) * TARGET_SAMPLE_RATE / rate)).astype(np.float32)
            self._feed(mono)

        try:
            with sd.InputStream(device=self.device_info["index"], samplerate=rate, channels=1,
                                dtype="float32", blocksize=rate // 20, callback=on_audio):
                self._status(f"Listening: {self.device_info['name']}")
                self._segment()
        except Exception as e:
            print(f"[MacAudio] Microphone error: {e}")
            self._status(f"Error: {e}")
        finally:
            self.running = False


def WASAPILoopbackCapture(device_info, audio_queue, status_callback=None, level_callback=None,
                          silence_pause=0.6):
    args = (audio_queue, status_callback, level_callback, silence_pause)
    if device_info["kind"] == "mic":
        return _MicCapture(device_info, *args)
    return _ScreenAudioCapture(*args)
