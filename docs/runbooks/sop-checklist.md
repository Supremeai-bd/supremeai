# SOP Checklist — verification-related change merge করার আগে

> কেন: `ops/ci/sop_checklist.py` এই checklist-এর machine ধাপগুলো চালায়।
> মানবিক ধাপগুলো (owner সিদ্ধান্ত, secrets) machine দিয়ে যাচাই হয় না —
> সেগুলো আলাদা করে চিহ্নিত।

## Machine ধাপ (runner চালায়)

| # | ধাপ | Probe | Pass মানে |
|---|---|---|---|
| 1 | Agent catalog fresh | `generate_agent_catalog.py --check` | committed catalog-এর সঙ্গে ops/Tower/registry surface মেলে |
| 2 | Surface manifest | `repo_surface_manifest.py --check` | workflow/lockfile/script surface-এ drift নেই |
| 3 | CLI registry | `cli_registry_check.py --check` | manual_tools.yml-এর path/command গুলো disk-এ আছে |
| 4 | Triage gate demo | `failure_triage.py` gate | pass/kill/chain/downgrade 4 outcome সঠিক |
| 5 | Guardian JSON purity | guardian `--json --check` | stdout খাঁটি JSON (human লাইন stderr-এ) |
| 6 | Labs JSON contract | `verification_labs.py` run-labs | run-mode tool গুলো বৈধ JSON ফেরত দেয় |

চালান: `python3 ops/ci/sop_checklist.py --fail-on-fail` (exit 1 যদি কোনো ধাপ fail হয়)।
Agent-দের জন্য: `python3 ops/ci/sop_checklist.py --json`।

## মানবিক ধাপ (machine যাচাই করে না)

- [ ] PR-এ `Closes #N` ব্যবহার করা হয়েছে কিনা (Refs নয়) — issue auto-close-এর জন্য
- [ ] নতুন ops script হলে `manual_tools.yml`-এ entry + catalog regen (`--write`) commit-এ আছে কিনা
- [ ] generated artifact বদলালে manifest regen করা হয়েছে কিনা
- [ ] কোনো secret/.env/agentic token diff-এ নেই কিনা (secret-hygiene guards)
- [ ] Tower-push slice হলে প্রতিটি ফাইলের blob MATCH নিশ্চিত করা হয়েছে কিনা
- [ ] CI guard workflow-তে terminal `warning-summary` job আছে কিনা (নতুন workflow হলে)
- [ ] Twins manifest (`ci-parity-twins.json`) প্রযোজ্য twin ফাইলের সঙ্গে আপডেট করা হয়েছে কিনা

## Fail হলে

1. Catalog drift → `python3 ops/ci/generate_agent_catalog.py --write` চালিয়ে regenerated ফাইল commit করুন
2. Surface drift → `python3 ops/ci/repo_surface_manifest.py --write` একইভাবে
3. Registry error → manual_tools.yml-এর ভাঙা path/command ঠিক করুন (`cli_registry_check.py --format md` বিস্তারিত দেখায়)
4. Guardian JSON purity fail → guardian-এর human print গুলো `say()`/stderr-এর পেছনে নিন (P0 pattern)
5. Triage gate demo fail → `tests/ci/test_failure_triage.py`-এর gate test দিয়ে regression ধরুন

## সংশ্লিষ্ট

- `ops/ci/verification_labs.py` — সব guard/triage tool-এর health probe (scan labs দুটি JSON-contract gap দেখিয়েছে: `module_layout_guard`, `pr_ci_runs`)
- `ops/ci/artifact_preview.py` — বড় generated artifact-এর capped preview
- `docs/runbooks/manual_tools.yml` — ops CLI registry SSOT
