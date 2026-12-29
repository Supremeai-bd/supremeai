"""Compatibility proof for the error-domain fingerprint relocation."""
import hashlib
import os
import subprocess
import sys
from pathlib import Path

from core.errors import fingerprint
from core import failure_fingerprint as legacy


def test_legacy_aliases_are_same_functions():
    assert legacy.make_fingerprint is fingerprint.make_fingerprint
    assert legacy._normalize_message is fingerprint._normalize_message


def test_fingerprint_algorithm_regression():
    exc = ValueError('server 10.2.3.4:8080 request 7 token 0xab')
    raw = 'ValueError:unknown:unknown:server <IP> request <N> token <HEX>'
    assert legacy.make_fingerprint(exc) == hashlib.sha256(raw.encode()).hexdigest()
    assert fingerprint.make_fingerprint(exc) == legacy.make_fingerprint(exc)


def test_real_traceback_matches_both_import_paths():
    try:
        raise RuntimeError('timeout 123')
    except RuntimeError as exc:
        assert fingerprint.make_fingerprint(exc) == legacy.make_fingerprint(exc)


def test_subprocess_imports_old_and_new_paths():
    root = Path(__file__).resolve().parents[2]
    code = ('from core.failure_fingerprint import make_fingerprint as old; '
            'from core.errors.fingerprint import make_fingerprint as new; '
            'assert old is new; assert old(ValueError("x")) == new(ValueError("x"))')
    # বাংলা: monorepo-তে `core.*` import-root হলো apps/ — subprocess-এ PYTHONPATH ছাড়া
    # চলত না (repo root-ও `from apps.…`-জাতীয় চেইনের জন্য লাগে)।
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(root), str(root / "apps"), str(root / "apps" / "core")]
        + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else [])
    )
    subprocess.run([sys.executable, '-c', code], cwd=root, check=True, env=env)
