"""auth_identity shim — ``identity.py`` calls
``from .auth_identity import resolve_user_id`` at call time; that path must
still land on ``gateway.service.auth_identity`` after the E1 split (#2081).
Monkeypatch propagation contract lives in ``_reexport.dynamic_attr``.
"""
from __future__ import annotations

from .. import auth_identity as _source
from ._reexport import dynamic_attr

__getattr__ = dynamic_attr(_source)
