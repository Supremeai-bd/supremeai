#!/usr/bin/env python3
"""launch_package_guard.py — every package our configs *launch* must be a real,
verified package. No phantom names.

Defect this guard exists for (found 2026-12-06, PR #1748): 11 of the 14 entries
in ``core/mcp_allowlist.py`` / ``core/tools/headless_agent_registry.py`` told
``uvx``/``npx`` to run packages that did not exist on PyPI or npm
(``openhands-mcp-server``, ``aider-mcp``, ``mcp-server-slack`` …). They could
never start, and worse, a missing name is a supply-chain hole (slopsquatting):
anyone can register it, and the launcher would then run that code with our
secrets in its environment. Two more pointed at an npm package npm itself marks
"archived and unmaintained".

Rule enforced:
  * ``--check`` (offline, PR fast lane): every package launched by a tracked
    config (``npx``/``bunx``/``uvx``/``pipx run``/``docker run``) is listed in
    ``scripts/ci/launch_packages.json`` — a reviewed manifest where each entry
    records its upstream source and verification date. Manifest entries that no
    config launches any more are reported as stale (fail), so the manifest
    cannot become a graveyard of approvals.
  * ``--verify-online`` (full lane / ops-maintenance): every manifest entry
    still exists on its registry and npm's latest version is not deprecated.
    OCI images are recorded but not probed (ghcr needs a token flow).

Adding a package = add it to the config *and* the manifest in the same PR; the
manifest diff is what the reviewer approves.

Stdlib only, so it runs on runners that install nothing.

Usage:
    python scripts/ci/launch_package_guard.py --check
    python scripts/ci/launch_package_guard.py --verify-online
    python scripts/ci/launch_package_guard.py --list
    python scripts/ci/launch_package_guard.py --self-test
"""

from __future__ import annotations

import argparse
import ast
import json
import pathlib
import re
import subprocess  # nosec B404 - fixed git argv only
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterable, Iterator

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
MANIFEST = REPO_ROOT / "scripts" / "ci" / "launch_packages.json"

NPM_LAUNCHERS = {"npx", "bunx"}
PY_LAUNCHERS = {"uvx", "pipx"}
LAUNCHERS = NPM_LAUNCHERS | PY_LAUNCHERS | {"docker"}
# Flags that consume the next token (so it is not mistaken for the package).
NPM_VALUE_FLAGS = {"-p", "--package", "--registry", "--cache"}
UV_VALUE_FLAGS = {
    "--python",
    "-p",
    "--with",
    "--index",
    "--index-url",
    "--extra-index-url",
}
DOCKER_VALUE_FLAGS = {
    "-e", "--env", "--env-file", "-v", "--volume", "--name", "-p", "--publish",
    "--network", "-w", "--workdir", "--user", "-u", "--entrypoint", "--platform",
    "--mount", "-l", "--label", "--add-host", "--cpus", "-m", "--memory",
}  # fmt: skip
# Paths never scanned: tests carry synthetic configs, docs carry prose examples.
EXCLUDED_PARTS = {"tests", "test", "docs", "node_modules", "fixtures"}
TEXT_HINT = re.compile(r'"(?:npx|bunx|uvx|pipx|docker)"')


# ── package-spec parsing ────────────────────────────────────────────────────
def _strip_npm_version(spec: str) -> str:
    """``@scope/name@1.2`` → ``@scope/name``; ``name@latest`` → ``name``."""
    if spec.startswith("@"):
        head, _, rest = spec[1:].partition("/")
        return "@" + head + "/" + rest.split("@", 1)[0] if rest else spec
    return spec.split("@", 1)[0]


def _strip_py_version(spec: str) -> str:
    """``aider-chat==0.86`` / ``pkg[extra]>=1`` / ``pkg@1`` → bare name (lowercased)."""
    return re.split(r"[\[<>=!~@ ;]", spec, maxsplit=1)[0].strip().lower()


def _strip_oci_tag(image: str) -> str:
    """``ghcr.io/org/img:tag`` / ``img@sha256:…`` → ``ghcr.io/org/img``."""
    image = image.split("@", 1)[0]
    last = image.rsplit("/", 1)[-1]
    return image[: len(image) - len(last)] + last.split(":", 1)[0]


