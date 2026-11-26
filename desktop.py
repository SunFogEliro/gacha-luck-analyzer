"""Windows desktop entry point, shared by source and PyInstaller builds."""
from bootstrap import configure
configure()

from endfield_luck.gui import main

if __name__ == "__main__":
    raise SystemExit(main())
