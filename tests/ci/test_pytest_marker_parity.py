"""Every pytest config that can collect a suite registers the markers that suite uses (#1580 audit).

বাংলা: pytest config খোঁজে args-এর common ancestor থেকে উপরের দিকে। mixed-path রান
(core/tests + gateway/tests + tests/) repo-root `pytest.ini` ব্যবহার করে, core-only রান
`core/pyproject.toml` (--strict-markers), gateway-only রান `gateway/pytest.ini`।
তাই root config-কে core-এর সব marker-এর superset হতে হবে, আর প্রতিটি config-কে তার
নিজের suite-এ ব্যবহৃত marker নিবন্ধন করতে হবে। Offline: শুধু ফাইল পড়া।
"""

from __future__ import annotations

import configparser
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUILTIN = {"parametrize", "asyncio", "skip", "skipif", "xfail", "usefixtures", "filterwarnings", "timeout", "anyio"}
_MARK = re.compile(r"pytest\.mark\.([a-z_][a-z0-9_]*)")


def _names(lines: list[str]) -> set[str]:
    return {ln.split(":", 1)[0].strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")}


def _ini_markers(path: Path) -> set[str]:
    cp = configparser.ConfigParser(interpolation=None)
    cp.read(path, encoding="utf-8")
    return _names(cp.get("pytest", "markers", fallback="").splitlines())


def _core_markers() -> set[str]:
    data = tomllib.loads((ROOT / "apps" / "core" / "pyproject.toml").read_text(encoding="utf-8"))
    return _names(data["tool"]["pytest"]["ini_options"]["markers"])


def _used(suite: str) -> set[str]:
    used: set[str] = set()
    for f in (ROOT / suite).rglob("*.py"):
        used |= set(_MARK.findall(f.read_text(encoding="utf-8", errors="ignore")))
    return used - BUILTIN


def test_root_config_is_superset_of_core_markers():
    missing = _core_markers() - _ini_markers(ROOT / "pytest.ini")
    assert not missing, f"root pytest.ini lacks core markers (mixed-path runs warn): {sorted(missing)}"


def test_each_suite_markers_registered_in_its_own_config():
    configs = {
        "tests": _ini_markers(ROOT / "pytest.ini"),
        "apps/core/tests": _core_markers(),
        "apps/gateway/tests": _ini_markers(ROOT / "apps" / "gateway" / "pytest.ini"),
    }
    gaps = {suite: sorted(_used(suite) - registered) for suite, registered in configs.items()}
    assert not any(gaps.values()), f"unregistered markers per suite: {gaps}"
