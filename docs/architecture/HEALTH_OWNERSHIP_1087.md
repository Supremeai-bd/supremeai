# HEALTH Cluster Ownership & Bounded Convergence Order (#1087)

> প্রমাণ-ভিত্তিক একক সত্য — probe return-shape inventory + root-risk evidence + ধাপভিত্তিক
> convergence ক্রম। চুক্তি-টেস্ট: `core/tests/core/health/test_probe_shape_contract_1087.py`।
> Snapshot: main `0dc60f5` · 2026-12-04 · agent paykaribazaronline

## ১. মডিউল-মালিকানা (AST/grep-ভেরিফাইড, #1281-পরবর্তী)

| মডিউল | রোল | স্ট্যাটাস-ভোকাবুলারি | রায় |
|---|---|---|---|
| `core/health_check.py` (৫৩৫) | `ComprehensiveHealthChecker` — ভারী ব্যাপক চেক; `check_all` overall: unhealthy > degraded > healthy | **canonical `HealthStatus`** (core/contracts/canonical_status.py — #1096/#1032 ফিক্স ধারাবাহিকতা) | রাখা |
| `core/health/health_monitor.py` (১৬৭) | `HealthMonitor` singleton — Prometheus export, `get_system_metrics` aggregate (CPU/mem-threshold) | literal `"healthy"/"degraded"` — canonical value-এর সাথে মিল (contract-পিন) | রাখা; convergence পরের slice |
| `core/health/health_probes.py` (২২৯) | primitive প্রোব (redis dual-path #706, database, external) | primitive `"up"/"down"/"unconfigured"` — দুই-স্তর চুক্তি | রাখা |
| `core/health/health_routes.py` | HTTP স্তর | canonical (routes contract tests আছে) | রাখা |
| `core/health/self_healer.py` + `proactive_healer.py` | দুই মডেল: event-driven HITL বনাম tier-based auto-retry | — | **merge অনিরাপদ** (Dec 3 deep-dive); convergence পরের slice-এ |
| `core/_monitoring_legacy.py` | — | — | **DISCARD সম্পন্ন — PR #1281 merged** (৪৭৩ লাইন → `core/monitoring/request_metrics.py` + ২ latent-bug ফিক্স) |

## ২. Probe return-shape inventory (regression-পিনড)

| প্রোব | Shape | স্ট্যাটাস-মান | বিশেষ চুক্তি |
|---|---|---|---|
| `probe_redis_direct` | `{path, status, latency, reason?}` | up/down | chaos-fault আগে; client-বিহীন → down+"Not initialized" |
| `probe_redis_rest` | `{path, status, latency, reason?}` | up/down/**unconfigured** | #706: ক্রেডেনশিয়াল আলাদা, স্বাধীন রিপোর্ট |
| `probe_redis` | `{status, latency, used_path, direct, rest, reason?}` | হট-পাথ-মিলয়া | overall = `REDIS_HOT_PATH` পাথের সাব-ফলাফল |
| `probe_database` | `{status, latency}` | **up (সর্বদা)** | placeholder `pass` (২০৫-২০৯) |
| `probe_external_api` | `{status, latency}` | up/down | 401/403-ও up — নেটওয়ার্ক-গেটওয়ে যথেষ্ট (docstring নীতি) |
| HealthMonitor custom-probe error | `{"status": "error", "message"}` | error | aggregate ছোঁয় না |

## ৩. Root-risk evidence — pinned documented limitations (আচরণ-পরিবর্তন owner-অনুমোদনে)

1. **`is_ready()` unconditional True** — degraded-এও True (`health_monitor.py:139-144`; বিদ্যমান `test_is_ready_degraded`-ও পিন করে)। K8s readiness-অর্থ বদলালে deployment-প্রভাব — owner সিদ্ধান্ত।
2. ✅ **Aggregate probe-অন্ধ — FIXED (#1525 merged)**: probe dict-এ `status` non-healthy/unknown হলে aggregate+gauge degraded; status-বিহীন payload (Tier8 diagnostics) aggregate ছোঁয় না — contract-টেস্ট আপডেট পিন করে।
3. **`probe_database()` placeholder-up** — db-অনুপস্থিতেও up (`health_probes.py:205-209`)। Supabase-যাচাই আসল করতে হলে probe-লেখা আলাদা acceptance।
4. Vocabulary দুই-স্তর: primitive (`up/down/unconfigured`) বনাম canonical (`HealthStatus`) — ম্যাপিং `up→healthy, down→unhealthy` doc-চুক্তি; `is_healthy` = canonical fail-closed predicate (#1525 থেকে)।

## ৪. Bounded convergence order (সর্বশেষ preflight-অনুমোদিত)

1. ✅ **probe-shape inventory + regression tests** — এই slice
2. ✅ **canonical-status aggregate agreement** — `check_all` overall-নিয়ম পিন + ভোকাবুলারি drift-guard
3. ⬜ healer convergence + exactly-once dedup tests — আগে importer-trace evidence (৯ importer)
4. ⬜ legacy delete — **#1281-এ সম্পন্ন**; অবশিষ্ট নেই

`health_check` ↔ `health_monitor` wholesale merge ধাপ ৩-এর পরে পুনর্মূল্যায়ন হবে — Prometheus duplicate-metric registration ঝুঁকি (deep-dive evidence) আগে মোকাবিলা দরকার।
