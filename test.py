import asyncio
import itertools
import queue
from faster_whisper import WhisperModel
import sys
import time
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

import edge_tts
from PyQt6.QtCore import QObject, QUrl, pyqtSignal
from PyQt6.QtMultimedia import QMediaPlayer, QAudioOutput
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

def run_live_transcription():
    with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, callback=audio_callback, dtype="float32"):
        buffer = []
        samples_per_block = int(SAMPLE_RATE * BLOCK_DURATION)

        while True:
            chunk = audio_queue.get()
            buffer.append(chunk)

            total_samples = sum(len(b) for b in buffer)
            if total_samples >= samples_per_block:
                audio_data = np.concatenate(buffer, axis=0).flatten()
                buffer = []

                rms = float(np.sqrt(np.mean(np.square(audio_data))))
                if rms < 0.01:  # Tune this based on earphone mic level
                    continue

                active = np.flatnonzero(np.abs(audio_data) > 0.015)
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
                    print(f"> {text}")

if __name__ == "__main__":
    try:
        print("Running")
        run_live_transcription()
    except KeyboardInterrupt:
        print("\nStopped listening.")