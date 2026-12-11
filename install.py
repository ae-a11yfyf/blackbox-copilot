"""Install Blackbox Co-Pilot dependencies into the current interpreter.

Usage (from the project folder, inside the virtual environment):
    python install.py

orangebox 0.5.0 ships a wheel whose console-script entry point is invalid for
recent pip versions: pip copies the library files and then exits with an error.
The library itself works, so it is installed separately and verified by import.
"""

import subprocess
import sys
from pathlib import Path

ORANGEBOX_SPEC = "orangebox==0.5.0"


def _pip(*args: str) -> int:
    return subprocess.call([sys.executable, "-m", "pip", *args])


def main() -> int:
    requirements = Path(__file__).with_name("requirements.txt")
    if _pip("install", "-r", str(requirements)) != 0:
        print("Echec de l'installation des dependances principales.", file=sys.stderr)
        return 1

    # Exit code ignored on purpose: see module docstring.
    _pip("install", "--no-deps", ORANGEBOX_SPEC)
    check = subprocess.call([sys.executable, "-c", "import orangebox"])
    if check != 0:
        print("orangebox n'a pas pu etre installe : seuls les logs CSV seront lisibles.", file=sys.stderr)
        return 1
    print("Installation terminee. Lancez : streamlit run app.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
