"""Freefall in Drive on Windows, by voice or by typing.

Hold F9 anywhere, say what you want, let go: the words are transcribed on this
computer and freefall-windows does it with the real mouse and keyboard.

    python clients\\windows\\talk.py           hold F9 and speak
    python clients\\windows\\talk.py --type    type each request instead

It starts the brain once, in the background, and stops it on exit. Each
request is one run of freefall-windows, which asks who may receive your screen
the first time. Esc twice stops a request; Ctrl+C here ends Freefall.

Drive is allowed once, on the first start. After that Freefall asks only before
a risky step (send, delete, pay, a password). By voice it asks out loud: hold
F9 and say yes or no, or use the window it shows. Only words said while F9 is
held count, so a video or another person cannot say yes for you.

Say or type "change AI" at any time to choose another AI, on this PC or in the cloud.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import ctypes
import os
import queue
import re
import json
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from ctypes import wintypes
from pathlib import Path

RATE = 16_000
MAX_TALK_S = 60
MIN_TALK_S = 0.3
VK_F9 = 0x78
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
HERE = Path(__file__).resolve().parent
ALLOWED = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Freefall" / "drive-allowed"
CHOSEN = ALLOWED.with_name("model.txt")  # written by choose-model.ps1
OLLAMA = "http://127.0.0.1:11434"

# The window of clients/windows/src/win/confirm.rs.
DIALOG_TITLE = "Freefall asks before it does this"
IDOK, IDCANCEL = 1, 2
WM_GETTEXT, WM_COMMAND = 0x000D, 0x0111

# A yes is one of these and nothing else; any of NO in an answer is a no.
YES = {
    "yes", "yeah", "yep", "yes please", "yes do it", "yes go ahead", "yes you can", "do it", "go ahead",
    "ok", "okay", "sure", "yes sure", "yes okay", "yes yes",
}  # fmt: skip
NO = {"no", "nope", "not", "dont", "cancel", "stop", "never", "wait"}


CHANGE_AI = re.compile(r"(please )?(change|choose|switch|pick)( the| my)? (a ?i|(a ?i )?model)( model)?( please)?")


def wants_other_ai(words: str) -> bool:
    """The whole request is "change AI", in the ways people say it."""
    said = " ".join(re.sub(r"[^a-z]+", " ", words.lower()).split())
    return CHANGE_AI.fullmatch(said) is not None


# "Freefall", as speech recognition writes it.
NAME = re.compile(r"\W*(?:(?:hey|hi|ok|okay)\W+)?(?:free|pre)[ -]?(?:fall|falls|file|fell)\b\W*(.*)", re.IGNORECASE | re.DOTALL)


def after_name(words: str) -> str | None:
    """What follows "Freefall" at the start; "" for the name alone, None without it."""
    m = NAME.fullmatch(words)
    return m[1].strip() if m else None


def answer_of(words: str) -> bool | None:
    """True for a clear yes, False for a no, None when it is neither."""
    said = re.sub(r"[^a-z ]+", " ", words.lower().replace("'", "").replace("\u2019", "")).split()
    if NO & set(said):
        return False
    return True if " ".join(said) in YES else None


def open_answer(words: str, called: bool = False) -> bool | None:
    """The answer an open microphone heard. Anyone in the room, or a video, can
    say "yes": that counts only with "Freefall" before it. A no always counts."""
    named = after_name(words)
    answer = answer_of(words if named is None else named)
    return None if answer and named is None and not called else answer


def question_of(dialog: str, key: str = "F9", open_mic: bool = False) -> str:
    """What to say for the text of the confirmation window."""
    step = dialog.removeprefix("Freefall wants to do this:").split("OK does it.")[0]
    step = " ".join(step.split())
    if open_mic:  # ends in "no": if the microphone hears this itself, that allows nothing
        return f"May I do this? {step[:200]}. To allow it, say: Freefall, yes. Otherwise, say no."
    return f"May I do this? {step[:200]}. Hold {key[0]} {key[1:]} and say yes or no."


def find_client() -> Path:
    """The installed client next to this file, else the one cargo built."""
    for path in (
        HERE / "freefall-windows.exe",
        HERE.parent / "target/release/freefall-windows.exe",
        HERE.parent / "target/debug/freefall-windows.exe",
    ):
        if path.is_file():
            return path
    sys.exit("freefall-windows.exe is missing. Run install-windows.ps1 again.")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def decider_for(model: str) -> str:
    """Who judges for this model. Whether a task is done: the model's own
    company or computer, which already gets the screen (the offline checker
    cannot see it, so it could never call a task done). Whether a step is
    risky: the offline rules, except for OpenAI, which has a model for both."""
    if model.startswith("openai:"):
        return "openai:gpt-6-luna"
    return f"split:structured:{model}|local"


def ollama(path: str, body: dict | None = None, seconds: float = 2) -> dict:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(OLLAMA + path, data, {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=seconds) as reply:
        return json.load(reply)


def wake_local_model(name: str) -> None:
    """Start Ollama when it is not running, check the model is there, and load
    it in the background: the first request need not wait for it."""
    try:
        ollama("/api/version")
    except OSError:
        installed = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ollama/ollama.exe"
        print("Starting Ollama...", flush=True)
        try:
            subprocess.Popen(
                [str(installed) if installed.is_file() else "ollama", "serve"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
            )  # fmt: skip
        except OSError:
            sys.exit('Ollama, which runs the AI on this PC, is missing. Choose an AI in Settings in Freefall.')
        for _ in range(60):
            time.sleep(0.5)
            try:
                ollama("/api/version")
                break
            except OSError:
                pass
        else:
            sys.exit("Ollama does not answer. Restart the PC, then start Freefall again.")
    names = {m["name"] for m in ollama("/api/tags", seconds=10)["models"]}
    if name not in names and f"{name}:latest" not in names:
        sys.exit(f'The AI model {name} is not on this PC. Choose an AI in Settings in Freefall.')

    def load() -> None:
        try:
            ollama("/api/generate", {"model": name, "keep_alive": "30m"}, 180)
        except OSError:
            pass  # the first request says what is wrong

    threading.Thread(target=load, daemon=True).start()


class Brain:
    """`freefall serve` for this window only: it serves the holder of a fresh
    token, and exits when this process does (its stdin closes)."""

    def __init__(self, model: str | None):
        self.start(model)

    def start(self, model: str | None) -> None:
        self.model = model
        port = free_port()
        self.url = f"ws://127.0.0.1:{port}/v1/session"
        token = secrets.token_hex(32)
        self.client_env = os.environ | {"FREEFALL_OWNER_TOKEN": token, "FREEFALL_OWNER_BRAIN": self.url}
        # python.exe also when pythonw runs this (app.py): the brain writes to a pipe.
        python = Path(sys.executable).with_name("python.exe")
        args = [str(python), "-m", "freefall.cli", "serve", "--port", str(port), "--only-named-hosted"]
        if model:
            args += ["--provider", model]
        env = os.environ | {"FREEFALL_OWNER_TOKEN": token, "FREEFALL_EXIT_WITH_APP": "1"}
        if model and "FREEFALL_DECIDER" not in env:
            env["FREEFALL_DECIDER"] = decider_for(model)
        self.lines: list[str] = []
        self.process = subprocess.Popen(
            args,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
            # Ctrl+C stops the request first. No window of its own under app.py, which has none to share.
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP
            | (0 if ctypes.windll.kernel32.GetConsoleWindow() else subprocess.CREATE_NO_WINDOW),
        )
        threading.Thread(target=self._read, daemon=True).start()
        self._wait(port)

    def _read(self) -> None:
        for line in self.process.stdout:
            self.lines = [*self.lines[-50:], line.rstrip()]

    def _wait(self, port: int) -> None:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and self.process.poll() is None:
            with socket.socket() as s:
                s.settimeout(0.3)
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    return
            time.sleep(0.2)
        self.stop()
        sys.exit("The Freefall brain did not start:\n" + "\n".join(self.lines))

    def stop(self) -> None:
        try:
            self.process.stdin.close()
            self.process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            self.process.kill()


def chosen_model() -> str | None:
    """The AI the user chose, ready to use: loaded when it runs on this PC."""
    model = CHOSEN.read_text(encoding="utf-8").strip() if CHOSEN.is_file() else None
    if model and model.startswith("ollama:"):
        wake_local_model(model.removeprefix("ollama:"))
    return model


def take_saved_keys() -> None:
    """A key saved after this window opened is not in its environment yet."""
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as saved:
        for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY"):
            try:
                os.environ[name] = winreg.QueryValueEx(saved, name)[0]
            except OSError:
                pass


def change_ai(brain: Brain) -> bool:
    """Ask for another AI in this window and go on with it. False: kept the old one."""
    script = HERE / "choose-model.ps1"
    done = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-FromFreefall",
         "-InstallDir", str(CHOSEN.parent)]
    )  # fmt: skip
    if done.returncode != 0:
        print(f"Freefall goes on with {brain.model or 'the AI it had'}.")
        return False
    take_saved_keys()
    model = chosen_model()
    brain.stop()
    brain.start(model)
    print(f"Freefall now uses {model}.")
    return True


class Speaker:
    """Speaks with the voice built into Windows, in a helper process."""

    # Each line is one text in base64, so no text can become a command. An empty line stops speaking.
    SCRIPT = (
        "Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "while ($null -ne ($l = [Console]::In.ReadLine())) { $s.SpeakAsyncCancelAll(); if ($l) { "
        "[void]$s.SpeakAsync([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($l))) } }"
    )

    def __init__(self):
        self.process = None
        self.until = 0.0  # about when it is silent again: an open microphone hears it
        try:
            self.process = subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", self.SCRIPT],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                encoding="ascii", creationflags=subprocess.CREATE_NO_WINDOW,
            )  # fmt: skip
        except OSError as exc:
            print(f"Freefall cannot speak: {exc}. It still shows its questions.")

    def say(self, text: str) -> None:
        if self.process is None:
            return
        self.until = time.monotonic() + 0.4 + 0.09 * len(text)
        try:
            self.process.stdin.write(base64.b64encode(text.encode()).decode() + "\n")
            self.process.stdin.flush()
        except OSError:
            self.process = None

    def quiet(self) -> None:
        self.say("")

    def close(self) -> None:
        if self.process is not None:
            self.process.kill()


class Dialog:
    """The confirmation window of one freefall-windows process, answered by
    voice. The user can also press its buttons; then `open` turns false."""

    def __init__(self, handle: int, pid: int):
        self.handle, self.pid = handle, pid

    @staticmethod
    def _user32():
        user32 = ctypes.WinDLL("user32")
        user32.FindWindowExW.restype = user32.GetDlgItem.restype = ctypes.c_void_p
        user32.FindWindowExW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p]
        user32.GetDlgItem.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        user32.PostMessageW.argtypes = [ctypes.c_void_p, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.SendMessageTimeoutW.argtypes = [
            ctypes.c_void_p, wintypes.UINT, wintypes.WPARAM, ctypes.c_void_p, wintypes.UINT, wintypes.UINT,
            ctypes.c_void_p,
        ]  # fmt: skip
        return user32

    @classmethod
    def find(cls, pid: int) -> Dialog | None:
        user32, handle, owner = cls._user32(), None, wintypes.DWORD()
        while handle := user32.FindWindowExW(None, handle, None, DIALOG_TITLE):
            user32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
            if owner.value == pid:
                return cls(handle, pid)
        return None

    def open(self) -> bool:
        now = Dialog.find(self.pid)
        return now is not None and now.handle == self.handle

    def text(self) -> str:
        user32, buffer = self._user32(), ctypes.create_unicode_buffer(4096)
        label = user32.GetDlgItem(self.handle, 0xFFFF)
        user32.SendMessageTimeoutW(label, WM_GETTEXT, len(buffer), buffer, 2, 1000, None)
        return buffer.value

    def answer(self, yes: bool) -> None:
        if self.open():
            self._user32().PostMessageW(self.handle, WM_COMMAND, IDOK if yes else IDCANCEL, 0)


class Voice:
    """What Freefall hears (only while F9 is held) and says."""

    def __init__(self, talk: Talk, stt):
        self.talk, self.stt, self.speaker = talk, stt, Speaker()
        self.asked = lambda question: None  # app.py shows it in its window
        self.open_mic = False  # app.py: an open microphone listens for the answer too
        self.asking = 0  # counts up with each question; 0 while there is none
        self.asked_so_far = 0
        self.spoken: bool | None = None  # what it heard

    def answer(self, asking: int, yes: bool) -> None:
        """An answer from the open microphone, for that question only."""
        if asking and asking == self.asking:
            self.spoken = yes

    def hear(self, going=lambda: True) -> str | None:
        """The words said while F9 was held; None once `going` is false."""
        pcm = self.talk.record(going, self.speaker.quiet)
        if pcm is None:
            return None
        if len(pcm) < MIN_TALK_S * RATE * 2:
            print("That was too short. Hold F9 while you speak.")
            return ""
        try:
            return asyncio.run(self.stt.transcribe(pcm, RATE)).strip()
        except Exception as exc:  # the next try may work: say why and go on
            print(f"Could not transcribe that: {exc}")
            return ""

    def ask(self, question: str, going=lambda: True) -> bool | None:
        """A clear yes or no; None once `going` is false."""
        self.speaker.say(question)
        self.spoken = None
        self.asked_so_far += 1
        self.asking = self.asked_so_far
        try:
            while (words := self.hear(lambda: self.spoken is None and going())) is not None:
                print(f'You said: "{words}"', flush=True)
                if (answer := answer_of(words)) is not None:
                    return answer
                self.speaker.say(f"Please hold {self.talk.name[0]} {self.talk.name[1:]} and say yes or no.")
            self.speaker.quiet()
            return self.spoken
        finally:
            self.asking = 0


def answer_dialogs(process: subprocess.Popen, voice: Voice) -> None:
    """While the request runs, ask out loud what its window asks."""
    while process.poll() is None:
        dialog = Dialog.find(process.pid)
        if dialog is None:
            time.sleep(0.1)
            continue
        text = dialog.text()
        print(f"\n{text}\nHold {voice.talk.name} and say yes or no, or use the window.", flush=True)
        question = question_of(text, voice.talk.name, voice.open_mic)
        voice.asked(question)
        answer = voice.ask(question, dialog.open)
        # The answer is for the step that was read out, never for a later one.
        if answer is not None and dialog.text() == text:
            dialog.answer(answer)
        while dialog.open() and process.poll() is None:
            time.sleep(0.05)


def run_request(client: Path, brain: Brain, text: str, seconds: int, voice: Voice | None = None) -> int:
    if brain.process.poll() is not None:
        sys.exit("The Freefall brain stopped:\n" + "\n".join(brain.lines))
    process = subprocess.Popen(
        [str(client), "--brain", brain.url, "--mode", "drive", "--allow-drive", "--seconds", str(seconds),
         "--text", text],
        env=brain.client_env,
    )  # fmt: skip
    try:
        if voice:
            answer_dialogs(process, voice)
        return process.wait()
    except KeyboardInterrupt:
        return 1
    finally:
        # Ctrl+C reached the client too: it lets go of the mouse and keys and ends.
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()


class Talk:
    """F9 as push to talk. RegisterHotKey keeps the key from the app in front;
    it is not a modifier, so holding it never changes what the agent types."""

    def __init__(self, key: int = VK_F9, device: int | None = None):
        import sounddevice

        self.audio, self.key, self.device = sounddevice, key, device
        self.name = f"F{key - 0x6F}"
        self.button = False  # app.py: its button is held
        self.on_sound = lambda level: None  # app.py: 0 quiet to 1 loud
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        if not self.user32.RegisterHotKey(None, 1, MOD_NOREPEAT, key):
            sys.exit(f"Another program uses {self.name}. Close it, or use --type.")

    def _held(self) -> bool:
        return self.button or bool(self.user32.GetAsyncKeyState(self.key) & 0x8000)

    def close(self) -> None:
        """Give the key back. On the thread that made this."""
        self.user32.UnregisterHotKey(None, 1)

    def pressed(self) -> bool:
        """The key went down since the last look, or the button is held."""
        message = wintypes.MSG()
        return bool(self.user32.PeekMessageW(ctypes.byref(message), None, WM_HOTKEY, WM_HOTKEY, 1)) or self.button

    def record(self, going=lambda: True, started=lambda: None) -> bytes | None:
        """Wait for F9, then the sound while it is held (mono PCM16). None if
        `going` turned false first. `started` is called when F9 goes down."""
        message = wintypes.MSG()
        # Presses made while the last request ran are not a new request.
        while self.user32.PeekMessageW(ctypes.byref(message), None, WM_HOTKEY, WM_HOTKEY, 1):
            pass
        while not self.user32.PeekMessageW(ctypes.byref(message), None, WM_HOTKEY, WM_HOTKEY, 1):
            if self.button:
                break
            if not going():
                return None
            time.sleep(0.01)  # not GetMessage: Ctrl+C must get through
        started()
        print("Listening...", flush=True)
        return self.listen(self._held)

    def listen(self, going) -> bytes:
        """The sound while `going` is true (mono PCM16)."""
        chunks: list[bytes] = []

        def heard(data, *_) -> None:
            chunks.append(bytes(data))
            loudest = max(map(abs, memoryview(chunks[-1]).cast("h")), default=0)
            self.on_sound((loudest / 32768) ** 0.5)

        with self.audio.RawInputStream(samplerate=RATE, channels=1, dtype="int16", device=self.device, callback=heard):
            end = time.monotonic() + MAX_TALK_S
            while going() and time.monotonic() < end:
                time.sleep(0.01)
            time.sleep(0.15)  # the end of the last word
        return b"".join(chunks)


class OpenMic:
    """A microphone that stays open: `utterance` gives each thing said. Sound
    is kept while the caller is busy with the last one, so nothing is cut."""

    SILENT_S = 5  # no sound data at all for this long: the microphone is gone

    def __init__(self, talk: Talk, deaf_until=lambda: 0.0):
        self.talk, self.deaf_until = talk, deaf_until
        self.chunks: queue.Queue = queue.Queue(maxsize=1200)
        self.stream = talk.audio.RawInputStream(
            samplerate=RATE, channels=1, dtype="int16", device=talk.device, blocksize=RATE // 20, callback=self._heard
        )
        self.stream.start()
        self.forget()

    def _heard(self, data, *_) -> None:
        try:
            self.chunks.put_nowait((time.monotonic(), bytes(data)))
        except queue.Full:
            pass

    def forget(self, quick: bool = False) -> None:
        """Drop what was said so far. A request may pause between sentences
        ("Write to Anna. Do not send it."): it ends after a second or two of
        silence. `quick`: only a word like "stop" is waited for."""
        from freefall.audio.vad import EnergyVAD

        while not self.chunks.empty():
            self.chunks.get_nowait()
        wait = {"hangover_ms": 400} if quick else {"hangover_ms": 1100, "hangover_per_s_ms": 200, "max_hangover_ms": 2200}
        self.vad = EnergyVAD(rate=RATE, max_utterance_s=30, **wait)

    def utterance(self, going=lambda: True) -> bytes | None:
        last = time.monotonic()
        while going():
            try:
                at, sound = self.chunks.get(timeout=0.05)
            except queue.Empty:
                if time.monotonic() - last > self.SILENT_S:
                    raise OSError("it stopped sending sound") from None
                continue
            last = time.monotonic()
            if at < self.deaf_until():  # Freefall itself is speaking
                self.vad.flush()
                continue
            loudest = max(map(abs, memoryview(sound).cast("h")), default=0)
            self.talk.on_sound((loudest / 32768) ** 0.5)
            for event in self.vad.feed(sound, emit_speech=False):
                if event.kind == "end":
                    return event.pcm
        return None

    def close(self) -> None:
        self.stream.close()


def listen_loop(client: Path, brain: Brain, seconds: int, voice: Voice) -> None:
    while True:
        print("\nHold F9 and say what Freefall should do, or say \"change AI\". Ctrl+C ends Freefall.", flush=True)
        text = voice.hear()
        if not text:
            print("No words heard. Check the microphone in Windows Settings > System > Sound.")
            continue
        print(f'You said: "{text}"', flush=True)
        if wants_other_ai(text):
            voice.speaker.say("Choose the AI in the Freefall window.")
            if change_ai(brain):
                voice.speaker.say("Done. Freefall is ready.")
            continue
        if run_request(client, brain, text, seconds, voice) != 0:
            voice.speaker.say("I stopped before that was finished.")


def drive_allowed(voice: Voice | None) -> bool:
    """Asked on the first start only; the yes is kept in ALLOWED."""
    if ALLOWED.is_file():
        return True
    what = "Freefall can see the monitor you work on, and use your mouse and keyboard in any app. "
    print(what + "\nEsc twice stops it. It asks before it sends, deletes or pays.")
    if voice:
        print("Hold F9 and say yes to allow this from now on, or no.", flush=True)
        yes = voice.ask(what + "Do you allow this from now on? Hold F 9 and say yes or no.")
    else:
        try:
            yes = input("Type yes to allow this from now on: ").strip().lower() in ("y", "yes")
        except EOFError:
            yes = False
    if not yes:
        print("Nothing was started.")
        return False
    allow_drive()
    return True


def allow_drive() -> None:
    ALLOWED.parent.mkdir(parents=True, exist_ok=True)
    ALLOWED.write_text("Drive was allowed. Delete this file to be asked again.\n", encoding="utf-8")


def only_one() -> object:
    """Two copies would fight over the mouse. The handle lives as long as this process."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel32.CreateMutexW(None, False, "Local\\FreefallTalk")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        sys.exit("Freefall is already open. Use that window, or close it first.")
    return handle


