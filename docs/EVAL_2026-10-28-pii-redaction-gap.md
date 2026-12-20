# PII Redaction Gap — Evaluation Dossier (R36 / #1784 lineage)

> **Provenance:** original evaluation 2026-10-28. This file was absent from the
> tree after the 2026-10→12 history/docs churn; reconstructed 2026-12-20 from
> the executable evidence that survived in-repo
> (`scripts/ci/pii_redaction_gap_probe.py`, `tests/test_pii_redaction_gap_probe.py`).
> Claims below are limited to what that evidence pins.

## Contract under test

`core.contracts.redaction.redact()` — the ~647-byte **dict-key-regex** contract:

- **Key tier:** dict keys that look secret-bearing (`api_key`, `token`, …) →
  value replaced with `[REDACTED]`. Control lane, always must hold.
- **Value tier:** secrets under innocent keys (e.g. `note`) and free-text
  entities were **outside** the regex contract when first measured — that was
  the documented gap.

## Lane state (hermetic fixtures, `--self-test`)

| Lane | Planted | Survived **2026-12-20** | Notes |
|---|---|---|---|
| web-research free text | 5 | **2** | email / phone / IBAN now **redacted** (entity extraction landed); **person name + street address still survive** |
| browser DOM text | 2 | **0** | fully redacted |
| tenant payload — value-side secret under innocent key | 1 | **1** | key-tier contract: value-side still passes through **by design** |
| evidence dict, proper secret keys (control) | 0 | 0 | key tier redacts — control green |
| benign free text (control) | 0 | 0 | no false positives |

## State history

- **2026-10-28 (original):** gap was total for free-text entities — the
  original self-test pinned `web-research 5/5 survived`, `DOM 2/2 survived`,
  value-side `1/1 survived` (extracted from the pre-update asserts).
- **2026-12-20 (partial closure):** table above. Pinned bidirectionally by
  `tests/test_pii_redaction_gap_probe.py::test_gap_premise_holds_end_to_end`
  and the probe's `--self-test` — **any** change in either direction fails
  those tests to force an update here.

## Rollout contract

- The probe is **REPORT-ONLY** (`exit 0` even while a gap exists) — evidence
  tooling, not an enforcement gate (`test_probe_is_report_only` pins this).
- Remaining open surface: person name, street address, value-side secrets
  under innocent keys. Closing them = update this dossier + flip the pins.

Refs #1784 (evaluation PR), #2081 (fixture audit), #2375 (known-red zero-debt slice)
