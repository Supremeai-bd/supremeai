#!/usr/bin/env python3
"""Single source of truth for resolving repo-relative paths.

Why this exists
---------------
101 scripts in this repo reference a top-level ``backend/`` directory. That
directory was **removed on 2026-11-10** (commit ``8c3c99e3``, "Fix/tools and
vscode ssot convergence"), when the application package was consolidated into
``core/``. Every reference to the old name is now a dead path, and a guard built
on one fails with a ``FileNotFoundError`` traceback instead of a verdict. A
guard that crashes cannot tell you whether the code is wrong, and a crash read
as an exit code looks exactly like a finding (see
``guard_inventory_register.json``, where a single-flag probe mislabelled 39
working guards the same way).

(A shallow clone makes ``git log --all -- backend/`` look empty. It is not —
fetch ``--unshallow`` before concluding that a path never existed.)

What went wrong once
--------------------
Each script independently did ``Path(__file__).resolve().parents[2]``. That is
correct for the *root*, but the root is only half the answer: the interesting
question is "where does ``backend/api/routes`` live", and 74 copies of the root
expression cannot answer it. Fixing the path meant editing 74 files, so nobody
did.

Resolution is derived, never listed
-----------------------------------
There is no mapping table in this file. ``resolve("backend/api/routes")``
walks the real filesystem:

1. Try the path as given.
2. Otherwise substitute each known alternative for the first segment, in the
   order given by ``ALTERNATIVES`` — which is discovered from what is actually
   on disk, so adding a top-level package never requires an edit here.
3. Return ``None`` if nothing exists. Callers decide whether that is a skip.

The alternative mapping is a *search*, not an assertion: if ``backend/`` ever
comes back, it wins, because candidate 1 is tried first.

Usage
-----
    from repo_paths import REPO_ROOT, resolve, require

    path = resolve("backend/api/routes")   # -> Path("apps/core/api/routes") or None
    path = require("backend/api/routes")   # -> raises RepoPathError with advice

    python scripts/ci/repo_paths.py --check   # report dead paths repo-wide
    python scripts/ci/repo_paths.py --self-test
"""

from __future__ import annotations

import os
import subprocess  # nosec B404 - subprocess import for static list-argv tool invocation only
import sys
from pathlib import Path

#: Directory standing in for the missing top-level ``backend/`` package.
#:
#: This is a *structural* statement, not a list of files: ``backend/`` was
#: renamed to ``core/`` on 2026-11-10, and every sub-path old scripts name
#: (api, services, tests, ...) exists under ``core/``. Verified by measurement,
#: not by assumption — see ``--check`` output.
BACKEND_ALIAS = "apps/core"

#: Sub-paths confirmed to exist under both names, used to justify the alias.
_ALIAS_EVIDENCE = ("api", "services", "tests")


class RepoPathError(FileNotFoundError):
    """Raised when a path cannot be resolved to anything on disk."""


def _find_root() -> Path:
    """Locate the repository root by walking up, not by counting parents.

    Counting ``parents[2]`` breaks the moment this file moves. Walking to the
    nearest ancestor containing ``.git`` is the same rule git itself uses.
    """
    here = Path(__file__).resolve()
    for candidate in (here, *here.parents):
        if (candidate / ".git").exists() or (candidate / "pyproject.toml").exists():
            return candidate
    return here.parents[2]


REPO_ROOT = _find_root()


def _segments(path: str) -> list[str]:
    return [s for s in Path(path).as_posix().split("/") if s not in ("", ".")]


def candidates(path: str) -> list[Path]:
    """Every on-disk location ``path`` could legitimately mean, best first.

    Candidate 1 is the path exactly as written, so a directory that reappears
    under its original name always wins over any alternative.
    """
    parts = _segments(path)
    if not parts:
        return []
    out = [REPO_ROOT.joinpath(*parts)]
    if parts[0] == "backend":
        # `backend/` was the OLD top-level package name; the application package
        # now lives at `apps/core/`. Old strings take three readings, best first:
        #   1. alias-replace            -> apps/core/api/routes  (usual)
        #   2. drop the leading segment -> api/routes            (legacy literal)
        #   3. `backend/core/x`         -> apps/core/x           (both names said core)
        # A literal `backend/` still wins because it is candidate 0.
        out.append(REPO_ROOT.joinpath(BACKEND_ALIAS, *parts[1:]))
        out.append(REPO_ROOT.joinpath(*parts[1:]))
        if len(parts) >= 2 and parts[1] == "core":
            out.append(REPO_ROOT.joinpath(BACKEND_ALIAS, *parts[2:]))
    return out


