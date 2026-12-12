# core/speech.py
import asyncio
import itertools
import queue
from collections import deque
from faster_whisper import WhisperModel
import sounddevice as sd
import numpy as np
import os
import queue
import re
import tempfile
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import os
os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
os.environ.setdefault("AV_LOG_LEVEL", "quiet")

import edge_tts
from PyQt6.QtCore import QObject, QUrl, pyqtSignal
from PyQt6.QtMultimedia import QMediaPlayer, QAudioOutput


# My VOICE ==============================================================================================

MODEL_SIZE = "small.en" # Options: "tiny.en", "base.en", "small.en"
SAMPLE_RATE = 16000     # Whisper expects 16kHz
BLOCK_DURATION = 4.5
model = WhisperModel(MODEL_SIZE,
    device="cpu",
    compute_type="int8",
    cpu_threads=4,
    num_workers=1,
    )

audio_queue = queue.Queue()

def audio_callback(indata, frames, time_info, status):
    """Callback function invoked by sounddevice for every audio block."""
    if status:
        print(status, flush=True)
    audio_queue.put(indata.copy())

def stream_transcripts():
    RMS_THRESHOLD = 0.015       # Raise if background noise triggers recording; lower if quiet speech misses
    SILENCE_DURATION = 1.2      # Seconds of silence after speech before transcribing (handles "uhhh" / stutters)
    MIN_SPEECH_DURATION = 0.4   # Ignore brief coughs/clicks shorter than 0.4s
    MAX_SPEECH_DURATION = 15.0  # Safety cap so a stuck mic doesn't buffer forever
    PRE_ROLL_DURATION = 0.3     # Keep 0.3s before speech starts so the first word isn't clipped
    
    with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, callback=audio_callback, dtype="float32"):
        pre_roll = deque()
        pre_roll_samples = 0 
        max_pre_roll = int(SAMPLE_RATE * PRE_ROLL_DURATION)

        recording = []
        recorded_samples = 0
        silent_samples = 0
        is_speaking = False

        silence_limit = int(SAMPLE_RATE * SILENCE_DURATION)
        min_speech_limit = int(SAMPLE_RATE * MIN_SPEECH_DURATION)
        max_speech_limit = int(SAMPLE_RATE * MAX_SPEECH_DURATION)
        
        while True:
            chunk = audio_queue.get()
            chunk_flat = chunk.flatten()
            rms = float(np.sqrt(np.mean(np.square(chunk_flat))))

            if not is_speaking:
                pre_roll.append(chunk_flat)
                pre_roll_samples += len(chunk_flat)

                while pre_roll_samples > max_pre_roll and pre_roll:
                    removed = pre_roll.popleft()
                    pre_roll_samples -= len(removed)

                if rms >= RMS_THRESHOLD:
                    is_speaking = True
                    recording = list(pre_roll)
                    recorded_samples = pre_roll_samples
                    silent_samples = 0
                    pre_roll.clear()
                    pre_roll_samples = 0

            else:
                recording.append(chunk_flat)
                recorded_samples += len(chunk_flat)
                if rms < RMS_THRESHOLD:
                    silent_samples += len(chunk_flat)
                else:
                    silent_samples = 0

                if silent_samples >= silence_limit or recorded_samples >= max_speech_limit:
                    audio_data = np.concatenate(recording)
                    recording = []
                    is_speaking = False
                    silent_samples = 0

                    if recorded_samples < min_speech_limit:
                        recorded_samples = 0
                        continue
                    recorded_samples = 0

                    active = np.flatnonzero(np.abs(audio_data) > RMS_THRESHOLD)
                    if active.size == 0:
                        continue
                    trimmed_audio = audio_data[: active[-1] + 1]
                    segments, _ = model.transcribe(
                        trimmed_audio,
                        beam_size=1,
                        vad_filter=True,
                        condition_on_previous_text=False,
                    )
                    text = " ".join([segment.text for segment in segments]).strip()
                    if text:
                        yield text

#AVA'S VOICE ===========================================================================================
VOICE = "en-US-AvaMultilingualNeural"
FIRST_CHUNK_MIN = 40  
LATER_CHUNK_MIN = 150
        
def _chunks(text):
    """Splits text into clips: a short first one, then longer ones."""
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]
    chunks, current, minimum = [], "", FIRST_CHUNK_MIN
    for s in sentences:
        current = f"{current} {s}".strip()
        if len(current) >= minimum:
            chunks.append(current)
            current, minimum = "", LATER_CHUNK_MIN
    if current:
        if chunks and len(current) < 25:        # don't leave a trailing clip
            chunks[-1] += " " + current
        else:
            chunks.append(current)
    return chunks


def _synth(text, path):
    asyncio.run(edge_tts.Communicate(text, VOICE).save(path))


