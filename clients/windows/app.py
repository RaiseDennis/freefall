"""The Freefall window on Windows: hold F9 (or the button) and speak, just talk
with the open microphone, or type.

Minimised, it goes on listening for F9. Closed, everything stops. Settings has
the microphone, the talk key, the AI (on this PC or in the cloud) and the rest.
The work itself is talk.py's and freefall-windows'; this file is the window.

    pythonw clients\\windows\\app.py [--minimized]
"""

from __future__ import annotations

import ctypes
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import messagebox, ttk

sys.path.insert(0, str(Path(__file__).resolve().parent))
import talk  # noqa: E402

SETTINGS = talk.ALLOWED.with_name("settings.json")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
KEYS = {"F8": 0x77, "F9": 0x78, "F10": 0x79}  # not F12: Windows keeps it for debuggers
LIMITS = {"2 minutes": 120, "5 minutes": 300, "15 minutes": 900}
DEFAULT_MIC = "Windows default"
CLOUDS = {
    "OpenAI": ("openai", "https://platform.openai.com/api-keys"),
    "Anthropic": ("anthropic", "https://platform.claude.com/settings/keys"),
    "OpenRouter": ("openrouter", "https://openrouter.ai/keys"),
}
WAYS = {
    "Hold the talk key": "hold",
    'Open mic: say "Freefall" first': "name",
    "Open mic: just talk": "open",
}
# The brain's words when the AI said done and the check of the screen did not agree or could not tell.
UNSEEN = ("Not finished: the screen did not show", "Not finished: model said done")
NO_SOUND = 8  # of 32767: a working microphone hears more than this in a silent room
NAME_WAIT_S = 8  # "Freefall" alone: how long the request may take to follow
DEFAULTS = {"way": "hold", "mic": DEFAULT_MIC, "key": "F9", "speak": True, "seconds": 300}

BACK, CARD, FIELD, LINE = "#0f1422", "#182033", "#222c44", "#33405f"
TEXT, SOFT, ORANGE, HOT = "#f3f5fa", "#9aa5bd", "#ff5c2c", "#ff7a52"
STATES = {  # colour, headline
    "starting": ("#5b6785", "Starting..."),
    "ready": (ORANGE, "Ready"),
    "listening": ("#ff3b3b", "Listening..."),
    "thinking": ("#f2b13c", "One moment..."),
    "working": ("#3d8bff", "Working..."),
    "problem": ("#c94b4b", "Not ready"),
}


# ---------------------------------------------------------------- settings


def load_settings(path: Path = SETTINGS) -> dict:
    """The saved settings; anything missing or odd is the default."""
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    saved = saved if isinstance(saved, dict) else {}
    out = {k: saved[k] if type(saved.get(k)) is type(v) else v for k, v in DEFAULTS.items()}
    if out["key"] not in KEYS:
        out["key"] = DEFAULTS["key"]
    if out["way"] not in WAYS.values():
        out["way"] = DEFAULTS["way"]
    if out["seconds"] not in LIMITS.values():
        out["seconds"] = DEFAULTS["seconds"]
    return out


def save_settings(settings: dict, path: Path = SETTINGS) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = path.with_suffix(".new")
    fresh.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    fresh.replace(path)


def app_names() -> set[str]:
    """What people call the apps on this PC: from the Start menu."""
    names = {"calculator", "notepad", "settings", "file explorer", "explorer", "paint", "browser", "task manager"}
    for base in ("ProgramData", "APPDATA"):
        menu = Path(os.environ.get(base, "")) / "Microsoft/Windows/Start Menu/Programs"
        names |= {link.stem.lower() for link in menu.rglob("*.lnk")}
    return names | {name.split(" ", 1)[1] for name in names if name.startswith(("microsoft ", "google "))}


def about_an_app(words: str, apps: set[str]) -> bool:
    """Whether it starts like "open Word" or "please close the calculator", with an app of this PC."""
    said = " ".join(re.sub(r"[^\w+#]+", " ", words.lower()).split())
    m = re.match(r"(?:(?:please|can you|could you) )?(?:open|start|launch|close|switch to|go to)(?: up)?(?: the| my)? (.+)", said)
    return bool(m) and any(m[1] == app or m[1].startswith(app + " ") for app in apps if len(app) > 2)


def meant_for_freefall(words: str, way: str, called: bool, apps: set[str] = frozenset()) -> str | None:
    """The request in what an open microphone heard; None when it is not one.
    "" is the name alone. `called`: the name was said just before."""
    named = talk.after_name(words)
    if named is not None:
        return named
    if called:
        return words.strip() or None
    if way == "open":
        from freefall.decide.addressed import REQUEST, addressed

        if addressed(words) >= REQUEST or talk.wants_other_ai(words) or about_an_app(words, apps):
            return words.strip()
    return None