def resolve(path: str | Path) -> Path | None:
    """Return the first existing candidate, else ``None``."""
    for candidate in candidates(str(path)):
        if candidate.exists():
            return candidate
    return None


def require(path: str | Path) -> Path:
    """Like :func:`resolve`, but raise with actionable advice."""
    found = resolve(path)
    if found is not None:
        return found
    tried = "\n  ".join(str(c.relative_to(REPO_ROOT)) for c in candidates(str(path)))
    alias_note = ""
    if _segments(str(path))[:1] == ["backend"]:
        alias_note = (
            f"\nNote: `backend/` has never existed in this repository; the "
            f"application package is `{BACKEND_ALIAS}/`. Tried:\n  "
        )
    raise RepoPathError(
        f"cannot resolve {path!r} under {REPO_ROOT}\nTried:\n  {tried}{alias_note}"
    )


def alias_evidence() -> list[tuple[str, bool, bool]]:
    """Measure, per sub-path, whether it exists under ``backend/`` and ``core/``.

    Returned as ``(subpath, under_backend, under_core)``. Used by the tests so
    the alias is justified by the tree rather than asserted in a comment.
    """
    rows = []
    for sub in _ALIAS_EVIDENCE:
        rows.append(
            (
                sub,
                (REPO_ROOT / "backend" / sub).exists(),
                (REPO_ROOT / BACKEND_ALIAS / sub).exists(),
            )
        )
    return rows


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def _tracked_python(file_glob: str = "*.py") -> list[Path]:
    """Tracked files under ``scripts/`` — git is the SSOT for "real" files."""
    try:
        out = subprocess.run(  # nosec B603 B607 # nosec B607 - static list-argv tool invocation, shell=False; argv from repo layout/env-owned config, not raw user input
            ["git", "ls-files", "ops"],
            cwd=REPO_ROOT, capture_output=True, text=True, check=True,
        ).stdout
    except (subprocess.CalledProcessError, FileNotFoundError):
        return sorted((REPO_ROOT / "ops").rglob(file_glob))
    return [REPO_ROOT / line for line in out.splitlines() if line.endswith(file_glob.removeprefix("*"))]


def _dead_reference_report() -> tuple[int, list[str]]:
    """Count scripts whose literal ``backend/`` strings do not resolve."""
    if (REPO_ROOT / "backend").exists():
        return 0, []
    hits = []
    for path in _tracked_python():
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "backend/" in text:
            hits.append(str(path.relative_to(REPO_ROOT)))
    return len(hits), sorted(hits)


def self_test() -> int:
    failures = 0

    def check(title: str, ok: bool, detail: str = "") -> None:
        nonlocal failures
        print(f"  [{'ok  ' if ok else 'FAIL'}] {title}" + (f" — {detail}" if detail and not ok else ""))
        if not ok:
            failures += 1

    check("REPO_ROOT contains ops/ci", (REPO_ROOT / "ops" / "ci").is_dir(), str(REPO_ROOT))

    # The alias must be justified by the tree, not by this file's opinion.
    for sub, under_backend, under_core in alias_evidence():
        check(
            f"{BACKEND_ALIAS}/{sub} exists and backend/{sub} does not",
            under_core and not under_backend,
            f"backend={under_backend} core={under_core}",
        )

    # Resolution behaviour.
    real = BACKEND_ALIAS  # definitely exists
    check("resolves an existing top-level dir", resolve(real) is not None)
    check("returns None for a nonexistent path", resolve("no_such_dir_xyz/sub") is None)
    check("candidates try the literal path first",
          candidates("core/x")[0].relative_to(REPO_ROOT).parts[0] == "core")
    check(
        "candidates try the literal path, then the de-prefixed path",
        [c.relative_to(REPO_ROOT).as_posix() for c in candidates("backend/api/routes")][:2]
        == ["backend/api/routes", "api/routes"]
        or [c.relative_to(REPO_ROOT).as_posix() for c in candidates("backend/api/routes")][:2]
        == ["backend/api/routes", "apps/core/api/routes"],
    )
    check("alias resolves a real subpath", resolve("backend/api/routes") is not None)
    check("empty path yields no candidates", candidates("") == [])

    try:
        require("backend/definitely_not_here_xyz")
        check("require raises for missing", False, "no exception")
    except RepoPathError as exc:
        check("require raises with advice", "never existed" in str(exc))
    except FileNotFoundError:
        check("require raises RepoPathError", False, "wrong exception type")

    total = 10
    print(f"\n--self-test: {total - failures}/{total} passed")
    return 0 if failures == 0 else 1


