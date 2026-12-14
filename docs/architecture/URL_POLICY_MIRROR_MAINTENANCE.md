# URL policy mirror maintenance (#2297)

`core/url_policy.py` is the existing canonical SSRF policy; `browser/url_policy.py` is its required byte-identical copy because the browser image builds with `dockerContext: browser`. This change does not move either module, change imports, change network policy or alter deployment configuration. The existing `tests/test_url_policy_single_source.py` remains the parity guard.

After an intentional, reviewed canonical policy change:

```sh
python scripts/ops/sync_url_policy_mirror.py         # read-only; exits 1 on drift
python scripts/ops/sync_url_policy_mirror.py --write # explicit local copy
python -m pytest -q -o filterwarnings= tests/ops/test_sync_url_policy_mirror.py tests/test_url_policy_single_source.py
```

The tool copies bytes only, preserves the mirror file mode, refuses missing files and final-component symlinks, and uses atomic replacement. Review the resulting diff: syncing a policy does not approve or validate its security semantics. The command is not a CI bypass and is never run automatically in production. Changes to the browser build context or additional consumers require separate review; this utility is not a general shared-package migration.

Rollback: revert the tool, its tests and this documentation; the existing mirrored runtime files and parity tests remain unchanged.