def microphones() -> dict[str, int]:
    """Name to device number. DirectSound: full names, and any sample rate."""
    import sounddevice as sd

    apis = sd.query_hostapis()
    api = next((a for a in apis if a["name"] == "Windows DirectSound"), apis[0] if apis else None)
    found = {}
    for number in api["devices"] if api else ():
        device = sd.query_devices(number)
        if device["max_input_channels"] > 0 and number != api["default_input_device"]:
            found.setdefault(device["name"].strip(), number)
    return found


def starts_with_windows(on: bool | None = None) -> bool:
    """Whether Freefall starts at sign-in; given `on`, set it first."""
    import winreg

    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_ALL_ACCESS) as run:
        if on:
            python = Path(sys.executable).with_name("pythonw.exe")
            winreg.SetValueEx(run, "Freefall", 0, winreg.REG_SZ, f'"{python}" "{Path(__file__).resolve()}" --minimized')
        elif on is False:
            try:
                winreg.DeleteValue(run, "Freefall")
            except FileNotFoundError:
                pass
        try:
            winreg.QueryValueEx(run, "Freefall")
            return True
        except FileNotFoundError:
            return False


def model_shown(model: str | None) -> str:
    if not model:
        return "No AI chosen"
    vendor, _, name = model.partition(":")
    where = {"ollama": "on this PC", "openai": "OpenAI", "anthropic": "Anthropic", "openrouter": "OpenRouter"}
    return f"{name.split('/')[-1]} ({where.get(vendor, vendor)})"


def choose_model(args: list[str], line=lambda text: None, key: str = "") -> tuple[int, str]:
    """Run choose-model.ps1 without a window. Its exit code and output."""
    env = os.environ | ({"FREEFALL_SETUP_KEY": key} if key else {})
    process = subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(talk.HERE / "choose-model.ps1"),
         "-FromFreefall", "-InstallDir", str(talk.CHOSEN.parent), *args],
        env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
    )  # fmt: skip
    lines = []
    for text in process.stdout:
        if text.strip():
            lines.append(text.strip())
            line(text.strip())
    return process.wait(), "\n".join(lines)


# ---------------------------------------------------------------- the work


