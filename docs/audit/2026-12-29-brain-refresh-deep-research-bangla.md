# Brain Dataset Refresh — Deep Research: কীভাবে better → best করা যায়

_তারিখ: ২০২৬-১২-২৯ · ভিত্তি: run #8 (52549560551) local reproduction থেকে_
_পদ্ধতি: mined dataset (138 rows / 104 PRs) পুনরায় mine করে, দুইটি honest validation protocol-এ_
_মডেল-পরিবারের তুলনা (rules / Gaussian NB / hybrid text-NB / centroid / multinomial LR) এবং_
_recipe/calibration ablation — সব stdlib, কোনো বাইরের dependency নয়।_

> **সংক্ষেপে:** মডেল-ক্লাস বাধা নয় — **ডেটা ও label**-ই বাধা। তিনটি জিনিস সত্যিকারের লাভ
> দিয়েছে: (১) hand-template synthetic-এর বদলে **real-row bootstrap** (REVIEW recall
> 0.17→0.72 within-period CV-তে); (২) একক tail-split eval-এর বদলে **stratified + expanding-window CV**
> report-এ (deployment honesty: 0.84 বনাম 0.61 — temporal drift-ই আসল শত্রু);
> (৩) **OOF margin calibration** + gate-এ **sufficient-data** শর্ত (n_eval≥20)।
> বাকি বড় lever ডেটার: বেশি PR mine করা (`max_prs 300→600`) এবং upstream panel থেকে
> cohere-এর zero-signal veto দূর করা।

---

## ১. যাচাই (run #8 reproduction)

Artifact zip sandbox-এ download করা যায়নি (Azure blob host blocked), তাই পুরো pipeline
local-এ চালিয়ে (mine 300 PRs, augment 40) run #8-এর সব সংখ্যা হুবহু মিলিয়ে নেওয়া হয়েছে:
n_eval=8, agreement 75% (6/8), actionable 100% (6/6), outcome 100% (8/8), Gemini-teacher 5/5,
failure traces 31 (পরের re-mine-এ 32 — `failure_traces` mining loss নয়, brain-vs-panel
disagreement log)। Dataset: 138 rows (MERGE 60 / REVIEW 76 / CHANGES 2), pure cohere 67/67 REVIEW
(degenerate — বাদ), post-filter real train 62 (MERGE 54 / REVIEW 6 / CHANGES 2), eval 8।

## ২. Experiment design

দুটি protocol, সবসময় real rows-এই eval (synthetic শুধু train fold-এ):

- **Protocol A — stratified 5-fold ×3** (train-period real rows): recipe-এর আপেক্ষিক signal মাপে।
- **Protocol B — expanding window** (সব real rows, সময়ক্রমে train→ভবিষ্যৎ test): deployment-এর সত্য।

তুলনাগুলো: rules-v1, Gaussian-only, production hybrid (text_weight 0.5), text_weight sweep,
synthetic ∈ {template-40 (prod), bootstrap-10/20/40, none}, minority oversample ×3,
centroid classifier, hand-rolled multinomial LR (L2), churn-drop ablation, margin×temperature sweep।

## ৩. ফলাফল

### Protocol A (stratified CV) — agreement / REVIEW recall / clear-precision

| Variant | Agreement | REVIEW rec | clear_prec |
|---|---|---|---|
| rules-v1 | 0.726 | 0.00 | — (abstain 69%) |
| Gaussian+template40 | 0.850 | 0.00 | 0.86 |
| **Production hybrid template40** | 0.833 | **0.17** | 0.86–0.90 |
| Hybrid, synthetic ছাড়া | 0.801 | 0.61 | 0.90–0.92 |
| Hybrid, bootstrap40 | 0.828 | 0.67 | 0.92–0.94 |
| **Hybrid, bootstrap20** | 0.833 | **0.72** | 0.92–0.94 |
| Bootstrap40 + text_w 1.0 | 0.844 | 0.72 | 0.92–0.94 |
| Oversample REVIEW ×3 (synth ছাড়া) | 0.801 | 0.67 | 0.90–0.94 |
| Centroid (template40) | 0.855 | 0.00 | — |
| LR (synth ছাড়া) | 0.834 | 0.28 | — |

