#!/usr/bin/env python3
"""Maintain the standalone browser's vendored SSRF policy from core.

The browser image uses a browser-only build context. This tool copies bytes,
not imports, and does not change runtime behavior or the CI parity guard.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import stat
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]


def sync(root: Path, *, write: bool = False) -> str:
    canonical = root / "core" / "url_policy.py"
    mirror = root / "browser" / "url_policy.py"
    # Do not write through symbolic links or create a missing destination: the
    # layout must be deliberately reviewed if the build contract changes.
    for path in (canonical, mirror):
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"expected existing regular file, not symlink: {path}")
    source = canonical.read_bytes()
    current = mirror.read_bytes()
    if source == current:
        return "in-sync"
    if not write:
        return "drift"
    mode = stat.S_IMODE(mirror.stat().st_mode)
    temporary: str | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=mirror.parent, prefix=".url-policy-", delete=False) as out:
            temporary = out.name
            out.write(source)
        os.chmod(temporary, mode)
        os.replace(temporary, mirror)
        temporary = None
    finally:
        if temporary is not None:
            Path(temporary).unlink(missing_ok=True)
    return "updated"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="copy canonical bytes into browser mirror")
    args = parser.parse_args()
    try:
        status = sync(ROOT, write=args.write)
    except (OSError, ValueError) as exc:
        print(f"url policy mirror: {exc}", file=sys.stderr)
        return 2
    print(f"url policy mirror: {status}")
    return 1 if status == "drift" else 0


if __name__ == "__main__":
    raise SystemExit(main())