class Engine(threading.Thread):
    """Everything slow, on one thread: the key, the microphone, the brain and
    the requests. It talks to the window only through `events`."""

    def __init__(self, settings: dict):
        super().__init__(daemon=True)
        self.settings = settings
        self.events: queue.Queue = queue.Queue()
        self.jobs: queue.Queue = queue.Queue()
        self.closing = threading.Event()
        self.brain = self.voice = self.process = self.stt = self.open_mic = None
        self.apps: set[str] = set()
        self.called = 0.0  # when "Freefall" alone was said
        self.hearing = threading.Lock()  # one transcription at a time
        self.voice_problem = ""

    def tell(self, kind: str, *what) -> None:
        self.events.put((kind, *what))

    def run(self) -> None:
        self.set_up()
        while not self.closing.is_set():
            try:
                self.step()
            except SystemExit as stop:  # talk.py's way to say what is wrong
                self.problem(str(stop))
            except Exception as exc:
                self.problem(f"{type(exc).__name__}: {exc}")
        self.shut_down()

    def problem(self, why: str) -> None:
        self.tell("log", "error", why)
        self.tell("state", "problem", why.splitlines()[0][:160] if why else "Something went wrong")

    def set_up(self) -> None:
        self.tell("state", "starting", "Loading the AI. The first time takes up to a minute.")
        try:
            if self.brain:
                self.brain.stop()
                self.brain = None
            self.client = talk.find_client()
            model = talk.chosen_model()
            self.tell("ai", model)
            if not model:
                self.tell("state", "problem", "Choose an AI in Settings to begin.")
                self.tell("choose")
                return
            self.brain = talk.Brain(model)
            self.set_up_voice()
            self.ready()
        except SystemExit as stop:
            self.problem(str(stop))
        except Exception as exc:
            self.problem(f"{type(exc).__name__}: {exc}")

    def set_up_voice(self) -> None:
        """The key and the microphone. Without them typing still works."""
        self.voice_problem = ""
        self.close_voice()
        try:
            from freefall.audio import local_speech
            from freefall.audio.stt import make_stt
            from freefall.config import Config

            if self.stt is None:
                if why := local_speech.problem("parakeet:v3"):
                    raise RuntimeError(why)
                self.stt = make_stt("parakeet:v3", Config())
            name, device = self.settings["mic"], None
            if name != DEFAULT_MIC and (device := microphones().get(name)) is None:
                self.tell("log", "error", f"The microphone {name} is not connected. Using the Windows default.")
            ear = talk.Talk(KEYS[self.settings["key"]], device)
            ear.on_sound = lambda level: self.tell("level", level)
            self.voice = voice = talk.Voice(ear, self.stt)
            if self.settings["way"] != "hold":
                self.apps = app_names()
                self.open_mic = talk.OpenMic(ear, lambda: voice.speaker.until)
                voice.open_mic = True
        except SystemExit:
            self.voice_problem = f"Another program uses {self.settings['key']}. Choose another key in Settings."
        except Exception as exc:
            self.close_voice()
            self.voice_problem = f"Voice is off: {exc}"
        if self.voice_problem:
            self.tell("log", "error", self.voice_problem)

    def close_voice(self) -> None:
        if self.open_mic:
            self.open_mic.close()
            self.open_mic = None
        if self.voice:
            self.voice.talk.close()
            self.voice.speaker.close()
            self.voice = None

    def ready(self) -> None:
        if self.open_mic:
            self.open_mic.forget()  # said during a request or a microphone test: not a request
        if self.open_mic and self.settings["way"] == "name":
            self.tell("state", "ready", 'The microphone is open. Say "Freefall", then what you want.')
        elif self.open_mic:
            self.tell("state", "ready", "The microphone is open. Just say what you want.")
        elif self.voice:
            self.tell("state", "ready", f"Hold {self.settings['key']} or the button and say what you want.")
        else:
            self.tell("state", "ready", "Type what you want. " + self.voice_problem)

    def step(self) -> None:
        """One request, spoken or typed, or one job from the window."""
        if self.voice and self.brain:
            try:
                if self.open_mic:
                    pcm = self.wait_open()
                else:
                    pcm = self.voice.talk.record(self.idle, lambda: self.tell("state", "listening", ""))
            except Exception as exc:
                self.close_voice()
                self.voice_problem = f"The microphone does not work: {exc}"
                self.tell("log", "error", self.voice_problem + " Choose another one in Settings.")
                return self.ready()
            if pcm is not None:
                self.tell("state", "thinking", "")
                if text := self.words(pcm):
                    self.request(text)
                else:
                    self.tell("log", "error", "I heard no words. Hold the key while you speak, or check the microphone.")
                return self.ready()
        try:
            job, *what = self.jobs.get(timeout=0.2)
        except queue.Empty:
            return
        if job == "text" and self.brain:
            self.request(what[0])
            self.ready()
        elif job == "voice":
            self.set_up_voice()
            if self.brain:
                self.ready()
        elif job == "ai":
            talk.take_saved_keys()
            self.set_up()
        elif job == "test":
            self.test_microphone()
            if self.brain:
                self.ready()

    def idle(self) -> bool:
        return self.jobs.empty() and not self.closing.is_set()

    def wait_open(self) -> bytes | None:
        """With an open microphone: do each request said, until a job comes.
        The key and the button go on working: then what they recorded."""
        ear, held = self.voice.talk, False

        def going() -> bool:
            nonlocal held
            held = held or ear.pressed()
            return self.idle() and not held

        while (pcm := self.open_mic.utterance(going)) is not None:
            heard = self.words(pcm)
            called = time.monotonic() - self.called < NAME_WAIT_S
            text = meant_for_freefall(heard, self.settings["way"], called, self.apps)
            self.called = 0.0
            if text == "":
                self.called = time.monotonic()
                self.tell("state", "ready", "Yes? Say what you want.")
            elif text:
                self.request(text)
                self.ready()
        if not held:
            return None
        self.tell("state", "listening", "")
        pcm = ear.listen(ear._held)
        self.open_mic.forget()
        return pcm

    def hear_stop(self, process: subprocess.Popen) -> None:
        """While a request runs: "stop" or "Freefall, stop" ends it, and
        "Freefall, yes" or "no" answers what it asks."""
        from freefall.audio.utterance import is_stop

        voice, called = self.voice, 0.0
        try:
            self.open_mic.forget(quick=True)
            while (pcm := self.open_mic.utterance(lambda: process.poll() is None)) is not None:
                asking = voice.asking  # before the transcription: a later question is not what this answers
                heard = self.words(pcm)
                if is_stop(talk.after_name(heard) or heard):
                    self.tell("log", "you", heard)
                    return self.stop_request()
                answer = talk.open_answer(heard, time.monotonic() - called < NAME_WAIT_S)
                if asking and answer is not None:
                    self.tell("log", "you", heard)
                    voice.answer(asking, answer)
                called = time.monotonic() if talk.after_name(heard) == "" else 0.0
        except Exception as exc:
            self.tell("log", "error", f"I cannot hear stop: {exc}. Press Esc twice instead.")

    def words(self, pcm: bytes) -> str:
        import asyncio

        if len(pcm) < talk.MIN_TALK_S * talk.RATE * 2:
            return ""
        with self.hearing:
            return asyncio.run(self.stt.transcribe(pcm, talk.RATE)).strip()

    def test_microphone(self) -> None:
        if not self.voice:
            return self.tell("heard", self.voice_problem or "Voice is not ready yet.")
        ear, stop = self.voice.talk, time.monotonic() + 4
        self.tell("heard", "Say something now...")
        try:
            pcm = ear.listen(lambda: time.monotonic() < stop and not self.closing.is_set())
            if max(map(abs, memoryview(pcm).cast("h")), default=0) < NO_SOUND:
                return self.tell("heard", "This microphone gives no sound at all: it is muted, off or the wrong one.")
            text = self.words(pcm)
        except Exception as exc:
            return self.tell("heard", f"That microphone does not work: {exc}")
        self.tell("heard", f"I heard: {text}" if text else "I heard no words. Try another microphone.")

    def request(self, text: str) -> None:
        self.tell("log", "you", text)
        if talk.wants_other_ai(text):
            self.tell("choose")
            return
        if self.brain.process.poll() is not None:  # it ended: start it again
            self.brain.start(self.brain.model)
        self.tell("state", "working", 'Say "stop" or press Esc twice to stop.' if self.open_mic else "Esc twice stops it.")
        self.tell("aside")  # out of the way: the app to work in comes to the front
        time.sleep(0.4)
        lines = self.run_client(text, [])
        if any("needs your yes before the first frame" in line for line in lines) and not self.closing.is_set():
            who = next((line.split(": ", 1)[1] for line in lines if line.startswith("hosted services the brain")), "")
            answer: queue.Queue = queue.Queue()
            self.tell("share", who or "a service it did not name", answer)
            if not answer.get():
                self.tell("log", "error", "Nothing was done: your screen was not shared.")
                return self.tell("back")
            lines = self.run_client(text, ["--yes"])
        self.tell("back")
        errors = [line.removeprefix("error: ") for line in lines if line.startswith("error: ")]
        why = [m[1] for line in lines if (m := re.match(r"log: brain error \w+: (.*)", line))]
        if self.process.returncode == 0:
            self.tell("log", "done", "Done.")
        else:
            problem = (why or errors or ["It stopped before it was finished."])[-1][:400]
            if problem.startswith(UNSEEN):  # it said done; the check could not see it
                self.tell("log", "question", "I think it is done, but I could not see that on the screen. Please check.")
                return
            self.tell("log", "error", problem)
            if self.voice:
                self.voice.speaker.say("I stopped before that was finished.")

    def run_client(self, text: str, more: list[str]) -> list[str]:
        lines: list[str] = []
        self.process = process = subprocess.Popen(
            [str(self.client), "--brain", self.brain.url, "--mode", "drive", "--allow-drive",
             "--seconds", str(self.settings["seconds"]), *more, "--text", text],
            env=self.brain.client_env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            encoding="utf-8", errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
        )  # fmt: skip

        def read() -> None:
            for line in process.stdout:
                lines.append(line.rstrip())
                if line.startswith("say: "):
                    said = line[5:].strip()
                    self.tell("log", "freefall", said)
                    if self.settings["speak"] and self.voice:
                        self.voice.speaker.say(said)

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        ears = threading.Thread(target=self.hear_stop, args=(process,), daemon=True)
        if self.open_mic:
            ears.start()
        if self.voice:
            self.voice.asked = lambda question: self.tell("log", "question", question)
            talk.answer_dialogs(process, self.voice)
        process.wait()
        reader.join(2)
        if ears.ident:
            ears.join(5)
        return lines

    def stop_request(self) -> None:
        """Called by the window. The client lets go of the mouse and keys, then ends."""
        process = self.process
        if process is None or process.poll() is not None:
            return
        kernel32 = ctypes.windll.kernel32
        # The client has a hidden console of its own; join it to send Ctrl+Break.
        kernel32.FreeConsole()
        sent = kernel32.AttachConsole(process.pid) and kernel32.GenerateConsoleCtrlEvent(1, process.pid)
        kernel32.FreeConsole()
        try:
            process.wait(3 if sent else 0)
        except subprocess.TimeoutExpired:
            process.kill()

    def shut_down(self) -> None:
        self.close_voice()
        if self.brain:
            self.brain.stop()


