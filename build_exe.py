"""Build the standalone Windows executable dist/BlackboxCoPilot.exe.

Usage (from the project folder, inside the virtual environment):
    python build_exe.py            # installs the build tools if needed, then builds
    python build_exe.py --test     # same, then runs the executable's --self-test

The development workflow is unchanged (`streamlit run app.py`); this script only
adds the desktop packaging. PyInstaller's intermediate files go to a temporary
folder (the project lives in OneDrive: hundreds of MB of build files must not be
synced); only dist/BlackboxCoPilot.exe is written to the project.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NAME = "BlackboxCoPilot"
DIST = ROOT / "dist"
EXE = DIST / f"{NAME}.exe"
WORK = Path(tempfile.gettempdir()) / "blackbox_copilot_build"
BUILD_REQUIREMENTS = ROOT / "requirements-desktop.txt"
COLLECT_ALL = ("streamlit", "plotly", "orangebox", "webview")
APP_SOURCES = ("app.py", "pipeline.py", "cli_generator.py")
APP_PACKAGES = ("core", "ui")
EXCLUDED = ("pytest", "_pytest", "tkinter", "IPython", "matplotlib")
SELF_TEST_TIMEOUT_S = 600


def _pip_install() -> None:
    print("• Installation de pywebview et PyInstaller dans l'environnement…")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "-r", str(BUILD_REQUIREMENTS)])


def _make_icon(path: Path) -> Path:
    """Small app icon generated at build time (no binary file in the repository)."""
    from PIL import Image, ImageDraw
    size = 256
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((8, 8, size - 8, size - 8), radius=56, fill=(11, 15, 20, 255), outline=(34, 211, 166, 255), width=10)
    centre, arm = size // 2, 62
    for dx, dy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):  # quad-X frame + 4 rotors
        x, y = centre + dx * arm, centre + dy * arm
        draw.line((centre, centre, x, y), fill=(230, 237, 243, 255), width=14)
        draw.ellipse((x - 30, y - 30, x + 30, y + 30), outline=(34, 211, 166, 255), width=10)
    draw.ellipse((centre - 20, centre - 20, centre + 20, centre + 20), fill=(231, 102, 36, 255))
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return path


def pyinstaller_args(icon: Path) -> list[str]:
    sep = os.pathsep  # ";" on Windows
    args = [
        str(ROOT / "desktop_launcher.py"),
        "--name", NAME, "--onefile", "--noconsole", "--noconfirm", "--clean",
        "--distpath", str(DIST), "--workpath", str(WORK / "work"), "--specpath", str(WORK),
        "--paths", str(ROOT), "--icon", str(icon),
    ]
    for package in COLLECT_ALL:  # code + data files + metadata (Streamlit frontend, Plotly templates...)
        args += ["--collect-all", package]
    for package in APP_PACKAGES:
        args += ["--collect-submodules", package]
        # Source files one by one: adding the folder would also ship __pycache__/*.pyc, whose
        # compiled paths contain the build machine's user folder (privacy leak).
        for source in sorted((ROOT / package).glob("*.py")):
            args += ["--add-data", f"{source}{sep}{package}"]
    for source in APP_SOURCES:  # app.py is executed from disk by Streamlit
        args += ["--add-data", f"{ROOT / source}{sep}."]
    args += ["--add-data", f"{ROOT / '.streamlit' / 'config.toml'}{sep}.streamlit"]
    for module in EXCLUDED:
        args += ["--exclude-module", module]
    return args


def build() -> None:
    import PyInstaller.__main__
    icon = _make_icon(WORK / "icon.ico")
    print("• Compilation PyInstaller (plusieurs minutes)…")
    started = time.monotonic()
    PyInstaller.__main__.run(pyinstaller_args(icon))
    if not EXE.exists():
        raise SystemExit(f"Échec : {EXE} n'a pas été généré.")
    print(f"• OK : {EXE} ({EXE.stat().st_size / 1e6:.0f} Mo) en {(time.monotonic() - started) / 60:.1f} min")


def self_test() -> bool:
    """Runs the packaged executable without a window and reads its report."""
    data_dir = Path(tempfile.mkdtemp(prefix="blackbox_selftest_"))
    env = {**os.environ, "BLACKBOX_COPILOT_DATA_DIR": str(data_dir)}
    print("• Auto-test de l'exécutable (sans fenêtre)…")
    code = subprocess.call([str(EXE), "--self-test"], env=env, timeout=SELF_TEST_TIMEOUT_S)
    report_path = data_dir / "selftest.json"
    report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.exists() else {}
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return code == 0 and bool(report.get("ok"))


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")  # accents stay readable when the output is redirected to a file
    if os.name != "nt":
        print("Ce script construit un exécutable Windows : lancez-le sous Windows.", file=sys.stderr)
        return 1
    _pip_install()
    build()
    if "--test" in sys.argv:
        return 0 if self_test() else 1
    print(f"\nPour tester : double-cliquez sur {EXE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
