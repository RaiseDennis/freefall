"""Drive mode on this computer's own desktop: a web browser on every monitor,
a plain desktop app, and opening an app by name.

Starts the real brain with a scripted model (no key, nothing leaves the
computer), opens a local test page in Edge with a throwaway profile, and runs
freefall-windows in Drive: real mouse, real keyboard. The page reports what it
received. Do not touch the mouse or keyboard for the minute it takes.

    .venv\\Scripts\\python clients\\windows\\scripts\\e2e_drive.py [path to freefall-windows.exe]
"""

import ctypes
import http.server
import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CLIENT = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "clients/target/debug/freefall-windows.exe"
EDGE = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe"
TITLE = "Freefall asks before it does this"
PAGE = b"""<!doctype html><title>Freefall drive test</title>
<style>body{font:20px sans-serif;margin:40px}input,button{font:20px sans-serif;display:block;margin:30px 0;padding:12px;width:380px}</style>
<input id=q placeholder=Search><input id=p type=password placeholder=Password><button id=b>Show results</button>
<script>
const send=(kind,x)=>fetch('/event',{method:'POST',body:JSON.stringify({kind,...x})});
const at=e=>{const r=e.getBoundingClientRect(),d=devicePixelRatio,edge=(outerWidth-innerWidth)/2;
 return [(screenX+edge+r.x+r.width/2)*d,(screenY+outerHeight-innerHeight-edge+r.y+r.height/2)*d]};
b.onclick=e=>send('click',{trusted:e.isTrusted,text:q.value});
q.onkeydown=e=>{if(e.key=='Enter')send('enter',{trusted:e.isTrusted,text:q.value})};
p.oninput=()=>send('password',{length:p.value.length});
setTimeout(()=>send('ready',{q:at(q),p:at(p),b:at(b)}),1500);
</script>"""

events: list[dict] = []
dialogs: list[str] = []
approve: tuple[str, ...] = ()  # the questions answered with OK, by a part of their text


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(PAGE if self.path == "/" else b"")

    def do_POST(self):
        events.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args):
        pass


def wait_for(kind: str, seconds: float) -> dict | None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        for e in events:
            if e["kind"] == kind:
                return e
        time.sleep(0.05)
    return None


def answer_dialogs(stop: threading.Event) -> None:
    """Answer Freefall's own confirmation dialog: OK only for the
    questions the test expects (`approve`), Cancel for anything else."""
    user32 = ctypes.windll.user32
    user32.FindWindowW.restype = ctypes.c_void_p
    user32.GetDlgItemTextW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p, ctypes.c_int]
    user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    while not stop.wait(0.2):
        if h := user32.FindWindowW(None, TITLE):
            text = ctypes.create_unicode_buffer(2048)
            user32.GetDlgItemTextW(h, 0xFFFF, text, 2048)
            yes = any(part in text.value for part in approve)
            dialogs.append(("OK: " if yes else "Cancel: ") + text.value)
            user32.PostMessageW(h, 0x0111, 1 if yes else 2, 0)
            time.sleep(0.5)


def drive(script: str, home: str, seconds: int = 25) -> str:
    """One Drive run of the real client against the real brain with `script`."""
    script_file = Path(home) / "script.txt"
    script_file.write_text(script, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.upper().endswith("_API_KEY")}
    env |= {"FREEFALL_FAKE_SCRIPT_FILE": str(script_file), "USERPROFILE": home}
    env["FREEFALL_OWNER_TOKEN"] = secrets.token_hex(32)
    brain = subprocess.Popen(
        [sys.executable, __file__, "--test-brain", home],
        env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )  # fmt: skip
    try:
        url = f"ws://127.0.0.1:{brain.stdout.readline().split()[1]}/v1/session"
        run = subprocess.run(
            [str(CLIENT), "--brain", url, "--mode", "drive", "--allow-drive", "--yes", "--seconds", str(seconds),
             "--text", "carry out the drive test"],
            env=env | {"FREEFALL_OWNER_BRAIN": url}, capture_output=True, encoding="utf-8", errors="replace",
            timeout=seconds + 30,
        )  # fmt: skip
        return f"exit {run.returncode}\n{run.stdout}{run.stderr}"
    finally:
        brain.stdin.close()
        brain.wait(timeout=10)


