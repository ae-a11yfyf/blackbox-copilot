"""Blackbox Co-Pilot desktop launcher: native Windows window, no terminal.

Normal start (double-click on BlackboxCoPilot.exe, or `python desktop_launcher.py`):
  1. pick a free local port (8501 if available);
  2. start the Streamlit server as a background child process (headless, 127.0.0.1);
  3. show a native pywebview window ("Blackbox Co-Pilot", 1400x900) with a loading
     screen, then the app as soon as /_stcore/health answers;
  4. when the window is closed, stop the server process.

Packaged with PyInstaller there is no Python interpreter to run `python -m
streamlit`, so the executable relaunches itself with `--streamlit-server`. The
server watches the window's process and exits on its own if that process
disappears abruptly (crash, Task Manager), so no orphan stays behind.

Other modes:
  --self-test   no window: start the server, check it answers, run a demo
                analysis, stop everything; exit code 0 when everything works.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Optional

from core import paths

APP_TITLE = "Blackbox Co-Pilot"
WINDOW_SIZE = (1400, 900)
MIN_WINDOW_SIZE = (1000, 680)
PREFERRED_PORT = 8501
HOST = "127.0.0.1"
STARTUP_TIMEOUT_S = 180.0  # first launch of the packaged .exe unpacks ~300 MB
STOP_TIMEOUT_S = 8.0
SERVER_FLAG = "--streamlit-server"
SELF_TEST_FLAG = "--self-test"
LOG_NAME = "blackbox_copilot.log"  # window process
SERVER_LOG_NAME = "blackbox_copilot_server.log"  # server process: separate file, concurrent appends would clash
WEBVIEW2_URL = "https://developer.microsoft.com/microsoft-edge/webview2/"
CREATE_NO_WINDOW = 0x08000000

logger = logging.getLogger("blackbox_copilot.desktop")

LOADING_HTML = """<!doctype html><html><head><meta charset="utf-8"><style>
body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;flex-direction:column;
background:#0b0f14;color:#e6edf3;font-family:'Segoe UI',system-ui,sans-serif}
h1{font-size:2.2rem;margin:0 0 .4rem;letter-spacing:-.02em}h1 span{color:#22d3a6}
p{color:#93a1b0;margin:.2rem 0}.spin{width:34px;height:34px;margin:26px;border:3px solid #243041;
border-top-color:#22d3a6;border-radius:50%;animation:s 0.9s linear infinite}@keyframes s{to{transform:rotate(360deg)}}
</style></head><body><h1>Blackbox <span>Co-Pilot</span></h1><div class="spin"></div>
<p>Démarrage du moteur d'analyse…</p><p style="font-size:.85rem">Le premier lancement peut prendre jusqu'à une minute.</p>
</body></html>"""

ERROR_HTML = """<!doctype html><html><head><meta charset="utf-8"><style>
body{margin:0;padding:48px;background:#0b0f14;color:#e6edf3;font-family:'Segoe UI',system-ui,sans-serif}
h1{color:#dc3c3d}code{background:#141a22;padding:2px 6px;border-radius:4px}p{color:#93a1b0;line-height:1.5}
</style></head><body><h1>Impossible de démarrer Blackbox Co-Pilot</h1><p>{message}</p>
<p>Détails techniques : <code>{log}</code></p><p>Fermez cette fenêtre puis relancez l'application.</p></body></html>"""


# --------------------------------------------------------------------------- utilities

def configure_logging(name: str = LOG_NAME) -> Path:
    log_dir = paths.user_data_dir()
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / name
    logging.basicConfig(filename=log_path, level=logging.INFO, encoding="utf-8",
                        format="%(asctime)s %(process)d %(levelname)s %(name)s: %(message)s")
    return log_path


def configure_server_logging() -> None:
    """The window process redirects this process's stderr to the server log: log through it, since
    a second handle on the same file would overwrite lines (concurrent appends on Windows)."""
    if sys.stderr is None:  # started by hand without redirection (no console in the packaged .exe)
        configure_logging(SERVER_LOG_NAME)
        return
    logging.basicConfig(stream=sys.stderr, level=logging.INFO,
                        format="%(asctime)s %(process)d %(levelname)s %(name)s: %(message)s")


def free_port(preferred: int = PREFERRED_PORT) -> int:
    """`preferred` when free (stable URL), otherwise any free port chosen by the OS."""
    for candidate in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((HOST, candidate))
                return int(sock.getsockname()[1])
            except OSError:
                continue
    raise RuntimeError("Aucun port local disponible.")


def streamlit_argv(port: int) -> list[str]:
    app = paths.resource_dir() / "app.py"
    return [
        "streamlit", "run", str(app),
        f"--server.port={port}", f"--server.address={HOST}", "--server.headless=true",
        "--server.fileWatcherType=none", "--server.runOnSave=false",
        "--global.developmentMode=false", "--browser.gatherUsageStats=false",
        "--client.toolbarMode=minimal",  # no "Deploy" button in a desktop app
    ]


def server_command(port: int) -> list[str]:
    """Command that starts the server child: the .exe itself once packaged."""
    me = [sys.executable] if paths.is_frozen() else [sys.executable, str(Path(__file__).resolve())]
    return [*me, SERVER_FLAG, str(port), str(os.getpid())]


def health_ok(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://{HOST}:{port}/_stcore/health", timeout=2) as response:
            return response.status == 200 and response.read().strip() == b"ok"
    except OSError:
        return False


# --------------------------------------------------------------------------- server child process

def _exit_when_parent_dies(parent_pid: int) -> None:
    """Daemon thread: the server must never outlive the window's process."""
    if os.name == "nt":
        import ctypes
        synchronize, infinite = 0x00100000, 0xFFFFFFFF
        handle = ctypes.windll.kernel32.OpenProcess(synchronize, False, parent_pid)
        if not handle:
            os._exit(0)  # parent already gone
        ctypes.windll.kernel32.WaitForSingleObject(handle, infinite)
        os._exit(0)
    while True:  # POSIX fallback
        if os.getppid() != parent_pid:
            os._exit(0)
        time.sleep(1.0)


def run_streamlit_server(port: int, parent_pid: int) -> None:
    os.chdir(paths.resource_dir())  # .streamlit/config.toml (theme, limits) is read from the working dir
    threading.Thread(target=_exit_when_parent_dies, args=(parent_pid,), daemon=True).start()
    from streamlit.web import cli as stcli
    sys.argv = streamlit_argv(port)
    logger.info("Streamlit server starting on port %s (parent %s)", port, parent_pid)
    sys.exit(stcli.main())


# --------------------------------------------------------------------------- window process

def start_server(port: int, log_path: Path) -> subprocess.Popen:
    flags = CREATE_NO_WINDOW if os.name == "nt" else 0
    server_log = log_path.with_name(SERVER_LOG_NAME)
    log_file = open(server_log, "a", encoding="utf-8")  # noqa: SIM115 - Streamlit's own output, child-owned
    logger.info("Starting server: %s", server_command(port))
    return subprocess.Popen(server_command(port), cwd=paths.resource_dir(), stdout=log_file, stderr=log_file,
                            stdin=subprocess.DEVNULL, creationflags=flags)


def wait_until_ready(port: int, process: subprocess.Popen, timeout: float = STARTUP_TIMEOUT_S) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Le serveur d'analyse s'est arrêté (code {process.returncode}).")
        if health_ok(port):
            return
        time.sleep(0.3)
    raise TimeoutError(f"Le serveur d'analyse n'a pas répondu en {timeout:.0f} s.")


def stop_server(process: Optional[subprocess.Popen]) -> None:
    if process is None or process.poll() is not None:
        return
    logger.info("Stopping server process %s", process.pid)
    process.terminate()
    try:
        process.wait(timeout=STOP_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=STOP_TIMEOUT_S)


def _message_box(text: str, title: str = APP_TITLE, flags: int = 0x40) -> int:
    if os.name != "nt":
        return 0
    import ctypes
    return int(ctypes.windll.user32.MessageBoxW(None, text, title, flags))


def _browser_fallback(port: int, error: Exception) -> None:
    """No native window available (WebView2 runtime missing): offer the default browser."""
    logger.exception("Native window unavailable: %s", error)
    yes = 6
    answer = _message_box(
        "La fenêtre intégrée n'a pas pu s'ouvrir (le composant Microsoft Edge WebView2 est peut-être absent : "
        f"{WEBVIEW2_URL}).\n\nOuvrir Blackbox Co-Pilot dans votre navigateur à la place ?", flags=0x34)
    if answer == yes:
        import webbrowser
        webbrowser.open(f"http://{HOST}:{port}")
        _message_box("Blackbox Co-Pilot est ouvert dans votre navigateur.\n\nCliquez sur OK pour quitter l'application.")


def run_desktop() -> None:
    log_path = configure_logging()
    port = free_port()
    process = start_server(port, log_path)
    try:
        import webview
        window = webview.create_window(APP_TITLE, html=LOADING_HTML, width=WINDOW_SIZE[0], height=WINDOW_SIZE[1],
                                       min_size=MIN_WINDOW_SIZE, background_color="#0b0f14")

        def show_app() -> None:
            try:
                wait_until_ready(port, process)
                window.load_url(f"http://{HOST}:{port}")
            except Exception as exc:  # shown in the window instead of a silent failure
                logger.exception("Server did not start")
                window.load_html(ERROR_HTML.replace("{message}", str(exc)).replace("{log}", str(log_path)))

        try:
            webview.start(show_app)
        except Exception as exc:  # noqa: BLE001 - any GUI backend failure -> browser fallback
            wait_until_ready(port, process)
            _browser_fallback(port, exc)
    finally:
        stop_server(process)
        logger.info("Window closed, server stopped")


# --------------------------------------------------------------------------- self-test (no window)

def run_self_test() -> int:
    """Checks the packaged build end to end without opening a window."""
    log_path = configure_logging()
    report: dict[str, object] = {"frozen": paths.is_frozen(), "resource_dir": str(paths.resource_dir()),
                                 "data_dir": str(paths.user_data_dir())}
    process = None
    try:
        import webview  # noqa: F401 - the GUI library must be importable in the bundle
        import clr  # noqa: F401 - pythonnet, used by pywebview's Edge backend on Windows
        report["webview_import"] = True
        port = free_port()
        process = start_server(port, log_path)
        started = time.monotonic()
        wait_until_ready(port, process)
        report["server_ready_s"] = round(time.monotonic() - started, 1)
        with urllib.request.urlopen(f"http://{HOST}:{port}/", timeout=10) as response:
            report["index_status"] = response.status
        from core.demo_log import generate_demo_log
        from pipeline import analyze
        result = analyze(generate_demo_log())
        report["demo_health_score"] = result.diagnosis.health_score
        report["demo_cli_ends_with_save"] = result.cli.text.strip().endswith("save")
        report["ok"] = report["index_status"] == 200 and report["demo_cli_ends_with_save"]
    except Exception as exc:  # noqa: BLE001 - reported in the JSON file
        logger.exception("Self-test failed")
        report["ok"] = False
        report["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        stop_server(process)
        report["server_stopped"] = process is None or process.poll() is not None
    (paths.user_data_dir() / "selftest.json").write_text(json.dumps(report, indent=2, ensure_ascii=False),
                                                       encoding="utf-8")
    return 0 if report.get("ok") and report["server_stopped"] else 1


def _bundle_app_modules() -> None:  # pragma: no cover - never called
    """Static imports for PyInstaller's analysis: Streamlit loads app.py at runtime, so its
    modules (and their scipy / pandas / plotly dependencies) must be declared here."""
    import app  # noqa: F401
    import cli_generator  # noqa: F401
    import pipeline  # noqa: F401
    from ui import analysis_page, battery_page, checklist_page, compare_page  # noqa: F401


def main() -> None:
    if len(sys.argv) >= 4 and sys.argv[1] == SERVER_FLAG:
        configure_server_logging()
        run_streamlit_server(int(sys.argv[2]), int(sys.argv[3]))
    elif SELF_TEST_FLAG in sys.argv:
        sys.exit(run_self_test())
    else:
        run_desktop()


if __name__ == "__main__":
    main()
