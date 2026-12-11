"""Start the desktop app from any folder, whether musiclib is installed or not.

This is what a pinned taskbar icon runs (`pythonw launch.py --db <library>`, see tray.relaunch_command). A pin starts
in some unrelated folder, where `python -m musiclib.gui` only works if musiclib is installed.
"""
import sys
from pathlib import Path

if __name__ == "__main__":
    # Run as a script, this file's own folder is first on the path, and musiclib's modules there would shadow
    # top-level ones of the same name. Put the folder that holds the package there instead.
    sys.path[0] = str(Path(__file__).resolve().parent.parent)
    from musiclib.gui import main

    main()
