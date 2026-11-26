"""Install build dependencies into this checkout, including restricted profiles.

The desktop worker's Windows profile may omit Shell Folders registry entries.
Use a process-local pip platformdirs fallback; no registry or OS setting changes.
"""

from pathlib import Path
import runpy
import sys

root = Path(__file__).resolve().parents[1]
cache = root / ".local/pip-profile"
cache.mkdir(parents=True, exist_ok=True)

if sys.platform == "win32":
    import pip._vendor.platformdirs.windows as pip_windows
    try:
        pip_windows.get_win_folder("CSIDL_LOCAL_APPDATA")
    except FileNotFoundError:
        pip_windows.get_win_folder = lambda _: str(cache)

sys.argv = ["pip", *sys.argv[1:]]
runpy.run_module("pip", run_name="__main__")