### Protocol B (expanding window, n=36 test) — agreement / REVIEW recall / clear-precision

| Variant | Agreement | REVIEW rec | clear_prec |
|---|---|---|---|
| rules-v1 | 0.667 | 0.00 | — |
| **Production hybrid template40** | **0.722** | 0.00 | 0.743 |
| Bootstrap10 | 0.722 | 0.00 | 0.743 |
| Bootstrap20/40 | 0.667 | 0.00 | 0.72 |
| Synthetic ছাড়া | 0.611 | 0.00 | 0.710 |
| Centroid / LR | 0.750 | 0.00 | — |

### Calibration sweep (Protocol B)

margin ∈ {0.20…0.65} × temperature ×{1,2,3}: **clear_n প্রায় অপরিবর্তিত (34–35/36)**,
precision ~0.74। কারণ: Gaussian posterior saturate করে (confidence ~95% ভুল row-তেও) —
fixed margin threshold কার্যত কাজ করে না।

### Univariate (REVIEW বনাম MERGE, train-period)

সবচেয়ে বিচ্ছিন্নকারী: `deletions` (d=1.69), `churn` (1.08), `test_ratio` (1.01),
`additions` (0.79), `workflow_touch` (0.66)। অনেক feature train-period-এ zero-variance
(secret_hits, ci_*, revert, docs_only…) — সেগুলোর শিক্ষা প্রায় পুরোটাই synthetic থেকে।

## ৪. সিদ্ধান্ত (evidence থেকে)

1. **Hand-template synthetic ক্ষতিকর ছিল** — REVIEW prototype বাস্তব বণ্টন থেকে দূরে বলে
   আসল REVIEW শিক্ষা চাপা পড়ছিল (0.61→0.17)। **Real-row bootstrap** (class-এ ≥3 real row
   থাকলে jittered copy; নইলে template fallback) Protocol A-তে স্পষ্ট জয়ী, B-তে template-এর
   সাথে tie (bootstrap10) — পার্থক্য ±2 rows, noise-স্তর। → **v12-তে bootstrap গৃহীত**।
2. **Temporal drift-ই মূল বাধা।** Stratified 0.84 বনাম expanding 0.61; ভবিষ্যতের REVIEW
   অতীতের REVIEW দিয়ে predict হয় না (panel label-এ cohere veto + বণ্টন বদল)। একক
   tail-split (n=8) এই drift মাপতেই পারে না। → report-এ **দুই CV block** যোগ; gate-এ
   **sufficient-data** (n_eval≥20, per-class≥2)।
3. **Posterior saturation সত্যি, কিন্তু OOF calibration-এ ধরা যায়।** Stratified OOF-এ
   precision 0.94 @ margin 0.20 (coverage 0.81) — run #8 ডেটায় chosen=0.20; expanding-এ
   একই threshold-এর precision 0.68 সেটা report-এ স্বচ্ছ। → **OOF margin calibration**
   artifact-এ (`margin_threshold` + grid report)।
4. **Model class বদলানো লাভ দেয়নি** — LR/centroid REVIEW recall 0–0.28, agreement-এ
   marginal। NB hybrid-ই থাক; text_weight 0.5 অপরিবর্তিত (1.0-এর পক্ষে A, বিপক্ষে B — noise)।
5. **CHANGES/CLOSE real ডেটা প্রায় শূন্য** (2 / 0 rows) — recall gate বর্তমানে vacuous।
   Secret-row শিক্ষা template fallback-এই থাকুক যতক্ষণ real secret row জমে না।

## ৫. Roadmap (better → best)

