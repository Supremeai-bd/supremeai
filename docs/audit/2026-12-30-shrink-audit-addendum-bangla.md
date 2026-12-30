# Shrink Audit Addendum — dead-33 correction (AST import-graph)

**তারিখ:** 2026-12-30 · **Context:** Verified audit (PR #3107) ও plan-comparison-এর পর Batch-0/1 execution-এর সময় সত্য উদঘাটন।

## সংশোধন: "closure-dead 33" ভুল ছিল

String-pattern closure (basename/path substring) দিয়ে পাওয়া 33টি "dead" স্ক্রিপ্টের মধ্যে **31টিই আসলে live**। Pattern পদ্ধতি যে ৭টি reference-শ্রেণি মিস করেছে:

1. Sibling bare import — একই ডিরেক্টরির স্ক্রিপ্ট `from sibling import X` / `import sibling` (sys.path-এ স্ক্রিপ্টের নিজের ডিরেক্টরি)
2. `lib.`-prefixed import — `ops/` sys.path-এ (`from lib.auto_adaptive import ...`)
3. Relative import — `from .sibling import ...`, `from . import sibling`
4. `.github/scripts/*.py` intermediary — যেমন platform_deep_audit → cloudflare_accounts (workflow থেকে platform_deep_audit কল হয়)
5. Shell executor/importer — `.sh` ফাইল `python3 ops/...py` চালায় বা ভেতরে heredoc-python import করে (atomic_claim.sh, next_claimable.sh)
6. Pre-commit entry — `.pre-commit-config.yaml`-এর hook (`check_ci_failures.py --warn-only`)
7. Constitution reference — `.github/constitution/rules.yml`-এর `manager_script`/`schema_module` (mark_branch_state, task_contract_schema)

উদাহরণ (সবগুলোই live প্রমাণিত): `smart_common` (~199 স্ক্রিপ্টের SSOT), `label_github_io` (৭টি importers), `_ci_cli_helpers` (৬টি), `duplicate_logic_detector` (detect_new_duplicates থেকে), `capture_impact_failure`/`pr_impact_context` (ai_pr_review থেকে), `cve_guard_common` (CVE guard পরিবার), `free_tier_*` (free_tier_watch থেকে)।

## AST harness-এর সত্য (ops/ci/shrink_closure_check.py)

Import-graph closure (AST + literal-path + shell edges, seeds = workflows/actions/Makefile/manual_tools/pre-commit/constitution/AGENTS/config) অনুযায়ী মাত্র **২টি** ops স্ক্রিপ্টের production import-path নেই:

| স্ক্রিপ্ট | লাইন | অবস্থা |
|---|---|---|
| `ops/ops/auto_doctor.py` | 443 | **সম্পূর্ণ dead** (একমাত্র referrer tests/test_auto_doctor_share.py; README diagram-এও "dead" class) → Batch 1-এ retire |
| `ops/tower/work_queue_query_reference.py` | 197 | **Test-only** (referrer tests/test_s05_unified_queue.py-এর 28টি qref ব্যবহার; পূর্বের loader bridge_landing_watchdog আর নেই) → test-surgery সিদ্ধান্তসহ Batch 2-এ ধরা হবে |

এছাড়া follow-up ফ্ল্যাগ: `ops/orchestrator/auto_budget_guardian.py` periodic_task_scheduler থেকে computed path-এ subprocess হয়, কিন্তু path-এ পুরনো `scripts/` prefix আছে (#2567 rename-এর পর stale) — repoint বা retire সিদ্ধান্ত আলাদা করে নিতে হবে।

## সংশোধিত প্রত্যাশা

- Cat-1 immediate সাশ্রয়: 33 ফাইল/8,759 লাইনের বদলে **1 স্ক্রিপ্ট + 1 টেস্ট (543 লাইন)** — ছোট কিন্তু প্রমাণিত।
- আসল shrink এখন Batch 2 (টেস্ট মার্জ, def-count invariant 16,700) ও Batch 3 (guard boilerplate dedup) থেকে আসবে — প্রতিটি ধাপে এই harness-এর closure proof বাধ্যতামূলক।
- Baseline (docs/audit/2026-12-30-shrink_baseline.json): def_total, def_excl_tests_ci, known-dead তালিকা; `--check` নতুন dead বা def-ঘাটতি পেলে fail করে।