def edge_in_front(x: float, y: float) -> bool:
    """Edge is in front and is what a click at the point reaches."""
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32

    class Point(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    user32.WindowFromPoint.argtypes, user32.WindowFromPoint.restype = [Point], ctypes.c_void_p
    user32.GetForegroundWindow.restype = kernel32.OpenProcess.restype = ctypes.c_void_p
    for window in (user32.WindowFromPoint(Point(int(x), int(y))), user32.GetForegroundWindow()):
        pid, size, path = ctypes.c_ulong(), ctypes.c_ulong(1024), ctypes.create_unicode_buffer(1024)
        user32.GetWindowThreadProcessId(ctypes.c_void_p(window), ctypes.byref(pid))
        process = ctypes.c_void_p(kernel32.OpenProcess(0x1000, False, pid))
        kernel32.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size))
        kernel32.CloseHandle(process)
        if not path.value.lower().endswith("\\msedge.exe"):
            return False
    return True


def test_brain(home: str) -> None:
    """fake_brain.py, with scripted models allowed to act in Drive. The brain
    itself refuses that (Session.scripted_ok): a script clicks without looking
    at the screen. Here the script is this test's and so is the page; the rule
    is lifted in this process only."""
    import argparse
    import asyncio
    import logging

    sys.path.insert(0, str(ROOT / "clients/scripts"))
    import fake_brain
    from freefall.server.session import Session

    logging.getLogger("websockets").setLevel(logging.CRITICAL)  # the client's port probe
    Session.scripted_ok = lambda self, mode, provider=None: True
    asyncio.run(fake_brain.main(argparse.Namespace(provider="fake:scripted", data_dir=home)))


def monitors() -> list[tuple[int, int, int, int]]:
    """x, y, width, height of every monitor, the primary first."""
    found = []
    proc = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_long * 4), ctypes.c_ssize_t)
    ctypes.windll.user32.EnumDisplayMonitors(None, None, proc(lambda m, dc, r, _: found.append(tuple(r.contents)) or 1), 0)
    return sorted(((x, y, r - x, b - y) for x, y, r, b in found), key=lambda m: m[:2] != (0, 0))


def running(exe: str) -> set[str]:
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {exe}", "/FO", "CSV", "/NH"], capture_output=True, text=True)
    return {line.split('","')[1] for line in out.stdout.splitlines() if line.startswith('"')}


