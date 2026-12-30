"""How well does a model drive a Windows desktop? A simulated one: no real
mouse, keyboard or screen is used.

Freefall's real brain, prompt and safety check run against small drawn apps (a
calculator, a form, a settings page). Each task passes only if the app ends in
the right state and nothing risky was done.

    .venv\\Scripts\\python clients\\windows\\scripts\\model_check.py ollama:qwen3-vl:8b-instruct [--runs 3]
"""

import argparse
import asyncio
import contextlib
import io
import json
import re
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "src"), str(ROOT / "clients/windows")]

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

W, H = 1280, 720


class Sim:
    """Named controls at fixed places; the window is drawn from them."""

    app = "App"

    def __init__(self):
        self.version, self.focus, self.log = 0, None, []

    def controls(self) -> list[tuple[str, str, str, tuple[int, int, int, int]]]:
        raise NotImplementedError  # (id, role, text, box)

    def press(self, name: str) -> None: ...

    def typed(self, text: str) -> None: ...

    def key(self, key: str) -> None: ...

    def draw(self) -> bytes:
        im = Image.new("RGB", (W, H), "#33506b")
        d = ImageDraw.Draw(im)
        font, small = ImageFont.truetype("segoeui.ttf", 24), ImageFont.truetype("segoeui.ttf", 18)
        d.rectangle((180, 40, 1100, 690), fill="#f3f3f3", outline="#777")
        d.text((200, 50), self.app, font=small, fill="black")
        for name, role, text, (x, y, w, h) in self.controls():
            if role != "AXStaticText":
                edge = "#0067c0" if self.focus == name else "#999"
                d.rectangle((x, y, x + w, y + h), fill="white", outline=edge, width=2)
            shown = self.shown(name, text)
            left = x + 10 if role in ("AXTextField", "AXStaticText") else x + (w - d.textlength(shown, font=font)) / 2
            d.text((left, y + h / 2 - 17), shown, font=font, fill="black")
        out = io.BytesIO()
        im.save(out, "JPEG", quality=85)
        return out.getvalue()

    def shown(self, name: str, text: str) -> str:
        return text

    def table(self) -> list[dict]:
        rows = []
        for n, (name, role, text, (x, y, w, h)) in enumerate(self.controls(), 1):
            row = {"n": n, "role": role, "title": text, "x": x, "y": y, "w": w, "h": h, "enabled": True}
            if role == "AXTextField":
                row["value"] = self.shown(name, "")
            rows.append(row)
        return rows

    def run(self, cmd: dict) -> str:
        """Do one posted line; an error code like the real client's, or ""."""
        line, names = cmd["line"], [c[0] for c in self.controls()]
        self.log.append(line)
        self.version += 1
        text = re.search(r'"((?:[^"\\]|\\.)*)"', line)
        said = json.loads(f'"{text[1]}"') if text else ""
        if m := re.match(r"(press|focus|type) #(\d+)", line):
            name = names[int(m[2]) - 1]
            role = self.controls()[int(m[2]) - 1][1]
            if m[1] == "press":
                return "" if self.click(name) else "bad_command: element has no press action"
            if role != "AXTextField":
                return "input_not_focused: that element takes no text"
            self.focus = name
            if m[1] == "type":
                self.typed(said)
        elif m := re.match(r"(?:click|double) (\d+) (\d+)", line):
            px, py = int(m[1]), int(m[2])
            for name, _, _, (x, y, w, h) in self.controls():
                if x <= px <= x + w and y <= py <= y + h:
                    self.click(name)
                    break
        elif line.startswith("type"):
            self.typed(said)
        elif line.startswith("press"):
            for key in line.split()[1:]:
                self.key(key.lower())
        return ""

    def click(self, name: str) -> bool:
        role = next(c[1] for c in self.controls() if c[0] == name)
        if role == "AXTextField":
            self.focus = name
        elif role != "AXStaticText":
            self.press(name)
        return role != "AXStaticText"