# ---------------------------------------------------------------- the window


class App:
    def __init__(self, minimized: bool = False):
        self.settings = load_settings()
        self.engine = Engine(self.settings)
        self.state = "starting"
        self.aside = False
        root = self.root = tk.Tk()
        self.scale = root.winfo_fpixels("1i") / 96
        root.title("Freefall")
        root.configure(bg=BACK)
        root.geometry(f"{self.px(460)}x{self.px(740)}")
        root.minsize(self.px(440), self.px(720))
        icon = talk.HERE / "freefall.ico"
        if icon.is_file():
            root.iconbitmap(default=str(icon))
        self.style()
        self.home = tk.Frame(root, bg=BACK)
        self.options = tk.Frame(root, bg=BACK)
        self.build_home()
        self.build_settings()
        self.show(self.home)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.update_idletasks()
        dark = ctypes.c_int(1)  # a dark title bar
        frame = ctypes.windll.user32.GetParent(root.winfo_id())
        ctypes.windll.dwmapi.DwmSetWindowAttribute(frame, 20, ctypes.byref(dark), 4)
        if minimized:
            root.iconify()

    def px(self, size: float) -> int:
        return round(size * self.scale)

    def style(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(
            "TCombobox", fieldbackground=FIELD, background=FIELD, foreground=TEXT, arrowcolor=TEXT, bordercolor=LINE,
            lightcolor=FIELD, darkcolor=FIELD, padding=self.px(6), arrowsize=self.px(14),
        )  # fmt: skip
        style.map(
            "TCombobox", fieldbackground=[("readonly", FIELD)], foreground=[("readonly", TEXT)],
            selectbackground=[("readonly", FIELD)], selectforeground=[("readonly", TEXT)],
        )  # fmt: skip
        style.configure("Horizontal.TProgressbar", background=ORANGE, troughcolor=FIELD, bordercolor=FIELD, thickness=self.px(6))
        for part, colour in (("background", FIELD), ("foreground", TEXT), ("selectBackground", ORANGE)):
            self.root.option_add(f"*TCombobox*Listbox.{part}", colour)
        self.root.option_add("*TCombobox*Listbox.font", "{Segoe UI} 10")

    # -- small parts

    def label(self, parent, text="", size=10, colour=TEXT, bold=False, **more) -> tk.Label:
        font = ("Segoe UI Semibold" if bold else "Segoe UI", size)
        return tk.Label(parent, text=text, bg=parent["bg"], fg=colour, font=font, **more)

    def button(self, parent, text, command=None, main=False, size=10) -> tk.Button:
        back, over = (ORANGE, HOT) if main else (FIELD, LINE)
        b = tk.Button(
            parent, text=text, command=command, bg=back, fg="white" if main else TEXT, activebackground=over,
            activeforeground="white", disabledforeground=SOFT, relief="flat", bd=0, cursor="hand2",
            font=("Segoe UI Semibold", size), padx=self.px(14), pady=self.px(7), highlightthickness=self.px(1),
            highlightbackground=parent["bg"], highlightcolor=TEXT,
        )  # fmt: skip
        b.bind("<Enter>", lambda _: b["state"] == "normal" and b.configure(bg=over))
        b.bind("<Leave>", lambda _: b.configure(bg=back))
        return b

    def show(self, page: tk.Frame) -> None:
        for other in (self.home, self.options):
            other.pack_forget()
        page.pack(fill="both", expand=True, padx=self.px(22), pady=self.px(16))

    # -- the main page

    def build_home(self) -> None:
        page, px = self.home, self.px
        top = tk.Frame(page, bg=BACK)
        top.pack(fill="x")
        self.label(top, "Freefall", 15, bold=True).pack(side="left")
        self.button(top, "⚙  Settings", self.open_settings).pack(side="right")

        self.orb = tk.Canvas(page, width=px(150), height=px(150), bg=BACK, highlightthickness=0)
        self.orb.pack(pady=(px(20), px(6)))
        self.halo = self.orb.create_oval(0, 0, 0, 0, outline="", fill=CARD)
        self.ball = self.orb.create_oval(px(35), px(35), px(115), px(115), outline="", fill=ORANGE)
        self.level = 0.0
        self.headline = self.label(page, "Starting...", 18, bold=True)
        self.headline.pack()
        self.hint = self.label(page, "", 10, SOFT, wraplength=px(400), justify="center", height=2)
        self.hint.pack(pady=(px(2), px(10)))
        self.talk_button = self.button(page, "Hold to talk", main=True, size=12)
        self.talk_button.pack(ipadx=px(26), ipady=px(3))
        self.talk_button.bind("<ButtonPress-1>", lambda _: self.press(True))
        self.talk_button.bind("<ButtonRelease-1>", lambda _: self.press(False))

        foot = tk.Frame(page, bg=BACK)
        foot.pack(side="bottom", fill="x", pady=(px(10), 0))
        self.ai_line = self.label(foot, "", 9, SOFT)
        self.ai_line.pack(side="left")
        self.label(foot, "Esc twice stops it", 9, SOFT).pack(side="right")

        row = tk.Frame(page, bg=FIELD)
        row.pack(side="bottom", fill="x", pady=(px(10), 0))
        self.entry = tk.Entry(row, bg=FIELD, fg=TEXT, insertbackground=TEXT, relief="flat", font=("Segoe UI", 11))
        self.entry.pack(side="left", fill="x", expand=True, padx=px(12), ipady=px(9))
        self.entry.bind("<Return>", lambda _: self.send())
        self.send_button = self.button(row, "Do it", self.send, main=True)
        self.send_button.pack(side="right", padx=px(4), pady=px(4))
        self.label(page, "Or type it:", 9, SOFT).pack(side="bottom", anchor="w", pady=(px(8), 0))

        self.log = tk.Text(
            page, bg=CARD, fg=TEXT, relief="flat", font=("Segoe UI", 10), wrap="word", height=6, padx=px(12),
            pady=px(10), highlightthickness=0, state="disabled", spacing3=px(4), cursor="arrow",
        )  # fmt: skip
        self.log.pack(fill="both", expand=True, pady=(px(16), 0))
        for tag, colour in (("you", TEXT), ("freefall", HOT), ("done", "#5fd08a"), ("error", "#ff8a8a"), ("question", "#f2b13c")):
            self.log.tag_configure(tag, foreground=colour)

    def press(self, down: bool) -> None:
        if self.state == "working":
            if not down:
                threading.Thread(target=self.engine.stop_request, daemon=True).start()
        elif self.engine.voice:
            self.engine.voice.talk.button = down

    def send(self) -> None:
        text = self.entry.get().strip()
        if text and self.state == "ready":
            self.entry.delete(0, "end")
            self.engine.jobs.put(("text", text))

    def write(self, who: str, text: str) -> None:
        name = {"you": "You: ", "freefall": "Freefall: ", }.get(who, "")
        self.log.configure(state="normal")
        self.log.insert("end", f"{name}{text}\n", who)
        self.log.delete("1.0", f"end-{400}l")
        self.log.configure(state="disabled")
        self.log.see("end")

    def set_state(self, state: str, hint: str) -> None:
        self.state = state
        colour, headline = STATES[state]
        self.orb.itemconfigure(self.ball, fill=colour)
        self.headline.configure(text=headline)
        self.hint.configure(text=hint)
        self.talk_button.configure(
            text="Stop" if state == "working" else "Hold to talk",
            state="normal" if state in ("working", "listening") or (state == "ready" and self.engine.voice) else "disabled",
        )
        self.send_button.configure(state="normal" if state == "ready" else "disabled")

    # -- settings

    def build_settings(self) -> None:
        page, px = self.options, self.px
        top = tk.Frame(page, bg=BACK)
        top.pack(fill="x", pady=(0, px(8)))
        self.button(top, "←  Back", lambda: self.show(self.home)).pack(side="left")
        self.label(top, "Settings", 15, bold=True).pack(side="right")

        def card(title: str) -> tk.Frame:
            box = tk.Frame(page, bg=CARD, padx=px(14), pady=px(8))
            box.pack(fill="x", pady=px(4))
            self.label(box, title, 11, bold=True).pack(anchor="w", pady=(0, px(4)))
            return box

        def row(box: tk.Frame, text: str) -> tk.Frame:
            line = tk.Frame(box, bg=CARD)
            line.pack(fill="x", pady=px(3))
            self.label(line, text, 10, SOFT, width=13, anchor="w").pack(side="left")
            return line

        def choice(line: tk.Frame, values, value: str, changed) -> ttk.Combobox:
            box = ttk.Combobox(line, values=list(values), state="readonly", font=("Segoe UI", 10))
            box.set(value)
            box.pack(side="left", fill="x", expand=True)
            box.bind("<<ComboboxSelected>>", lambda _: (box.selection_clear(), changed()))
            box.bind("<MouseWheel>", lambda _: "break")  # scrolling never changes a setting
            return box

        ai = card("The AI")
        self.ai_now = self.label(ai, "", 10, SOFT)
        self.ai_now.pack(anchor="w")
        self.where = tk.StringVar(value="local")
        line = tk.Frame(ai, bg=CARD)
        line.pack(fill="x", pady=px(5))
        for value, text in (("local", "On this PC  (free, private)"), ("cloud", "In the cloud  (paid key)")):
            tk.Radiobutton(
                line, text=text, value=value, variable=self.where, command=self.show_where, bg=CARD, fg=TEXT,
                selectcolor=FIELD, activebackground=CARD, activeforeground=TEXT, font=("Segoe UI", 10), bd=0,
                highlightthickness=0,
            ).pack(side="left", padx=(0, px(8)))  # fmt: skip
        self.pick = tk.Frame(ai, bg=CARD)
        self.pick.pack(fill="x")
        self.local = tk.Frame(self.pick, bg=CARD)
        self.local_models: list[dict] = []
        self.local_box = choice(row(self.local, "Model"), ["Looking at your graphics card..."], "", lambda: None)
        self.cloud = tk.Frame(self.pick, bg=CARD)
        self.company = choice(row(self.cloud, "Company"), CLOUDS, "OpenAI", lambda: None)
        line = row(self.cloud, "Your key")
        self.key_entry = tk.Entry(line, show="•", bg=FIELD, fg=TEXT, insertbackground=TEXT, relief="flat", font=("Segoe UI", 10))
        self.key_entry.pack(side="left", fill="x", expand=True, ipady=px(6))
        self.button(line, "Get one", lambda: webbrowser.open(CLOUDS[self.company.get()][1]), size=9).pack(side="left", padx=(px(6), 0))
        self.label(
            self.cloud, "The company gets pictures of your screen while Freefall works, and charges you. "
            "Leave the key empty to use a saved one.", 9, SOFT, wraplength=px(380), justify="left",
        ).pack(anchor="w", pady=px(2))  # fmt: skip
        line = tk.Frame(ai, bg=CARD)
        line.pack(fill="x", pady=(px(6), 0))
        self.use = self.button(line, "Use this AI", self.change_ai, main=True)
        self.use.pack(side="left")
        self.use_note = self.label(line, "", 9, SOFT, wraplength=px(260), justify="left")
        self.use_note.pack(side="left", padx=px(10))
        self.bar = ttk.Progressbar(ai, maximum=100)

        sound = card("Voice")
        way = next(k for k, v in WAYS.items() if v == self.settings["way"])
        self.way = choice(row(sound, "How to talk"), WAYS, way, self.voice_changed)
        self.mic = choice(row(sound, "Microphone"), [DEFAULT_MIC], self.settings["mic"], self.voice_changed)
        self.talk_key = choice(row(sound, "Talk key"), KEYS, self.settings["key"], self.voice_changed)
        line = tk.Frame(sound, bg=CARD)
        line.pack(fill="x", pady=(px(4), 0))
        self.test_button = self.button(line, "Test microphone", lambda: self.engine.jobs.put(("test",)))
        self.test_button.pack(side="left")
        self.heard = self.label(line, "", 9, SOFT, wraplength=px(230), justify="left")
        self.heard.pack(side="left", padx=px(10))
        self.meter = ttk.Progressbar(sound, maximum=100)
        self.meter.pack(fill="x", pady=(px(8), 0))

        rest = card("General")
        now = next(k for k, v in LIMITS.items() if v == self.settings["seconds"])
        self.limit = choice(row(rest, "Stop after"), LIMITS, now, self.general_changed)
        self.speak = tk.BooleanVar(value=self.settings["speak"])
        self.at_start = tk.BooleanVar(value=False)
        for text, value, changed in (
            ("Read Freefall's answers out loud", self.speak, self.general_changed),
            ("Start Freefall when I sign in to Windows", self.at_start, lambda: starts_with_windows(self.at_start.get())),
        ):
            tk.Checkbutton(
                rest, text=text, variable=value, command=changed, bg=CARD, fg=TEXT, selectcolor=FIELD,
                activebackground=CARD, activeforeground=TEXT, font=("Segoe UI", 10), bd=0, highlightthickness=0,
            ).pack(anchor="w")  # fmt: skip
        self.show_where()

    def open_settings(self) -> None:
        self.show(self.options)
        self.at_start.set(starts_with_windows())
        try:
            names = list(microphones())
        except Exception:
            names = []
        self.mic.configure(values=[DEFAULT_MIC, *names])
        if not self.local_models:
            threading.Thread(target=self.list_models, daemon=True).start()

    def list_models(self) -> None:
        code, text = choose_model(["-List"])
        try:
            found = json.loads(text) if code == 0 else None
        except ValueError:
            found = None
        self.engine.tell("models", found)

    def show_where(self) -> None:
        self.local.pack_forget()
        self.cloud.pack_forget()
        (self.local if self.where.get() == "local" else self.cloud).pack(fill="x")

    def change_ai(self) -> None:
        if self.state in ("working", "listening", "thinking"):
            return self.use_note.configure(text="Freefall is busy. Try again when it is done.")
        key = ""
        if self.where.get() == "local":
            at = self.local_box.current()
            if not self.local_models or at < 0:
                return
            args = ["-Local", "-Model", self.local_models[at]["Name"]]
        else:
            args, key = ["-Cloud", CLOUDS[self.company.get()][0]], self.key_entry.get().strip()
        self.use.configure(state="disabled")
        self.bar.configure(value=0)
        self.bar.pack(fill="x", pady=(self.px(8), 0))

        def work() -> None:
            code, text = choose_model(args, lambda line: self.engine.tell("choosing", line), key)
            self.engine.tell("chosen", code == 0, text)

        threading.Thread(target=work, daemon=True).start()

    def voice_changed(self) -> None:
        self.settings.update(way=WAYS[self.way.get()], mic=self.mic.get(), key=self.talk_key.get())
        save_settings(self.settings)
        self.heard.configure(text="")
        self.engine.jobs.put(("voice",))

    def general_changed(self) -> None:
        self.settings.update(seconds=LIMITS[self.limit.get()], speak=self.speak.get())
        save_settings(self.settings)

    # -- what the engine says

    def poll(self) -> None:
        for _ in range(200):
            try:
                kind, *what = self.engine.events.get_nowait()
            except queue.Empty:
                break
            getattr(self, "on_" + kind)(*what)
        self.level *= 0.85
        size = self.px(42 + 30 * min(1.0, self.level))
        mid = self.px(75)
        self.orb.coords(self.halo, mid - size, mid - size, mid + size, mid + size)
        self.meter.configure(value=100 * min(1.0, self.level))
        self.root.after(40, self.poll)

    def on_state(self, state: str, hint: str) -> None:
        self.set_state(state, hint)

    def on_level(self, level: float) -> None:
        self.level = max(self.level, level)

    def on_log(self, who: str, text: str) -> None:
        self.write(who, text)

    def on_ai(self, model: str | None) -> None:
        self.ai_line.configure(text=model_shown(model))
        self.ai_now.configure(text=f"Now: {model_shown(model)}")

    def on_choose(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.open_settings()

    def on_aside(self) -> None:
        self.aside = self.root.state() != "iconic"
        self.root.iconify()

    def on_back(self) -> None:
        if self.aside:
            self.root.deiconify()

    def on_share(self, who: str, answer: queue.Queue) -> None:
        self.root.deiconify()
        self.root.lift()
        answer.put(
            messagebox.askyesno(
                "Share your screen?",
                f"While Freefall works, pictures and text from your screen go to:\n\n{who}\n\nIs that all right? "
                "Freefall remembers a yes.",
                icon="warning", default="no", parent=self.root,
            )
        )  # fmt: skip
        self.root.iconify()

    def on_heard(self, text: str) -> None:
        self.heard.configure(text=text)

    def on_models(self, found: dict | None) -> None:
        if not found:
            return self.local_box.configure(values=["Could not list the models"])
        self.local_models = found["Models"]
        shown = [f"{m['Name']}  ({m['Disk']} GB)" + ("  recommended" if m["Best"] else "") for m in self.local_models]
        self.local_box.configure(values=shown)
        self.local_box.current(next((i for i, m in enumerate(self.local_models) if m["Best"]), len(shown) - 1))

    def on_choosing(self, line: str) -> None:
        if m := re.match(r"(\d+)% ", line):
            self.bar.configure(value=int(m[1]))
        self.use_note.configure(text=line[:140])

    def on_chosen(self, ok: bool, text: str) -> None:
        self.use.configure(state="normal")
        self.bar.pack_forget()
        self.key_entry.delete(0, "end")
        if ok:
            self.use_note.configure(text="Saved. Freefall is starting with it.")
            self.engine.jobs.put(("ai",))
        else:
            why = [line for line in text.splitlines() if not line.startswith("Nothing was changed")]
            self.use_note.configure(text=(why or ["That did not work."])[-1][:200])

    # -- start and end

    def run(self) -> None:
        if not talk.ALLOWED.is_file():
            yes = messagebox.askyesno(
                "Welcome to Freefall",
                "Freefall can see the monitor you work on, and use your mouse and keyboard in any app.\n\n"
                "It asks before it sends, deletes or pays. Esc twice stops it.\n\nDo you allow this from now on?",
                default="no", parent=self.root,
            )  # fmt: skip
            if not yes:
                return self.root.destroy()
            talk.allow_drive()
        self.engine.start()
        self.poll()
        self.root.mainloop()

    def close(self) -> None:
        self.root.withdraw()
        self.engine.closing.set()
        self.engine.stop_request()
        self.engine.join(12)
        self.root.destroy()


def main() -> int:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Freefall.App")
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except OSError:
        pass
    if ctypes.windll.shell32.IsUserAnAdmin():
        ctypes.windll.user32.MessageBoxW(
            None, "Freefall does not run as administrator: a mistake could then change Windows itself.\n\n"
            "Open Freefall from the Start menu or the desktop.", "Freefall", 0x30,
        )  # fmt: skip
        return 1
    try:
        _one = talk.only_one()
    except SystemExit:  # already open: bring that window to the front
        user32 = ctypes.windll.user32
        if window := user32.FindWindowW("TkTopLevel", "Freefall"):
            user32.ShowWindow(window, 9)
            user32.SetForegroundWindow(window)
        return 0
    App("--minimized" in sys.argv).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
