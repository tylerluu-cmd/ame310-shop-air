"""End-to-end harness: run a Streamlit script in a real headless Chrome and drive it with Playwright.

Usage (tests/ has no __init__.py files: put the app folder on sys.path first)
    sys.path.insert(0, str(APP_DIR))
    from tests.e2e.harness import StreamlitApp
    with StreamlitApp("app.py", query="hz=8") as app:
        app.wait_for_component("svg.scene")
        app.text("#tank-p")                            # CSS locators pierce the component's open shadow root
        app.scene("#comp").click()
        app.screenshot("shots/main.png")
        assert not app.errors                          # browser console errors and uncaught page errors

The server runs with the project venv's Python, cwd = the app folder, on a free port, with its output
written to a log file (an undrained pipe can block the server). The whole process tree is killed on exit,
also when the test fails. latency_ms > 0 puts a relay in front of the server that delays every chunk by that
much in each direction (HTTP and the websocket alike), to approximate a deployed app.
"""
import asyncio
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

APP_DIR = Path(__file__).resolve().parents[2]
PYTHON = APP_DIR / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")

# data-testid of the v2 component root: "Isolated" with isolate_styles=True (shadow DOM), else "Regular"
COMPONENT = '[data-testid="stBidiComponentIsolated"], [data-testid="stBidiComponentRegular"]'


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def kill_tree(proc: subprocess.Popen) -> None:
    """Kill a process and all its children (streamlit spawns none today, but be sure)."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    else:
        proc.kill()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


def stray_processes() -> list[str]:
    """Command lines of leftover `streamlit run` servers and headless Chrome processes (Windows)."""
    if os.name != "nt":
        return []
    ps = ("Get-CimInstance Win32_Process | Where-Object { "
          "($_.Name -eq 'python.exe' -and $_.CommandLine -match '-m streamlit run') -or "
          "($_.Name -eq 'chrome.exe' -and $_.CommandLine -match '--headless') } | "
          "ForEach-Object { $_.ProcessId.ToString() + ' ' + $_.Name }")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if line.strip()]


class DelayProxy:
    """TCP relay on a free port that forwards to `target_port` after `delay_s` in each direction, keeping
    byte order. Runs its own asyncio loop in a daemon thread."""

    def __init__(self, target_port, delay_s):
        self.target_port, self.delay = target_port, delay_s
        self.port = free_port()
        self.loop = asyncio.new_event_loop()
        ready = threading.Event()
        threading.Thread(target=self._serve, args=(ready,), daemon=True).start()
        ready.wait(10)

    def _serve(self, ready):
        asyncio.set_event_loop(self.loop)
        self.server = self.loop.run_until_complete(asyncio.start_server(self._client, "127.0.0.1", self.port))
        ready.set()
        self.loop.run_forever()
        # stopped by close(): cancel the open connections, then release the loop
        self.server.close()
        pending = asyncio.all_tasks(self.loop)
        for task in pending:
            task.cancel()
        self.loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
        self.loop.close()

    async def _client(self, reader, writer):
        try:
            up_reader, up_writer = await asyncio.open_connection("127.0.0.1", self.target_port)
        except OSError:
            writer.close()
            return
        await asyncio.gather(self._pipe(reader, up_writer), self._pipe(up_reader, writer),
                             return_exceptions=True)

    async def _pipe(self, reader, writer):
        queue = asyncio.Queue()

        async def receive():
            while chunk := await reader.read(65536):
                queue.put_nowait((self.loop.time() + self.delay, chunk))
            queue.put_nowait((0.0, b""))

        async def send():
            while True:
                due, chunk = await queue.get()
                if not chunk:
                    writer.close()
                    return
                await asyncio.sleep(max(0.0, due - self.loop.time()))
                writer.write(chunk)
                await writer.drain()

        await asyncio.gather(receive(), send(), return_exceptions=True)

    def close(self):
        self.loop.call_soon_threadsafe(self.loop.stop)


class StreamlitApp:
    """Context manager: Streamlit server + headless Chrome page pointed at it.

    script      path relative to the app folder (or absolute)
    query       query string without '?', e.g. "hz=8&mission=1"
    args        extra streamlit CLI options, e.g. ["--theme.base", "light"]
    viewport    browser window size
    headless    False to watch the browser
    latency_ms  one-way delay added between browser and server (0 = direct)
    """

    def __init__(self, script, query="", args=(), viewport=(1440, 900), headless=True, timeout=60,
                 latency_ms=0):
        self.script, self.query, self.args = str(script), query, list(args)
        self.viewport, self.headless, self.timeout = viewport, headless, timeout
        self.port = free_port()
        self.latency_ms, self.proxy = latency_ms, None
        self.url = None                                   # set in start(): direct or through the relay
        self.errors: list[str] = []
        self.console: list[str] = []
        self.proc = self._pw = self.browser = self.page = None
        self.log_path = Path(tempfile.gettempdir()) / f"streamlit-e2e-{self.port}.log"

    # ------------------------------------------------------------------ lifecycle
    def __enter__(self):
        try:
            self.start()
        except BaseException:
            self.stop()
            raise
        return self

    def __exit__(self, *exc):
        self.stop()

    def start(self):
        cmd = [str(PYTHON), "-m", "streamlit", "run", self.script, "--server.headless", "true",
               "--server.port", str(self.port), "--browser.gatherUsageStats", "false", *self.args]
        self._log = open(self.log_path, "w", encoding="utf-8")
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        self.proc = subprocess.Popen(cmd, cwd=APP_DIR, stdout=self._log, stderr=subprocess.STDOUT,
                                     creationflags=flags)
        self._wait_healthy()
        if self.latency_ms > 0:
            self.proxy = DelayProxy(self.port, self.latency_ms / 1000)
        port = self.proxy.port if self.proxy else self.port
        self.url = f"http://localhost:{port}/" + (f"?{self.query}" if self.query else "")
        self._pw = sync_playwright().start()
        self.browser = self._pw.chromium.launch(channel="chrome", headless=self.headless)
        self.page = self.browser.new_page(viewport={"width": self.viewport[0], "height": self.viewport[1]})
        self.page.on("console", self._on_console)
        self.page.on("pageerror", lambda e: self.errors.append(f"pageerror: {e}"))
        self.page.goto(self.url)
        self.page.wait_for_selector('[data-testid="stApp"]', timeout=self.timeout * 1000)
        self.wait_idle()

    def stop(self):
        for close in (lambda: self.browser and self.browser.close(), lambda: self._pw and self._pw.stop()):
            try:
                close()
            except Exception:
                pass
        if self.proc:
            kill_tree(self.proc)
        if self.proxy:
            self.proxy.close()
        if getattr(self, "_log", None):
            self._log.close()

    def _wait_healthy(self):
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"streamlit exited early; log:\n{self.server_log()}")
            try:
                with urllib.request.urlopen(f"http://localhost:{self.port}/_stcore/health", timeout=2) as r:
                    if r.read().strip() == b"ok":
                        return
            except OSError:
                pass
            time.sleep(0.25)
        raise TimeoutError(f"streamlit not healthy after {self.timeout}s; log:\n{self.server_log()}")

    def _on_console(self, msg):
        self.console.append(f"{msg.type}: {msg.text}")
        if msg.type == "error":
            self.errors.append(f"console: {msg.text}")

    # ------------------------------------------------------------------ helpers
    def server_log(self) -> str:
        try:
            return self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def wait_idle(self, timeout=None):
        """Wait until no script run is in progress (the status widget disappears). With a run_every fragment
        the app is never idle for long, so this only waits for the first full run."""
        self.page.wait_for_function(
            "() => !document.querySelector('[data-testid=\"stStatusWidget\"]')",
            timeout=(timeout or self.timeout) * 1000)

    def component(self, index=0):
        """Locator for the index-th v2 component root (its shadow root holds the component's DOM)."""
        return self.page.locator(COMPONENT).nth(index)

    def wait_for_component(self, selector="svg", index=0, timeout=None):
        """Wait until the component's JS has rendered `selector` inside it."""
        loc = self.scene(selector, index)
        loc.wait_for(state="attached", timeout=(timeout or self.timeout) * 1000)
        return loc

    def scene(self, selector, index=0):
        """Locator for an element inside a component. Playwright CSS selectors pierce open shadow roots
        (XPath does not), so this works for isolate_styles=True and False alike."""
        return self.component(index).locator(selector)

    def text(self, selector, index=0) -> str:
        """Text of a component element. Use this, not inner_text(), for SVG nodes (not HTMLElements)."""
        return self.scene(selector, index).first.text_content()

    def eval_scene(self, selector, js, arg=None, index=0):
        """Evaluate `js` (a function of the element, e.g. "el => el.dataset.mountId") on a component element."""
        return self.scene(selector, index).first.evaluate(js, arg)

    def screenshot(self, path, full_page=False):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.page.screenshot(path=str(path), full_page=full_page)
        return path

    def svg_point_to_page(self, svg_selector, x, y, index=0):
        """Page coordinates (for page.mouse) of the point (x, y) in an SVG's user units."""
        return self.eval_scene(svg_selector, """(svg, p) => {
            const pt = svg.createSVGPoint(); pt.x = p[0]; pt.y = p[1];
            const q = pt.matrixTransform(svg.getScreenCTM()); return [q.x, q.y]; }""", [x, y], index)


if __name__ == "__main__":
    # smoke test: python tests/e2e/harness.py <script>
    with StreamlitApp(sys.argv[1] if len(sys.argv) > 1 else "app.py") as app:
        print("up at", app.url, "errors:", app.errors)
