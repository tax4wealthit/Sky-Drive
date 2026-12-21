"""Background speech-to-text that feeds parsed commands to the simulation loop.

Three backends are available:

``vosk`` (default, offline)
    Runs fully on the local machine with a small Vosk model, so it works in a
    lab without internet and adds no network latency. The recognizer is
    restricted to the command vocabulary, which makes it robust to noise.
    Needs ``pip install vosk sounddevice`` and a model from
    https://alphacephei.com/vosk/models (e.g. ``vosk-model-small-en-us-0.15``).

``google`` (online)
    Uses the ``SpeechRecognition`` package with Google's free web recognizer.
    Needs ``pip install SpeechRecognition pyaudio`` and an internet connection.

``text``
    Reads typed commands from the terminal. Useful for testing the command
    handling without a microphone.

The listener never touches CARLA. It only puts :class:`VoiceCommand` objects
on a thread-safe queue; the game loop drains it with :meth:`get_commands` on
the main thread, where CARLA calls are safe.
"""

import csv
import importlib.util
import json
import logging
import os
import queue
import sys
import threading
import time
from typing import Callable, Dict, List, Optional

from .commands import VoiceCommand, VoiceCommandParser, vocabulary

LOG = logging.getLogger(__name__)

BACKENDS = ("vosk", "google", "text")


def available_backends() -> Dict[str, bool]:
    """Which backends have their Python packages installed."""
    def has(*modules):
        return all(importlib.util.find_spec(m) is not None for m in modules)
    return {
        "vosk": has("vosk", "sounddevice"),
        "google": has("speech_recognition"),
        "text": True,
    }


