"""Use the configured development interpreter without requiring PATH changes."""
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parent
interpreter = Path(sys.executable)
for folder in (".venv312", ".venv"):
    config = root / folder / "pyvenv.cfg"
    if config.exists():
        values = dict(line.split(" = ", 1) for line in config.read_text(encoding="utf-8").splitlines() if " = " in line)
        candidate = Path(values.get("executable", ""))
        if not candidate.is_file() and values.get("home"):
            candidate = Path(values["home"]) / "python.exe"
        if candidate.is_file():
            interpreter = candidate
            break
gui = len(sys.argv) > 1 and sys.argv[1] == "gui"
arguments = sys.argv[2:] if gui else sys.argv[1:]
script = root / ("desktop.py" if gui else "run.py")
if gui:
    no_window = interpreter.with_name("pythonw.exe")
    if no_window.exists():
        interpreter = no_window
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    subprocess.Popen([str(interpreter), str(script), *arguments], cwd=root, creationflags=flags)
else:
    raise SystemExit(subprocess.call([str(interpreter), str(script), *arguments], cwd=root))
