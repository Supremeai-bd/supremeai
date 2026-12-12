"""source_discovery_chat shim — ``core.py``'s governed source-search branch
imports ``from .source_discovery_chat import is_bengali_request,
render_discovery``; this module keeps that byte-identical line resolving to
the real ``gateway.service.source_discovery_chat`` (#2081) and carries the
static edge the architecture guardian needs for reachability.
"""
from __future__ import annotations

from .. import source_discovery_chat as _source
from ._reexport import dynamic_attr

__getattr__ = dynamic_attr(_source)