class VoiceListener:
    """Listen for voice commands on a background thread.

    Args:
        backend: One of ``"vosk"``, ``"google"`` or ``"text"``.
        parser: Parser used to turn transcripts into commands.
        model_path: Path to a Vosk model folder (``vosk`` backend). If omitted,
            Vosk downloads its default small English model on first use.
        device: Microphone index or name passed to the audio library.
            ``None`` uses the system default.
        sample_rate: Audio sample rate for the ``vosk`` backend.
        log_path: Optional CSV file. Every transcript is appended with its
            timestamp and parsed intent, which gives researchers a record of
            what participants said and when.
        on_transcript: Optional callback ``f(text, command_or_None)`` called on
            the listener thread for every transcript.
    """

    def __init__(self, backend: str = "vosk", parser: Optional[VoiceCommandParser] = None,
                 model_path: Optional[str] = None, device=None, sample_rate: int = 16000,
                 log_path: Optional[str] = None,
                 on_transcript: Optional[Callable[[str, Optional[VoiceCommand]], None]] = None):
        if backend not in BACKENDS:
            raise ValueError("Unknown voice backend %r, choose from %s" % (backend, ", ".join(BACKENDS)))
        self.backend = backend
        self.parser = parser or VoiceCommandParser()
        self.model_path = model_path
        self.device = device
        self.sample_rate = sample_rate
        self.log_path = log_path
        self.on_transcript = on_transcript

        self.last_transcript = ""
        self._commands: "queue.Queue[VoiceCommand]" = queue.Queue()
        self._paused = threading.Event()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._log_lock = threading.Lock()
        self._stop_background = None  # used by the google backend

    # -- public API ---------------------------------------------------------

    def start(self) -> "VoiceListener":
        """Start listening. Raises ``RuntimeError`` if the backend can't start."""
        if self._thread is not None:
            return self
        if not available_backends()[self.backend]:
            raise RuntimeError(_install_hint(self.backend))
        target = {"vosk": self._run_vosk, "google": self._run_google, "text": self._run_text}[self.backend]
        # Fail fast on setup errors (missing model, no microphone) instead of
        # dying silently on the background thread.
        ready, errors = threading.Event(), []
        self._thread = threading.Thread(target=self._guard, args=(target, ready, errors),
                                        name="voice-listener", daemon=True)
        self._thread.start()
        ready.wait(timeout=60)
        if errors:
            self._thread = None
            raise RuntimeError("Voice listener failed to start: %s" % errors[0])
        LOG.info("Voice listener started (backend=%s)", self.backend)
        return self

    def stop(self) -> None:
        """Stop listening and release the microphone."""
        self._stop.set()
        if self._stop_background is not None:
            self._stop_background(wait_for_stop=False)
        if self._thread is not None and self.backend != "text":
            self._thread.join(timeout=2)
        self._thread = None

    @property
    def paused(self) -> bool:
        return self._paused.is_set()

    def toggle_pause(self) -> bool:
        """Mute or unmute. Returns ``True`` if now paused."""
        if self._paused.is_set():
            self._paused.clear()
        else:
            self._paused.set()
        return self._paused.is_set()

    def get_commands(self) -> List[VoiceCommand]:
        """Return and remove every command recognized since the last call."""
        commands = []
        while True:
            try:
                commands.append(self._commands.get_nowait())
            except queue.Empty:
                return commands

    def handle_transcript(self, text: str) -> Optional[VoiceCommand]:
        """Parse one transcript, log it and queue the command, if any.

        Backends call this; tests and other input sources can call it too.
        """
        text = (text or "").strip()
        if not text or self.paused:
            return None
        self.last_transcript = text
        command = self.parser.parse(text)
        if command is not None:
            self._commands.put(command)
        self._log(text, command)
        if self.on_transcript is not None:
            try:
                self.on_transcript(text, command)
            except Exception:  # never let a callback kill the listener
                LOG.exception("on_transcript callback failed")
        return command

    # -- internals ----------------------------------------------------------

    def _guard(self, target, ready, errors):
        try:
            target(ready)
        except Exception as exc:  # report setup errors to start()
            errors.append(exc)
            LOG.exception("Voice listener stopped")
        finally:
            ready.set()

    def _log(self, text: str, command: Optional[VoiceCommand]) -> None:
        if not self.log_path:
            return
        with self._log_lock:
            new_file = not os.path.exists(self.log_path)
            with open(self.log_path, "a", newline="") as handle:
                writer = csv.writer(handle)
                if new_file:
                    writer.writerow(["timestamp", "backend", "transcript", "intent", "value"])
                writer.writerow([
                    "%.3f" % time.time(), self.backend, text,
                    command.intent.value if command else "",
                    "" if command is None or command.value is None else command.value,
                ])

    def _run_vosk(self, ready):
        import sounddevice as sd
        import vosk

        vosk.SetLogLevel(-1)
        model = vosk.Model(self.model_path) if self.model_path else vosk.Model(lang="en-us")
        grammar = json.dumps(vocabulary(self.parser.wake_word) + ["[unk]"])
        recognizer = vosk.KaldiRecognizer(model, self.sample_rate, grammar)

        audio: "queue.Queue[bytes]" = queue.Queue()

        def on_audio(data, _frames, _time, status):
            if status:
                LOG.debug("audio status: %s", status)
            audio.put(bytes(data))

        with sd.RawInputStream(samplerate=self.sample_rate, blocksize=4000, device=self.device,
                               dtype="int16", channels=1, callback=on_audio):
            ready.set()
            while not self._stop.is_set():
                try:
                    data = audio.get(timeout=0.5)
                except queue.Empty:
                    continue
                if recognizer.AcceptWaveform(data):
                    text = json.loads(recognizer.Result()).get("text", "")
                    text = text.replace("[unk]", " ").strip()
                    if text and not self.paused:
                        self.handle_transcript(text)
                elif self.paused:
                    recognizer.Reset()

    def _run_google(self, ready):
        import speech_recognition as sr

        recognizer = sr.Recognizer()
        recognizer.pause_threshold = 0.5
        microphone = sr.Microphone(device_index=self.device if isinstance(self.device, int) else None)
        with microphone as source:
            recognizer.adjust_for_ambient_noise(source, duration=1.0)

        def on_audio(rec, audio):
            if self.paused or self._stop.is_set():
                return
            try:
                self.handle_transcript(rec.recognize_google(audio))
            except sr.UnknownValueError:
                pass
            except sr.RequestError as exc:
                LOG.warning("Google speech recognition unavailable: %s", exc)

        self._stop_background = recognizer.listen_in_background(microphone, on_audio, phrase_time_limit=4)
        ready.set()
        self._stop.wait()

    def _run_text(self, ready):
        print("[voice] Type a command and press Enter (e.g. 'autopilot on').")
        ready.set()
        while not self._stop.is_set():
            line = sys.stdin.readline()
            if not line:  # EOF
                return
            command = self.handle_transcript(line)
            if line.strip() and command is None and not self.paused:
                print("[voice] Not understood: %r" % line.strip())


def _install_hint(backend: str) -> str:
    return {
        "vosk": "The 'vosk' voice backend needs: pip install vosk sounddevice "
                "(and a model from https://alphacephei.com/vosk/models)",
        "google": "The 'google' voice backend needs: pip install SpeechRecognition pyaudio",
    }.get(backend, "Voice backend %r is not available" % backend)