def type_loop(client: Path, brain: Brain, seconds: int) -> None:
    while True:
        text = input('\nWhat should Freefall do? (or "change AI") ').strip()
        if wants_other_ai(text):
            change_ai(brain)
        elif text:
            run_request(client, brain, text, seconds)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--type", action="store_true", help="type each request instead of speaking")
    ap.add_argument("--text", help="do this one request and exit")
    ap.add_argument("--model", help="vendor:model, for example anthropic:claude-haiku-5-5 (default: the one chosen)")
    ap.add_argument("--stt", default="parakeet:v3", help="speech model on this computer (default parakeet:v3)")
    ap.add_argument("--seconds", type=int, default=300, help="time limit for one request (default 300)")
    args = ap.parse_args()
    client = find_client()
    ctypes.windll.kernel32.SetConsoleTitleW("Freefall")
    if ctypes.windll.shell32.IsUserAnAdmin():
        sys.exit(
            "Freefall does not run as administrator: a mistake could then change Windows itself.\n"
            "Close this window and open Freefall from the Start menu."
        )
    _one = only_one()

    voice = None
    if not args.type and not args.text:
        from freefall.audio import local_speech
        from freefall.audio.stt import make_stt
        from freefall.config import Config

        if not local_speech.is_local(args.stt):
            ap.error("--stt takes a model on this computer: " + ", ".join(local_speech.MODELS))
        if problem := local_speech.problem(args.stt):
            sys.exit(f"Voice is not ready: {problem}\nUse --type to type requests instead.")
        voice = Voice(Talk(), make_stt(args.stt, Config()))

    brain = None
    try:
        if not drive_allowed(voice):
            return 1
        model = args.model or chosen_model()
        if model:
            print(f"AI: {model}")
        else:
            print('No AI is chosen yet. Say or type "change AI" to choose one.')
        if args.model and args.model.startswith("ollama:"):
            wake_local_model(model.removeprefix("ollama:"))
        print("Esc twice stops a request. Starting the Freefall brain...", flush=True)
        brain = Brain(model)
        for line in brain.lines:
            if line.startswith("note:"):
                print(line)
        if args.text:
            return run_request(client, brain, args.text, args.seconds)
        if voice:
            voice.speaker.say("Freefall is ready. Hold F 9 and tell me what to do.")
            listen_loop(client, brain, args.seconds, voice)
        else:
            type_loop(client, brain, args.seconds)
    except (KeyboardInterrupt, EOFError):
        print("\nFreefall closed.")
    finally:
        if voice:
            voice.speaker.close()
        if brain:
            brain.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
