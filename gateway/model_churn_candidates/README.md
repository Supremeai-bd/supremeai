# Model-bump candidate artifacts (token-churn gate, #1662)

A PR that changes a selection slot (`default`, `fast`, `coding`, `vision`) of
an existing provider in [`../model_registry.json`](../model_registry.json) is a
**model bump**. Tier 1 runs
`python gateway/model_churn_gate.py --diff-check --base-ref <PR base>` and
blocks the PR unless, for every `(new model, replaced model)` pair:

1. this folder has a candidate artifact (any `*.json` file name; suggested
   `<new-model-id>.json`):

   ```json
   {
     "model_id": "<new model id>",
     "baseline_id": "<replaced model id>",
     "output_tokens": 0,
     "diff_files_changed": 0,
     "task_set_id": "<same golden task set as the baseline entry>",
     "quality_comparison": {"quality_score": 0.0}
   }
   ```

2. [`../model_churn_baseline.json`](../model_churn_baseline.json) has a
   measured entry for the replaced model on the same task set, and
3. the candidate stays within budget (output tokens ≤ +30 %, diff churn ≤ 2×)
   **or** its `quality_comparison.quality_score` is ≥ the baseline's.

The gate never runs models and never invents numbers: missing evidence blocks.
Fallback-chain edits, new providers and removed slots are reported, not gated.
`--check` (fast guard lane) re-evaluates every artifact here on each run.

বাংলা: মডেল বদলের PR-এ নতুন মডেলের মাপা টোকেন/ডিফ সংখ্যা এই ফোল্ডারে JSON হিসেবে দিন, আর
পুরোনো মডেলের মাপা baseline ledger-এ রাখুন — প্রমাণ না থাকলে gate PR আটকাবে।