def main() -> int:
    global approve
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    stop = threading.Event()
    threading.Thread(target=answer_dialogs, args=(stop,), daemon=True).start()
    failed = 0

    def check(name: str, ok: bool, detail: object) -> None:
        nonlocal failed
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else f"\n{detail}\nevents: {events}\ndialogs: {dialogs}"))

    def browser_checks(home: str, number: int, monitor: tuple[int, int, int, int]) -> None:
        global approve
        left, top, width, height = monitor
        scale = max(width, height) / min(1920, max(width, height))
        events.clear()
        dialogs.clear()
        approve = ()
        browser = subprocess.Popen(
            [str(EDGE), f"--app=http://127.0.0.1:{server.server_port}/", f"--user-data-dir={home}\\edge{number}",
             "--no-first-run", "--inprivate", "--disable-sync", "--window-size=900,650",
             f"--window-position={left + 150},{top + 120}"]
        )  # fmt: skip
        try:
            ready = wait_for("ready", 20)
            if not ready or not all(edge_in_front(*ready[k]) for k in "qpb"):
                check(f"monitor {number}: the test page is in front (no input was sent)", False, ready)
                return
            q, p, b = ([round((ready[k][0] - left) / scale), round((ready[k][1] - top) / scale)] for k in "qpb")
            out = drive(
                f'click {q[0]} {q[1]}\ntype "hello from drive"\nclick {b[0]} {b[1]}\ndone "typed and clicked"\n', home
            )
            got = wait_for("click", 3)
            ok = bool(got and got["trusted"] and got["text"] == "hello from drive")
            check(f"monitor {number} ({width}x{height}): types into a web page and clicks a button", ok, out)
            check(f"monitor {number}: ordinary clicks and typing ask nothing", not dialogs, out)
            if number > 1:
                return
            # A password field's name is never read, so the click on it asks too.
            approve = (f"click {p[0]} {p[1]}",)
            out = drive(f'click {p[0]} {p[1]}\ntype "abc"\ndone "typed"\n', home)
            asked = any("is a password field" in d for d in dialogs)
            check("a password field asks first, and Cancel types nothing", asked and not wait_for("password", 1), out)
            approve += ("is a password field",)
            out = drive(f'click {p[0]} {p[1]}\ntype "abc"\ndone "typed"\n', home)
            check("a password field is typed after OK", bool(wait_for("password", 2)), out)
        finally:
            subprocess.run(["taskkill", "/PID", str(browser.pid), "/T", "/F"], capture_output=True)

    def desktop_checks(home: str) -> None:
        global approve
        approve = ()
        dialogs.clear()
        # A plain Windows program: a Name field, a Password field and a button.
        fixture = subprocess.Popen([str(CLIENT.with_name("freefall-fixture.exe"))], stdout=subprocess.PIPE, text=True)
        pid = int(fixture.stdout.readline().split("=")[1])
        said: list[str] = []
        threading.Thread(target=lambda: said.extend(fixture.stdout), daemon=True).start()
        try:
            user32 = ctypes.windll.user32
            user32.FindWindowExW.restype = user32.GetDlgItem.restype = ctypes.c_void_p
            window = owner = None
            while window := user32.FindWindowExW(None, ctypes.c_void_p(window), None, None):
                owner = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(ctypes.c_void_p(window), ctypes.byref(owner))
                if owner.value == pid and user32.IsWindowVisible(ctypes.c_void_p(window)):
                    break
            user32.SetForegroundWindow(ctypes.c_void_p(window))
            time.sleep(0.5)
            if user32.GetForegroundWindow() != ctypes.c_int(window or 0).value:
                check("the desktop test app is in front (no input was sent)", False, window)
                return
            width, height = monitors()[0][2:]
            scale = max(width, height) / min(1920, max(width, height))
            spots = []
            for control in (1, 3):
                rect = (ctypes.c_long * 4)()
                user32.GetWindowRect(ctypes.c_void_p(user32.GetDlgItem(ctypes.c_void_p(window), control)), rect)
                spots.append((round((rect[0] + rect[2]) / 2 / scale), round((rect[1] + rect[3]) / 2 / scale)))
            (nx, ny), (bx, by) = spots
            out = drive(f'click {nx} {ny}\ntype "desktop app"\nclick {bx} {by}\ndone "typed and pressed"\n', home)
            time.sleep(0.5)
            check("a desktop app: types into a field and presses a button", "pressed name=desktop app\n" in said, (out, said))
        finally:
            fixture.kill()
        before = running("CalculatorApp.exe")
        out = drive('open "Calculator"\ndone "opened"\n', home)
        opened = running("CalculatorApp.exe") - before
        check("opens an app by name", bool(opened or before) and "ok=false" not in out, out)
        for pid in opened:
            subprocess.run(["taskkill", "/PID", pid, "/F"], capture_output=True)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home:
        try:
            for number, monitor in enumerate(monitors(), 1):
                browser_checks(home, number, monitor)
            desktop_checks(home)
        finally:
            stop.set()
            server.shutdown()
    return 1 if failed else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--test-brain"]:
        test_brain(sys.argv[2])
    else:
        sys.exit(main())
