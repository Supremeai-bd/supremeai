#!/usr/bin/env python3
"""
scripts/ci/resolve_secret.py — runtime resolver over the canonical name registry.

WHY THIS EXISTS (Issue #1080)
    `secret_naming_guard.py` reports alias usage, but nothing gave a workflow a
    way to actually STOP using aliases. So every job kept writing
    `secrets.A || secrets.B || secrets.C`, and each chain is an admission that
    nobody knows which name is configured. The consequences are not cosmetic:

      SECURITY  — rotating `SELF_HEAL_PAT` leaves `SYNC_PAT` valid forever,
                  because the chain still resolves to it. A forgotten live
                  token is a silent doorway.
      FAIL-OPEN — when nothing resolves the chain yields "" and the job
                  continues on a ::warning, so a broken sync looks green.
      DEBUGGING — nothing records WHICH name won.
      ROTATION  — nine names to check for one token; miss one and it survives.

    This module is the missing consumer for the registry the guard already
    reads: `scripts/ci/canonical_name_registry.json`. Same single source of
    truth, no second registry.

CONTRACT
    resolve("RENDER_API_KEY")  -> ("rnd_…", "RENDER_API_KEY")      # canonical
    resolve("RENDER_API_KEY")  -> ("rnd_…", "RENDER_API_KEY_3")    # alias, warns
    resolve("RENDER_API_KEY")  -> raises SecretNotConfigured        # fail closed

    - Canonical name is tried first; aliases only as migration fallbacks.
    - Resolving via an alias emits ::warning so the debt stays visible.
    - Nothing set -> SecretNotConfigured. Never a silent empty string.
    - `--check` prints the resolution table WITHOUT values.

USAGE
    # in a workflow step — later steps then see one canonical name
    python scripts/ci/resolve_secret.py RENDER_API_KEY --emit-env RENDER_API_KEY

    # diagnose which names actually resolve (values never printed)
    python scripts/ci/resolve_secret.py --check
    python scripts/ci/resolve_secret.py --list
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from pathlib import Path

REGISTRY = Path(__file__).resolve().parent / "canonical_name_registry.json"


class SecretNotConfigured(RuntimeError):
    """Neither the canonical name nor any alias is set — fail closed."""


def load_registry(path: Path | None = None) -> dict:
    with (path or REGISTRY).open(encoding="utf-8") as fh:
        return json.load(fh)


def build_maps(registry: dict | None = None) -> tuple[dict[str, list[str]], dict[str, str]]:
    """Return (canonical -> [aliases], alias -> canonical) from the shared registry."""
    reg = registry if registry is not None else load_registry()
    canon_to_aliases: dict[str, list[str]] = {}
    alias_to_canon: dict[str, str] = {}
    for family in reg.get("families", {}).values():
        for canonical, aliases in family.get("canonical", {}).items():
            canon_to_aliases[canonical] = list(aliases)
            for alias in aliases:
                alias_to_canon[alias] = canonical
    return canon_to_aliases, alias_to_canon


def _warn(message: str) -> None:
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::warning title=Secret alias::{message}")
    else:
        print(f"[WARN] {message}", file=sys.stderr)


def _notice(message: str) -> None:
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::notice title=Secret::{message}")
    else:
        print(f"[INFO] {message}")


def resolve(canonical: str, env: dict[str, str] | None = None) -> tuple[str, str]:
    """Return (value, source_name). Raises SecretNotConfigured when unset.

    Accepts an alias too — it is normalised to its canonical first, so a caller
    that still names an old alias keeps working while being told to migrate.
    """
    env = env if env is not None else dict(os.environ)
    canon_to_aliases, alias_to_canon = build_maps()

    if canonical not in canon_to_aliases:
        canonical = alias_to_canon.get(canonical, canonical)
    if canonical not in canon_to_aliases:
        raise KeyError(
            f"Unknown canonical secret '{canonical}'. "
            f"Known: {sorted(canon_to_aliases)}"
        )

    for name in [canonical, *canon_to_aliases[canonical]]:
        value = (env.get(name) or "").strip()
        if value:
            if name != canonical:
                _warn(
                    f"{canonical}: resolved via legacy alias '{name}' — "
                    f"migrate this workflow to the canonical name"
                )
            return value, name

    raise SecretNotConfigured(
        f"{canonical}: none of {[canonical, *canon_to_aliases[canonical]]} is set."
    )


def check(env: dict[str, str] | None = None) -> dict[str, dict]:
    """Resolution table for every canonical name. Values are never included."""
    env = env if env is not None else dict(os.environ)
    canon_to_aliases, _ = build_maps()
    out: dict[str, dict] = {}
    for canonical in canon_to_aliases:
        try:
            _, source = resolve(canonical, env)
            out[canonical] = {
                "resolved": True,
                "source": source,
                "canonical": source == canonical,
                "alias_count": len(canon_to_aliases[canonical]),
            }
        except SecretNotConfigured:
            out[canonical] = {
                "resolved": False,
                "source": None,
                "canonical": False,
                "alias_count": len(canon_to_aliases[canonical]),
            }
    return out


def emit_env(canonical: str, var_name: str, env: dict[str, str] | None = None) -> int:
    """Export the resolved value to $GITHUB_ENV so later steps see one name.

    Written with the multi-line-safe delimiter form; the value never reaches
    stdout or the job log.
    """
    try:
        value, source = resolve(canonical, env)
    except (SecretNotConfigured, KeyError) as exc:
        print(f"::error title=Secret missing::{exc}")
        return 1

    target = os.environ.get("GITHUB_ENV")
    if not target:
        print("::error title=No GITHUB_ENV::--emit-env requires $GITHUB_ENV")
        return 1

    delim = f"ghadelim_{uuid.uuid4().hex}"
    with open(target, "a", encoding="utf-8") as fh:
        fh.write(f"{var_name}<<{delim}\n{value}\n{delim}\n")

    _notice(f"{canonical} → {var_name} (source: {source})")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Canonical secret resolver (Issue #1080)")
    ap.add_argument("canonical", nargs="?", help="canonical name, e.g. RENDER_API_KEY")
    ap.add_argument("--emit-env", metavar="VAR_NAME")
    ap.add_argument("--check", action="store_true", help="resolution table (no values)")
    ap.add_argument("--list", action="store_true", help="canonical names and aliases")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if args.list:
        canon_to_aliases, _ = build_maps()
        if args.json:
            print(json.dumps(canon_to_aliases, indent=2, ensure_ascii=False))
        else:
            for canonical, aliases in canon_to_aliases.items():
                print(f"{canonical:32} aliases: {', '.join(aliases) or '—'}")
        return 0

    if args.check:
        table = check()
        if args.json:
            print(json.dumps(table, indent=2, ensure_ascii=False))
        else:
            for canonical, row in table.items():
                if not row["resolved"]:
                    print(f"MISSING  {canonical:32} <- not set")
                    continue
                flag = "" if row["canonical"] else "  (alias — migrate)"
                print(f"OK       {canonical:32} <- {row['source']}{flag}")
        return 0

    if args.canonical and args.emit_env:
        return emit_env(args.canonical, args.emit_env)

    if args.canonical:
        try:
            value, source = resolve(args.canonical)
        except (SecretNotConfigured, KeyError) as exc:
            print(f"::error title=Secret missing::{exc}")
            return 1
        _notice(f"{args.canonical} resolved from '{source}'")
        print(value)
        return 0

    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
