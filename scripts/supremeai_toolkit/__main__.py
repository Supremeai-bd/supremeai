"""Entry point for the supremeai_toolkit package (run as python -m).

Adds the scripts/ directory to sys.path so the package runs in module mode,
then delegates to cli.main().
"""

# বাংলা মন্তব্য: scripts/ ডিরেক্টরিকে sys.path-এ যোগ করে প্যাকেজ-মোড রান নিশ্চিত করি।
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from supremeai_toolkit.cli import main
else:
    from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
