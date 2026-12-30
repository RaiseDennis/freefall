"""clients/windows/talk.py: what counts as a spoken yes, and what is read out."""

import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "freefall_talk", Path(__file__).parents[1] / "clients" / "windows" / "talk.py"
)
talk = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(talk)


@pytest.mark.parametrize("words", ["Yes.", "yes, please", "Go ahead!", "Okay.", "Yes, do it."])
def test_a_clear_yes(words):
    assert talk.answer_of(words) is True


@pytest.mark.parametrize("words", ["No.", "Don't do it", "don\u2019t", "yes, no, wait", "Do not", "stop", "cancel that"])
def test_a_no_wins_over_a_yes(words):
    assert talk.answer_of(words) is False


@pytest.mark.parametrize("words", ["", "Yes, the page says pay now", "yesterday", "open the calculator", "okay so um"])
def test_anything_else_is_not_an_answer(words):
    assert talk.answer_of(words) is None


def test_the_step_is_read_out_and_cut():
    said = talk.question_of("Freefall wants to do this:\n\npress return (it may send)\n\nOK does it. Cancel does not.")
    assert said == "May I do this? press return (it may send). Hold F 9 and say yes or no."
    assert len(talk.question_of("x" * 5000)) < 300


@pytest.mark.parametrize(
    "words", ["Change AI.", "change A.I.", "Switch the model", "choose my AI model", "Please change the AI", "Pick a I"]
)
def test_change_ai(words):
    assert talk.wants_other_ai(words)


@pytest.mark.parametrize("words", ["", "change the AI settings in Word", "search for AI", "switch to Chrome", "change it"])
def test_other_requests_are_not_change_ai(words):
    assert not talk.wants_other_ai(words)


def test_a_failed_change_keeps_the_running_brain(monkeypatch):
    class Running:
        model = "ollama:qwen3.5:27b"

        def stop(self):
            raise AssertionError("stopped")

    monkeypatch.setattr(talk.subprocess, "run", lambda *a, **k: talk.subprocess.CompletedProcess(a, 1))
    assert not talk.change_ai(Running())


def test_the_checker_goes_to_no_other_company():
    from freefall.config import Config
    from freefall.safety.egress import is_local

    local = talk.decider_for("ollama:qwen3.5:27b")
    assert is_local("decider", local, Config())  # the screen stays on this computer
    for hosted in (
        "split:structured:ollama:qwen3-vl:235b-cloud|local",
        "split:local|openai:gpt-6-luna",
        "split:openai:gpt-6-luna|local",
        "split:local|",
        "split:local",
    ):
        assert not is_local("decider", hosted, Config()), hosted
    assert talk.decider_for("anthropic:claude-haiku-5-5") == "split:structured:anthropic:claude-haiku-5-5|local"
    assert talk.decider_for("openai:gpt-6.1-terra") == "openai:gpt-6-luna"


class Talk:
    name = "F9"

    def __init__(self, *heard):
        self.heard = list(heard)

    def record(self, going, started):
        return self.heard.pop(0) if self.heard else None


class Stt:
    async def transcribe(self, pcm, rate):
        return pcm.strip(b"\0").decode()


class Silent:
    def __init__(self):
        self.said = []

    def say(self, text):
        self.said.append(text)

    def quiet(self):
        pass


def voice(monkeypatch, *heard):
    monkeypatch.setattr(talk, "Speaker", Silent)
    return talk.Voice(Talk(*(h.encode().ljust(talk.RATE, b"\0") for h in heard)), Stt())


def test_an_unclear_answer_is_asked_again(monkeypatch):
    v = voice(monkeypatch, "what was that", "yes")
    assert v.ask("May I?") is True
    assert len(v.speaker.said) == 2


def test_a_closed_window_is_no_answer(monkeypatch):
    assert voice(monkeypatch, "hmm").ask("May I?") is None