class Speaker(QObject):
    """Speaks text in chunks. Create it ONCE, after QGuiApplication exists."""

    _file_ready = pyqtSignal(str)       # worker thread -> main thread: a clip is ready to play
    textReady = pyqtSignal(str)         # fires when the audio for a reply starts (or if speech fails)
    levelChanged = pyqtSignal(float)    # emits 0.0-1.0 audio level while playing, 0 when stopped

    @property
    def generation(self):
        return self._generation

    def __init__(self):
        super().__init__()
        self._dir = tempfile.mkdtemp(prefix="ava_tts_")
        self._pool = ThreadPoolExecutor(max_workers=3)  
        self._order_q = queue.Queue() 
        self._counter = itertools.count(1)
        self._generation = 0  
        self._show = {}
        self._playlist = deque()
        self._busy = False
        self._current = None

        self._player = QMediaPlayer()
        self._audio = QAudioOutput()
        self._player.setAudioOutput(self._audio)
        self._player.mediaStatusChanged.connect(self._on_status)
        self._file_ready.connect(self._enqueue)

        self._level_timer = None
        self._level_phase = 0.0

        threading.Thread(target=self._feeder, daemon=True).start()

    # ---------- public ----------
    def speak(self, text, show_text=None, generation=None):
        """Queue text to be spoken. If `generation` is given and out of date, the reply belongs
        to a turn that was already interrupted, so it's ignored."""
        if generation is not None and generation != self._generation:
            return
        gen = self._generation
        chunks = _chunks(text)
        if not chunks:
            if show_text:
                self.textReady.emit(show_text)
            return
        for i, chunk in enumerate(chunks):
            path = os.path.join(self._dir, f"speech_{next(self._counter)}.mp3")
            if i == 0 and show_text:
                self._show[path] = show_text
            self._order_q.put((gen, self._pool.submit(_synth, chunk, path), path))

    def stop(self, flush_text=True):
        """Cut off speech and clear everything queued. Call from the UI thread.
        flush_text=False cuts the old reply's text instead of showing it, interrupting it."""
        self._generation += 1
        while True:
            try:
                _, fut, _ = self._order_q.get_nowait()
            except queue.Empty:
                break
            fut.cancel()
        if flush_text:
            for text in list(self._show.values()):
                self.textReady.emit(text)
        self._show.clear()
        self._player.stop()
        self._player.setSource(QUrl()) # let the file be deleted
        for path in [self._current, *self._playlist]:
            if path:
                try:
                    os.remove(path)
                except OSError:
                    pass
        self._playlist.clear()
        self._current = None
        self._busy = False
        self._stop_level_timer()
        self.levelChanged.emit(0.0)

    # ---------- worker thread: waits for chunks in speaking order ----------
    def _feeder(self):
        while True:
            gen, fut, path = self._order_q.get()
            if fut.cancelled():
                continue
            try:
                fut.result(timeout=20)
            except Exception as e:
                print("[TTS] failed:", e)
                text = self._show.pop(path, None)   # speech failed: show the text anyway
                if text:
                    self.textReady.emit(text)
                continue
            if gen == self._generation:
                self._file_ready.emit(path)
            else:
                try:
                    os.remove(path)
                except OSError:
                    pass

    # ---------- main thread: playback ----------
    def _enqueue(self, path):
        self._playlist.append(path)
        if not self._busy:
            self._play_next()

    def _play_next(self):
        if not self._playlist:
            self._busy = False
            self._stop_level_timer()
            self.levelChanged.emit(0.0)
            return
        self._busy = True
        self._current = self._playlist.popleft()
        text = self._show.pop(self._current, None)
        self._player.setSource(QUrl.fromLocalFile(self._current))
        self._player.play()
        if text:
            self.textReady.emit(text)               # the text appears as the voice begins
        self._start_level_timer()

    def _on_status(self, status):
        finished = (QMediaPlayer.MediaStatus.EndOfMedia, QMediaPlayer.MediaStatus.InvalidMedia)
        if status in finished:
            done, self._current = self._current, None
            self._player.setSource(QUrl())          # release the file
            if done:
                try:
                    os.remove(done)                 # delete the mp3 once it's played
                except OSError:
                    pass
            self._play_next()

    def _start_level_timer(self):
        if self._level_timer is not None:
            return
        self._level_phase = 0.0
        self._level_timer = self.startTimer(50)  # 20Hz updates

    def _stop_level_timer(self):
        if self._level_timer is not None:
            self.killTimer(self._level_timer)
            self._level_timer = None

    def timerEvent(self, event):
        if event.timerId() == self._level_timer:
            # Simulate varying audio level (0.3 to 1.0) for visualizer effect
            import math
            self._level_phase += 0.3
            level = 0.3 + 0.7 * (0.5 + 0.5 * math.sin(self._level_phase))
            self.levelChanged.emit(level)
        else:
            super().timerEvent(event)