"""Checkout-only dependency and Windows DLL setup; packaged builds are isolated."""
from pathlib import Path
import os
import sys

_dll_handles = []


def configure():
    if getattr(sys, "frozen", False):
        return
    root = Path(__file__).resolve().parent
    local_site = root / ".local/site"
    if local_site.is_dir():
        import site
        site.addsitedir(str(local_site))
        sys.path.remove(str(local_site))
        sys.path.insert(0, str(local_site))
    sys.path.insert(0, str(root / "src"))
    if sys.platform == "win32":
        base = Path(sys.base_prefix)
        for path in [base, base / "DLLs"]:
            if path.is_dir():
                _dll_handles.append(os.add_dll_directory(str(path)))