def test_drive_is_asked_once(monkeypatch, tmp_path):
    monkeypatch.setattr(talk, "ALLOWED", tmp_path / "Freefall" / "drive-allowed")
    assert not talk.drive_allowed(voice(monkeypatch, "no"))
    assert talk.drive_allowed(voice(monkeypatch, "yes"))
    assert talk.drive_allowed(voice(monkeypatch))  # not asked again


@pytest.mark.parametrize(
    "words, rest",
    [
        ("Freefall, open the calculator.", "open the calculator."),
        ("Hey free fall open Chrome", "open Chrome"),
        ("Free file. Stop.", "Stop."),
        ("Freefall.", ""),
        ("Pre-fall, write an email", "write an email"),
        ("Prefer the blue one", None),
        ("The free fall was long", None),
        ("Free parking is over there", None),
        ("open the calculator", None),
        ("", None),
    ],
)
def test_the_name(words, rest):
    assert talk.after_name(words) == rest


@pytest.mark.parametrize(
    "words, called, answer",
    [
        ("Freefall, yes.", False, True),
        ("Freefall, go ahead", False, True),
        ("Yes.", True, True),  # "Freefall" ... "yes"
        ("Yes.", False, None),  # a video, or someone in the room
        ("Okay", False, None),
        ("No.", False, False),
        ("Freefall, no", False, False),
        ("To allow it, say: Freefall, yes. Otherwise, say no.", False, False),  # its own question
        ("Freefall, yes. Otherwise, say no.", False, False),
        ("what a nice day", False, None),
    ],
)
def test_an_open_microphone_allows_only_by_name(words, called, answer):
    assert talk.open_answer(words, called) is answer


def test_a_spoken_answer_is_for_its_own_question_only(monkeypatch):
    v = voice(monkeypatch)
    v.answer(v.asking, True)  # nothing is asked
    assert v.spoken is None
    for yes in (True, False):

        def hear(going, yes=yes):
            v.answer(v.asking - 1, not yes)  # meant for the question before
            assert going()
            v.answer(v.asking, yes)
            assert not going()

        monkeypatch.setattr(v, "hear", hear)
        assert v.ask("May I?") is yes
    assert v.asking == 0


def load_app():
    pytest.importorskip("tkinter")
    spec = importlib.util.spec_from_file_location("freefall_app", Path(talk.__file__).with_name("app.py"))
    app = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(app)
    return app


def test_an_open_microphone_acts_only_on_requests():
    meant = load_app().meant_for_freefall
    assert meant("Freefall, open the calculator", "name", False) == "open the calculator"
    assert meant("open the calculator", "name", False) is None
    assert meant("open the calculator", "name", True) == "open the calculator"  # "Freefall" ... "open the calculator"
    assert meant("Freefall", "open", False) == ""
    apps = {"calculator", "word", "visual studio code"}
    for request in ("Open the calculator", "Start Word", "Please open Visual Studio Code and make a file", "Scroll down"):
        assert meant(request, "open", False, apps) == request
    for chatter in ("Open the door please", "Start the car", "Word is out", "Close the window, it's cold", "The shop is open today", "Can you open this jar?", "He said he would be late", "Yes", ""):
        assert meant(chatter, "open", False, apps) is None, chatter


def test_settings_survive_and_odd_ones_are_defaults(tmp_path):
    app = load_app()
    path = tmp_path / "Freefall" / "settings.json"
    assert app.load_settings(path) == app.DEFAULTS
    mine = {"way": "name", "mic": "Desk microphone", "key": "F8", "speak": False, "seconds": 900}
    app.save_settings(mine, path)
    assert app.load_settings(path) == mine
    for odd in ("[]", "{", '{"key": "F12", "seconds": 7, "speak": "yes", "mic": 3, "other": 1}'):
        path.write_text(odd, encoding="utf-8")
        assert app.load_settings(path) == app.DEFAULTS, odd
    assert app.model_shown("ollama:qwen3.5:27b") == "qwen3.5:27b (on this PC)"
    assert app.model_shown(None) == "No AI chosen"
