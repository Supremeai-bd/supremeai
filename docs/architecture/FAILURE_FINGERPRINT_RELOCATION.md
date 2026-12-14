# Failure fingerprint error-domain relocation (#2297)

The implementation of `core.failure_fingerprint` now lives at `core.errors.fingerprint`; the historic module remains as a compatibility re-export of `make_fingerprint` and `_normalize_message`. The three known production callers use the new path. The algorithm is unchanged; fingerprints still include the exception's traceback filename and function. The compatibility module's function objects now report the new defining module: code depending on function `__module__`, monkeypatching the old module's private globals, or serializing by the old module name should be reviewed before merge.

The Core Dockerfile copies the complete core tree, including `errors/`, into its `core` package. A real image build and deployed integration checks have not been performed. No browser/edge runtime or public sync changes are part of this relocation. Generated layout baseline/map were refreshed because import provenance changed; the compatibility shim remains a flat root module, so flat-module count has not yet decreased.

Local validation:

```sh
python -m pytest -q -o filterwarnings= tests/ops/test_failure_fingerprint_relocation.py
python scripts/ci/module_layout_guard.py --check
python -m compileall -q core/errors/fingerprint.py core/failure_fingerprint.py
```

The existing `core/tests/core/test_reliability_plane.py -k test_failure_fingerprint` could not run locally: collection failed because dependencies including `fastapi`, `sqlalchemy` and `pydantic_settings` were missing. This is not a pass; run it in the full CI environment.

Rollback: revert this branch as a unit (implementation, compatibility module, callers, generated map/baseline, tests and documentation). Do not remove the old path until downstream consumers have been audited.