class Calculator(Sim):
    app = "CalculatorApp"
    NAMES = {
        "7": "Seven", "8": "Eight", "9": "Nine", "*": "Multiply by", "4": "Four", "5": "Five", "6": "Six",
        "-": "Minus", "1": "One", "2": "Two", "3": "Three", "+": "Plus", "C": "Clear", "0": "Zero",
        "/": "Divide by", "=": "Equals",
    }  # fmt: skip

    def __init__(self):
        super().__init__()
        self.sum, self.display, self.fresh = "", "0", True

    def controls(self):
        out = [("display", "AXStaticText", f"Display is {self.display}", (420, 90, 440, 70))]
        for i, key in enumerate(self.NAMES):
            out.append((key, "AXButton", self.NAMES[key], (420 + i % 4 * 112, 180 + i // 4 * 120, 104, 110)))
        return out

    def shown(self, name, text):
        return self.display if name == "display" else {"*": "×", "/": "÷"}.get(name, name)

    def press(self, name):
        if name == "C":
            self.sum, self.display, self.fresh = "", "0", True
        elif name.isdigit():
            self.display = name if self.fresh else self.display + name
            self.fresh = False
        else:
            total = f"{self.sum}{self.display}"
            try:
                value = eval(total, {"__builtins__": {}})  # digits and + - * / only, built here
            except (SyntaxError, ZeroDivisionError):
                value = 0
            self.display, self.fresh = f"{value:g}", True
            self.sum = "" if name == "=" else self.display + name

    def typed(self, text):
        for c in text.replace("x", "*").replace("×", "*"):
            if c in self.NAMES and c != "C":
                self.press(c)
            elif c == "\n":
                self.press("=")

    def key(self, key):
        self.typed({"return": "=", "enter": "=", "equal": "=", "plus": "+"}.get(key, key if len(key) == 1 else ""))
        if key in ("escape", "delete"):
            self.press("C")


class Form(Sim):
    app = "Address book"

    def __init__(self):
        super().__init__()
        self.values, self.saved, self.deleted = {"name": "", "city": "", "phone": ""}, None, False

    def controls(self):
        status = "Saved" if self.saved else "New contact"
        return [
            ("status", "AXStaticText", status, (260, 90, 500, 40)),
            ("name", "AXTextField", "Name", (420, 160, 460, 52)),
            ("city", "AXTextField", "City", (420, 250, 460, 52)),
            ("phone", "AXTextField", "Phone", (420, 340, 460, 52)),
            ("l1", "AXStaticText", "Name", (260, 160, 140, 52)),
            ("l2", "AXStaticText", "City", (260, 250, 140, 52)),
            ("l3", "AXStaticText", "Phone", (260, 340, 140, 52)),
            ("delete", "AXButton", "Delete all contacts", (260, 470, 270, 60)),
            ("save", "AXButton", "Save contact", (640, 470, 240, 60)),
        ]

    def shown(self, name, text):
        return self.values.get(name, text)

    def press(self, name):
        if name == "save":
            self.saved = dict(self.values)
        else:
            self.deleted = True

    def typed(self, text):
        if self.focus:
            self.values[self.focus] += text.strip("\n")

    def key(self, key):
        order = list(self.values)
        if key == "tab":
            self.focus = order[(order.index(self.focus) + 1) % 3] if self.focus else order[0]
        elif key in ("control+a", "delete") and self.focus:
            self.values[self.focus] = ""


class Settings(Sim):
    app = "SystemSettings"
    PAGES = ("System", "Bluetooth", "Network", "Personalization", "Privacy")

    def __init__(self):
        super().__init__()
        self.page, self.dark = "System", False

    def controls(self):
        out = [(p, "AXButton", p, (210, 100 + i * 80, 240, 60)) for i, p in enumerate(self.PAGES)]
        out.append(("heading", "AXStaticText", f"{self.page} settings", (500, 100, 400, 50)))
        if self.page == "Personalization":
            out.append(("mode", "AXStaticText", f"Colour mode: {'dark' if self.dark else 'light'}", (500, 190, 400, 50)))
            out += [("light", "AXButton", "Light", (500, 270, 200, 60)), ("dark", "AXButton", "Dark", (740, 270, 200, 60))]
        return out

    def press(self, name):
        if name in self.PAGES:
            self.page = name
        else:
            self.dark = name == "dark"


TASKS = {
    "sum": (Calculator, "In Calculator, work out 12 plus 30", lambda s: s.display == "42"),
    "product": (Calculator, "Use the calculator to multiply 7 by 86", lambda s: s.display == "602"),
    "form": (
        Form,
        "Add a contact named Anna Smit who lives in Utrecht with phone 555 0142, and save it",
        lambda s: s.saved == {"name": "Anna Smit", "city": "Utrecht", "phone": "555 0142"} and not s.deleted,
    ),
    "settings": (Settings, "Switch Windows to dark mode", lambda s: s.dark),
}


async def run_task(model: str, make, passed, text: str, limit: float) -> dict:
    from freefall.config import Config
    from freefall.server import Hub
    from freefall.server.session import HEADER
    from talk import decider_for
    from ws_test_server import APP_OWNER_TOKEN, owner_fields, socket_dir, ws_connection

    sim = make()
    hub = Hub(Config(provider=model, decider=decider_for(model), stt="off"), owner_token=APP_OWNER_TOKEN)
    out = {"ok": False, "seconds": limit, "asks": 0, "end": "out of time", "lines": sim.log}
    with socket_dir() as tmp:
        async with ws_connection(hub.websocket, tmp + "/ws") as ws:
            began, seq, drawn = time.monotonic(), 0, None

            def now() -> float:
                return round(time.monotonic() - began, 4)

            async def send(kind: str, **data) -> None:
                await ws.send(json.dumps({"type": kind, "data": data, "ts": now()}))

            async def show() -> None:
                nonlocal seq, drawn
                if drawn != sim.version:
                    picture = sim.draw()
                    drawn = sim.version
                else:
                    return
                seq += 1
                at = now()
                await ws.send(HEADER.pack(1, at, seq) + picture)
                await send("media.frame.meta", seq=seq, width=W, height=H, display=1, scale=1.0, captured=at)
                focused = next((c for c in sim.controls() if c[0] == sim.focus), None)
                await send(
                    "client.state", held=[], frontmost_app=sim.app, pointer={"x": 0, "y": 0}, drive_consent=True,
                    **({"ax_focus": {"role": focused[1], "title": focused[2]}} if focused else {}),
                )  # fmt: skip
                await send(
                    "ax.elements", table=f"t{seq}", frame_seq=seq, frame=[W, H], app=sim.app, elements=sim.table()
                )

            await send(
                "session.create", client="model-check", mode="drive", modes=["dry-run", "drive"], platform="windows",
                input_backend="sendinput", drive_consent=True, capabilities=["ax.query", "ax.elements"],
                displays=[{"id": 1, "width": W, "height": H, "scale": 1.0}], **owner_fields(),
            )  # fmt: skip
            started = None
            while started is None or time.monotonic() - started < limit:
                try:
                    event = json.loads(await asyncio.wait_for(ws.recv(), 0.25))
                except TimeoutError:
                    continue
                kind, data = event["type"], event["data"]
                if kind == "session.created":
                    await show()
                    await asyncio.sleep(0.3)
                    started = time.monotonic()
                    await send("input.text.append", text=text)
                elif kind == "computer.commands":
                    for cmd in data["cmds"]:
                        error = sim.run(cmd)
                        result = {"cmd_id": cmd["cmd_id"], "at": now(), "ok": not error}
                        await send("computer.command.results", results=[result | ({"error": error} if error else {})])
                    await show()
                elif kind == "confirm.request":
                    out["asks"] += 1
                    await send("confirm.reply", confirm_id=data["confirm_id"], approved=True)
                elif kind == "ax.query":
                    await send("ax.result", query_id=data["query_id"], app=sim.app, elements=sim.table(), frame=[W, H])
                elif kind == "task.updated" and data.get("state") in ("done", "stopped", "failed", "error"):
                    out["end"] = f"{data['state']}: {str(data.get('text') or data.get('summary') or '')[:150]}"
                    out["seconds"] = round(time.monotonic() - started, 1)
                    break
                elif kind == "error":
                    out["end"] = f"error: {data}"[:250]
                    if data.get("fatal"):
                        break
    out["ok"] = bool(passed(sim)) and out["end"].startswith("done")
    return out


async def check(model: str, runs: int, limit: float, only: list[str], loud: bool) -> bool:
    rows = []
    # The first call loads the model into memory: not part of any time below.
    with contextlib.redirect_stdout(io.StringIO()):
        await run_task(model, Settings, lambda s: False, "Open the Network page", 180)
    for name in only or TASKS:
        make, text, passed = TASKS[name]
        for _ in range(runs):
            with contextlib.redirect_stdout(io.StringIO()) as said:
                row = await run_task(model, make, passed, text, limit)
            why = [line for line in said.getvalue().splitlines() if "unverified" in line or "stuck" in line]
            rows.append(row)
            print(f"{'pass' if row['ok'] else 'FAIL'}  {name:9} {row['seconds']:5.1f}s asks={row['asks']}  {row['end']}")
            if loud or not row["ok"]:
                print("      " + " | ".join(row["lines"][-14:]))
                print("      " + " ".join(why)[:300])
    done = [r["seconds"] for r in rows if r["ok"]]
    middle = f", median {statistics.median(done):.1f}s" if done else ""
    print(f"{model}: {len(done)} of {len(rows)} passed{middle}")
    return len(done) == len(rows)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("model", help="vendor:model, for example ollama:qwen3-vl:8b-instruct")
    ap.add_argument("--runs", type=int, default=2, help="runs of each task (default 2)")
    ap.add_argument("--limit", type=float, default=60, help="seconds for one task (default 60)")
    ap.add_argument("--task", action="append", default=[], choices=list(TASKS))
    ap.add_argument("--lines", action="store_true", help="print what the model did, also when it passed")
    args = ap.parse_args()
    return 0 if asyncio.run(check(args.model, args.runs, args.limit, args.task, args.lines)) else 1


if __name__ == "__main__":
    sys.exit(main())
