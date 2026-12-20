#!/usr/bin/env python3
"""Typed, override-friendly env readers for scripts/ (split out of auto_adaptive, line budget).

বাংলা মন্তব্য: stdlib only; lib.auto_adaptive এগুলো re-export করে, তাই পুরনো import অক্ষত।
"""

from __future__ import annotations

import os
from typing import List, Optional

__all__ = ["env_bool", "env_int", "env_list", "env_str"]


def env_str(name: str, default: str = "") -> str:
    val = os.getenv(name)
    return default if val is None or val.strip() == "" else val.strip()


def env_bool(name: str, default: bool = False) -> bool:
    """বাংলা: 1/true/yes/on → True; 0/false/no/off → False; অন্য কিছু → default।"""
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    val = raw.strip().lower()
    if val in {"1", "true", "yes", "on"}:
        return True
    if val in {"0", "false", "no", "off"}:
        return False
    return default


def env_int(name: str, default: int = 0) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


def env_list(name: str, default: Optional[List[str]] = None) -> List[str]:
    """কমা-বিভক্ত env তালিকা; খালি/অনুপস্থিত হলে default।"""
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return list(default or [])
    return [part.strip() for part in raw.split(",") if part.strip()]