def _first_positional(args: list[str], value_flags: set[str]) -> str | None:
    skip = False
    for arg in args:
        if skip:
            skip = False
            continue
        if arg.startswith("-"):
            if arg in value_flags:
                skip = True
            continue
        return arg
    return None


def package_for(command: str, args: list[str]) -> str | None:
    """Return ``registry:name`` launched by *command args*, or None if not a package launch."""
    if command in NPM_LAUNCHERS:
        for i, arg in enumerate(args):  # `npx -p pkg bin` → pkg is the package
            if arg in {"-p", "--package"} and i + 1 < len(args):
                return "npm:" + _strip_npm_version(args[i + 1])
        spec = _first_positional(args, NPM_VALUE_FLAGS)
        return "npm:" + _strip_npm_version(spec) if spec else None
    if command in PY_LAUNCHERS:
        rest = list(args)
        if command == "pipx":
            if not rest or rest[0] != "run":
                return None
            rest = rest[1:]
        for i, arg in enumerate(rest):  # `uvx --from pkg bin` → pkg
            if arg == "--from" and i + 1 < len(rest):
                return "pypi:" + _strip_py_version(rest[i + 1])
            if arg.startswith("--from="):
                return "pypi:" + _strip_py_version(arg.split("=", 1)[1])
        spec = _first_positional(rest, UV_VALUE_FLAGS | {"--from"})
        return "pypi:" + _strip_py_version(spec) if spec else None
    if command == "docker":
        if not args or args[0] != "run":
            return None
        image = _first_positional(args[1:], DOCKER_VALUE_FLAGS)
        return "oci:" + _strip_oci_tag(image) if image else None
    return None


# ── config discovery ────────────────────────────────────────────────────────
def _str_value(node: ast.AST, names: dict[str, str]) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return names.get(node.id)
    return None


def _const_str_list(node: ast.AST, names: dict[str, str]) -> list[str] | None:
    """String values of a list/tuple literal, in order. Names bound once to a string
    literal are resolved (``image = "ghcr.io/…"``); other expressions are dropped
    (``os.getenv(...)`` path arguments come after the package, so order is kept)."""
    if not isinstance(node, (ast.List, ast.Tuple)):
        return None
    values = (_str_value(e, names) for e in node.elts)
    return [v for v in values if v is not None]


def _string_bindings(tree: ast.AST) -> dict[str, str]:
    """``name = "literal"`` assignments; a name bound more than once is ambiguous → dropped."""
    seen: dict[str, str | None] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            target, value = node.target, node.value
        else:
            continue
        if isinstance(target, ast.Name):
            literal = (
                value.value
                if isinstance(value, ast.Constant) and isinstance(value.value, str)
                else None
            )
            seen[target.id] = None if target.id in seen else literal
    return {k: v for k, v in seen.items() if v is not None}


def launches_in_python(source: str) -> Iterator[tuple[int, str, list[str]]]:
    tree = ast.parse(source)
    names = _string_bindings(tree)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        fields = {
            k.value: v
            for k, v in zip(node.keys, node.values, strict=False)
            if isinstance(k, ast.Constant) and isinstance(k.value, str)
        }
        cmd = fields.get("command")
        if not (isinstance(cmd, ast.Constant) and cmd.value in LAUNCHERS):
            continue
        args = _const_str_list(fields["args"], names) if "args" in fields else []
        if args is not None:
            yield node.lineno, cmd.value, args


