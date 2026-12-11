import socket
import sys
from pathlib import Path

import pytest

import desktop_launcher as launcher
from core import paths


def test_paths_in_development(monkeypatch):
    monkeypatch.delenv(paths.DATA_DIR_ENV, raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    assert paths.resource_dir() == paths.PROJECT_ROOT
    assert (paths.resource_dir() / "app.py").exists()
    assert paths.user_data_dir() == paths.PROJECT_ROOT / "data"


def test_paths_when_packaged(monkeypatch, tmp_path):
    monkeypatch.delenv(paths.DATA_DIR_ENV, raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "_MEI1234"), raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "dist" / "BlackboxCoPilot.exe"))
    assert paths.resource_dir() == tmp_path / "_MEI1234"
    assert paths.user_data_dir() == (tmp_path / "dist" / "data").resolve()  # next to the .exe, persistent


def test_env_override_wins(monkeypatch, tmp_path):
    monkeypatch.setenv(paths.DATA_DIR_ENV, str(tmp_path))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert paths.user_data_dir() == tmp_path
    from core.battery_store import data_path
    assert data_path() == tmp_path / "batteries.json"


def test_free_port_falls_back_when_busy():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as busy:
        busy.bind((launcher.HOST, 0))
        busy.listen()
        taken = busy.getsockname()[1]
        port = launcher.free_port(taken)
        assert port != taken and 0 < port < 65536


def test_server_command_relaunches_itself(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    dev = launcher.server_command(8601)
    assert dev[0] == sys.executable and dev[1].endswith("desktop_launcher.py")
    assert dev[2:4] == [launcher.SERVER_FLAG, "8601"]
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    frozen = launcher.server_command(8601)
    assert frozen[:3] == [sys.executable, launcher.SERVER_FLAG, "8601"]  # the .exe itself, no python needed


def test_streamlit_argv_is_headless_local_and_production():
    argv = launcher.streamlit_argv(8601)
    assert argv[:2] == ["streamlit", "run"] and Path(argv[2]).name == "app.py"
    for flag in ("--server.port=8601", "--server.address=127.0.0.1", "--server.headless=true",
                 "--global.developmentMode=false"):
        assert flag in argv


def test_health_check_on_closed_port():
    assert not launcher.health_ok(launcher.free_port(0))


def test_stop_server_handles_missing_and_finished_processes():
    launcher.stop_server(None)

    class Done:
        def poll(self):
            return 0

    launcher.stop_server(Done())


@pytest.mark.skipif(sys.platform != "win32", reason="Windows build")
def test_build_arguments_bundle_everything(tmp_path):
    import build_exe
    args = build_exe.pyinstaller_args(tmp_path / "icon.ico")
    joined = " ".join(args)
    for flag in ("--onefile", "--noconsole", "--collect-all streamlit", "--collect-all plotly",
                 "--collect-all orangebox", "--name BlackboxCoPilot"):
        assert flag in joined
    for source in ("app.py", "pipeline.py", "cli_generator.py", "core", "ui", "config.toml"):
        assert any(source in a for a in args if ";" in a or ":" in a)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows build")
def test_build_never_ships_compiled_caches(tmp_path):
    """__pycache__/*.pyc embed the build machine's absolute paths (user name): never bundled."""
    import build_exe
    data_sources = [a for a in build_exe.pyinstaller_args(tmp_path / "icon.ico") if ";" in a]
    assert data_sources and not any("__pycache__" in a or a.split(";")[0].endswith((".pyc", "core", "ui"))
                                    for a in data_sources)