| ধাপ | কাজ | Lever |
|---|---|---|
| ✅ এখন (v12) | Bootstrap synthetic, CV report, OOF margin calibration, sufficient-data gate, `max_prs 600` | measurement + recipe |
| P1 (data) | মাসিক refresh জমতে দিন; expanding-CV trend দেখুন — REVIEW recall উঠছে কিনা সেটাই আসল KPI | সময় + volume (~2× rows) |
| P1 (upstream) | `llm_vendor_pool`-এ cohere panel থেকে সরানো/ভোট downweight — panel REVIEW label decontamination (সবচেয়ে বড় একক lever) | label quality |
| P2 (data) | row ≥500 হলে: outcome-weighted training (merged-হওয়া REVIEW row-এর weight কমানো), LR+text ensemble পুনঃমূল্যায়ন | supervision |
| P2 (calibration) | shadow telemetry (`pr_review_shadow`) জমলে সেখানে isotonic-ধাঁচের calibration — gate-এর বাইরে live precision মাপ | serving safety |
| P3 (enable) | expanding-CV clear-precision ≥0.90 টানা 2 মাসে + sufficient_data → তখনই `BRAIN_TRIAGE_NB_MODEL` shadow→clear-skip | সিদ্ধান্ত |

## ৬. সৎ সীমা

- সব সংখ্যাই ছোট নমুনায় (train real 62, eval 8, expanding test 36) — variant-পার্থক্য
  ±2 rows-এর মধ্যে হলে noise ধরা হয়েছে, সিদ্ধান্ত নেওয়া হয়নি।
- Expanding-window test-এ 2টি panel-contaminated REVIEW row আছে (v11-এ eval-এ ইচ্ছাকৃতভাবে
  রাখা) — এগুলো REVIEW recall-কে কঠিন করে; তবু সৎ measurement-ই কাম্য।
- Bootstrap jitter-এর σ (0.18 count / 0.08 ratio) এই dataset-এই tune করা হয়নি —
  বেশি ডেটা হলে per-class jitter cross-validation দিয়ে বাছুন।

## ৭. v13 বাস্তবায়ন (roadmap-এর P1/P2 code items)

- **Panel decontamination (শিপড):** `aggregate()`-এ tie হলে strictest (REVIEW) জেতে —
  cohere-এর constant-REVIEW ভোট তাই 2-voter panel-এ veto ছিল। মাপা প্রমাণের ভিত্তিতে
  cohere lane `llm_vendor_pool` থেকে সরানো হয়েছে (direct + catalog `:free` দুটোই বাদ):
  pure row 67/67 REVIEW, discriminative signal শূন্য। অন্য vendor-সমৃদ্ধ pool-এ ক্ষতি নেই।
- **Outcome-weighted training — measured negative, deferred:** (label,outcome) disagree
  row-এ weight 0.5/0.25 দিয়ে দুই protocol-এই **হুবহু একই predictions** (62 train row-তে
  10 disagree, bootstrap-এর নিচে ডুবে যায়)। ⇒ এখন implement করলে dead complexity;
  trigger: real train rows ≥500 হলে পুনঃমূল্যায়ন।
- **Shadow calibration (শিপড):** `brain_shadow_report.summarize()`-এ এখন প্রতি
  model_version-এ `clear_precision` (tier=clear হলে panel সত্যিই MERGE বলত কিনা) এবং
  confidence-bin calibration (0–54/55–69/70–84/85–100) — live shadow ডেটায়
  panel-skip নিরাপত্তা মাপা যাবে।
- **Trend visibility (শিপড):** refresh workflow এখন gate/CV/calibration সারাংশ job page-এ
  লেখে; artifact retention 30→90 দিন (মাসিক trend-এর জন্য আগের run ধরে রাখা)।
- **বাকি (সময়ের কাজ):** মাসিক refresh-এ expanding-CV trend ও shadow clear-precision
  জমতে দেওয়া; দুটোই ≥0.90 টানা এলে তবেই NB enable (P3)।