def _walk_json(obj: object) -> Iterator[dict]:
    if isinstance(obj, dict):
        yield obj
        for value in obj.values():
            yield from _walk_json(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from _walk_json(value)


def launches_in_json(source: str) -> Iterator[tuple[int, str, list[str]]]:
    for node in _walk_json(json.loads(source)):
        cmd, args = node.get("command"), node.get("args", [])
        if isinstance(cmd, str) and cmd in LAUNCHERS and isinstance(args, list):
            yield 0, cmd, [a for a in args if isinstance(a, str)]


def tracked_candidates() -> list[pathlib.Path]:
    out = subprocess.run(  # nosec B603 B607 - fixed argv, shell=False
        ["git", "ls-files", "*.py", "*.json"],
        cwd=REPO_ROOT, capture_output=True, text=True, check=True,
    )  # fmt: skip
    paths = []
    for rel in out.stdout.splitlines():
        parts = set(pathlib.PurePosixPath(rel).parts)
        name = pathlib.PurePosixPath(rel).name
        if (
            parts & EXCLUDED_PARTS
            or name.startswith("test_")
            or name.endswith("-lock.json")
        ):
            continue
        paths.append(REPO_ROOT / rel)
    return paths


def collect(paths: Iterable[pathlib.Path]) -> dict[str, list[str]]:
    """``registry:name`` → ["path:line", …] for every package launch found."""
    found: dict[str, list[str]] = {}
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if not TEXT_HINT.search(text):
            continue
        try:
            launches = list(
                launches_in_python(text)
                if path.suffix == ".py"
                else launches_in_json(text)
            )
        except (SyntaxError, ValueError):
            continue
        rel = (
            path.relative_to(REPO_ROOT).as_posix() if path.is_absolute() else str(path)
        )
        for line, command, args in launches:
            pkg = package_for(command, args)
            if pkg and "${" not in pkg and "<" not in pkg:
                found.setdefault(pkg, []).append(f"{rel}:{line}" if line else rel)
    return found


def load_manifest(path: pathlib.Path = MANIFEST) -> dict[str, dict]:
    return json.loads(path.read_text(encoding="utf-8"))["packages"]


# ── checks ──────────────────────────────────────────────────────────────────
def check(found: dict[str, list[str]], manifest: dict[str, dict]) -> list[str]:
    errors = []
    for pkg in sorted(set(found) - set(manifest)):
        errors.append(
            f"UNVERIFIED launch target {pkg} at {', '.join(found[pkg])} — verify it exists "
            f"upstream and add it to {MANIFEST.relative_to(REPO_ROOT)}"
        )
    for pkg in sorted(set(manifest) - set(found)):
        errors.append(
            f"STALE manifest entry {pkg} — no config launches it any more; remove it"
        )
    for pkg, meta in sorted(manifest.items()):
        if not meta.get("source") or not meta.get("verified"):
            errors.append(
                f"INCOMPLETE manifest entry {pkg} — needs 'source' and 'verified'"
            )
    return errors


def _get_json(url: str) -> dict | None:
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:  # nosec B310 - fixed https hosts
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise


def verify_online(manifest: dict[str, dict]) -> list[str]:
    errors = []
    for pkg in sorted(manifest):
        registry, _, name = pkg.partition(":")
        try:
            if registry == "npm":
                data = _get_json(
                    "https://registry.npmjs.org/" + urllib.parse.quote(name, safe="@")
                )
                if data is None:
                    errors.append(f"MISSING {pkg}: not on npm")
                    continue
                latest = data.get("dist-tags", {}).get("latest")
                deprecated = data.get("versions", {}).get(latest, {}).get("deprecated")
                if deprecated:
                    errors.append(f"DEPRECATED {pkg}@{latest}: {str(deprecated)[:120]}")
            elif registry == "pypi":
                if (
                    _get_json(f"https://pypi.org/pypi/{urllib.parse.quote(name)}/json")
                    is None
                ):
                    errors.append(f"MISSING {pkg}: not on PyPI")
            elif registry == "oci":
                print(
                    f"[launch-package] skip {pkg}: OCI images are verified at review time"
                )
            else:
                errors.append(f"UNKNOWN registry in {pkg}")
        except (urllib.error.URLError, TimeoutError) as exc:
            errors.append(f"UNREACHABLE registry for {pkg}: {exc}")
    return errors


# ── self-test ───────────────────────────────────────────────────────────────
def _self_test() -> int:
    cases = [
        (("npx", ["-y", "@modelcontextprotocol/server-filesystem", "./workspace"]), "npm:@modelcontextprotocol/server-filesystem"),
        (("npx", ["-y", "@google/gemini-cli@0.72.0", "-p"]), "npm:@google/gemini-cli"),
        (("npx", ["cline", "--json"]), "npm:cline"),
        (("npx", ["-p", "typescript", "tsc"]), "npm:typescript"),
        (("uvx", ["--from", "aider-chat", "aider", "--message"]), "pypi:aider-chat"),
        (("uvx", ["mcp-grafana"]), "pypi:mcp-grafana"),
        (("uvx", ["Aider-Chat==0.86.2"]), "pypi:aider-chat"),
        (("uvx", ["--python", "3.12", "ruff"]), "pypi:ruff"),
        (("pipx", ["run", "black"]), "pypi:black"),
        (("pipx", ["install", "black"]), None),
        (("docker", ["run", "-i", "--rm", "-e", "TOKEN", "ghcr.io/github/github-mcp-server"]), "oci:ghcr.io/github/github-mcp-server"),
        (("docker", ["run", "-e", "A", "-e", "B", "img:1.2"]), "oci:img"),
        (("docker", ["ps"]), None),
        (("node", ["dist/index.js"]), None),
    ]  # fmt: skip
    failures = 0
    for (command, args), want in cases:
        got = package_for(command, args)
        if got != want:
            failures += 1
            print(f"FAIL package_for({command}, {args}) = {got!r}, want {want!r}")

    py_src = (
        'import os\nIMG = "ghcr.io/o/i:1"\n'
        'X = {"a": {"command": "uvx", "args": ["phantom-mcp", os.getcwd()]},\n'
        '     "b": {"command": "node", "args": ["x.js"]},\n'
        '     "c": {"command": "docker", "args": ["run", "-i", IMG]}}\n'
    )
    got_py = [(c, a) for _, c, a in launches_in_python(py_src)]
    if got_py != [("uvx", ["phantom-mcp"]), ("docker", ["run", "-i", "ghcr.io/o/i:1"])]:
        failures += 1
        print(f"FAIL launches_in_python = {got_py!r}")
    json_src = '{"mcpServers": {"g": {"command": "npx", "args": ["-y", "real-pkg"]}, "u": {"url": "x"}}}'
    got_json = [(c, a) for _, c, a in launches_in_json(json_src)]
    if got_json != [("npx", ["-y", "real-pkg"])]:
        failures += 1
        print(f"FAIL launches_in_json = {got_json!r}")

    found = {"npm:real-pkg": ["a.json"], "pypi:phantom-mcp": ["b.py:2"]}
    manifest = {
        "npm:real-pkg": {"source": "https://x", "verified": "2026-12-06"},
        "npm:gone": {"source": "https://y", "verified": "2026-12-06"},
    }
    errs = check(found, manifest)
    kinds = sorted(e.split(" ", 1)[0] for e in errs)
    if kinds != ["STALE", "UNVERIFIED"]:
        failures += 1
        print(f"FAIL check kinds = {kinds!r}")
    if check(
        {"npm:real-pkg": ["a"]}, {"npm:real-pkg": {"source": "s", "verified": "d"}}
    ):
        failures += 1
        print("FAIL clean case reported errors")

    total = len(cases) + 4
    print(f"self-test: {total - failures}/{total} passed")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--check",
        action="store_true",
        help="offline: launches ⊆ manifest, no stale entries",
    )
    group.add_argument(
        "--verify-online", action="store_true", help="manifest entries exist upstream"
    )
    group.add_argument(
        "--list", action="store_true", help="print discovered launch targets"
    )
    group.add_argument("--self-test", action="store_true", help="run synthetic cases")
    args = parser.parse_args(argv)

    if args.self_test:
        return _self_test()
    found = collect(tracked_candidates())
    if args.list:
        for pkg, where in sorted(found.items()):
            print(f"{pkg}\t{', '.join(where)}")
        return 0
    manifest = load_manifest()
    errors = check(found, manifest) if args.check else verify_online(manifest)
    for err in errors:
        print(f"[launch-package] {err}")
    if errors:
        print(f"[launch-package] FAIL ({len(errors)} problem(s))")
        return 1
    print(
        f"[launch-package] PASS ({len(manifest)} verified package(s), {len(found)} launched)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