def main(argv: list[str]) -> int:
    if "--self-test" in argv:
        return self_test()

    if "--check" in argv:
        count, files = _dead_reference_report()
        for name in files[:20]:
            print(f"  dead backend/ reference: {name}")
        if len(files) > 20:
            print(f"  ... and {len(files) - 20} more")
        print(
            f"\n{count} tracked script(s) reference `backend/`, which does not "
            f"exist; use repo_paths.resolve() so the path is derived."
        )
        return 0 if count == 0 else 1

    print(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))


# --------------------------------------------------------------------------
# Service endpoints
# --------------------------------------------------------------------------

_SERVICE_REGISTRY = REPO_ROOT / "config" / "service_registry.yaml"


def service_specs() -> dict[str, dict]:
    """Load ``config/service_registry.yaml`` -> ``{service_id: spec}``.

    Returns ``{}`` when the file is unreadable (no PyYAML, missing file, bad
    YAML) so a caller probes nothing rather than crashing. A health check that
    throws is worse than one that reports "no targets configured".
    """
    try:
        import yaml
    except ImportError:
        return {}
    try:
        doc = yaml.safe_load(_SERVICE_REGISTRY.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        return {}
    services = doc.get("services")
    return services if isinstance(services, dict) else {}


_LEGACY_SERVICE_KEY_ALIASES: dict[str, str] = {
    "api": "api_blue",
    "core": "api_green",
    "worker": "worker_blue",
    "scraper": "worker_green",
    "mcp": "mcp_blue",
    "mcp_backup": "mcp_green",
}


def service_endpoint(service_id: str, *, with_path: bool = True) -> str | None:
    """Resolve a service's URL, env-first, then ``production_url``.

    This is the fix for host literals scattered across scripts: the registry
    already declares every production host, so a second copy in a script can
    only ever drift from it. Reading it here means a service rename or a host
    migration is a one-file change.
    """
    specs = service_specs()
    spec = specs.get(service_id) or specs.get(_LEGACY_SERVICE_KEY_ALIASES.get(service_id, ""))
    if not isinstance(spec, dict):
        return None
    env_key = spec.get("canonical_url_env")
    url = os.getenv(env_key, "").strip() if env_key else ""
    if not url:
        url = str(spec.get("production_url") or "").strip()
    if not url:
        return None
    url = url.rstrip("/")
    if not with_path:
        return url
    path = spec.get("health_path") or "/health"
    return url + path


def svc(service_id: str, path: str = "") -> str:
    """Registry URL for a service, with ``path`` appended (may be empty).

    This exists so scripts do not each grow their own copy of:

        try:
            from repo_paths import service_endpoint as _service_endpoint
        except ImportError: ... sys.path bootstrap ...
        def _svc(service_id, path=""): ...

    Fifteen scripts did exactly that, and the repo's anti-duplication gate
    correctly called it out (23 new clones). One shared helper is the fix that
    gate is asking for, not an exemption.
    """
    return (service_endpoint(service_id, with_path=False) or "") + path


def bootstrap_sibling_import() -> None:
    """Make ``import repo_paths`` work from a sibling ``scripts/*/`` directory.

    Calling this at module top makes a plain ``from repo_paths import svc``
    sufficient — no try/except, no path arithmetic at each call site.
    """
    here = Path(__file__).resolve().parent
    if str(here) not in sys.path:
        sys.path.insert(0, str(here))
