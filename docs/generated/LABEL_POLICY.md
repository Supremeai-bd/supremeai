# লেবেল নীতি (generated) — সম্পাদনা করবেন না

> এই ফাইল `config/labels.yml` থেকে `scripts/ci/generate_label_policy.py` দিয়ে
> তৈরি। হাতে বদলালে `--check` ব্যর্থ হবে। বদলাতে চাইলে SSOT বদলান।

* মোট লেবেল: **65**
* অবস্থা: dead **19** · live **41** · retired **5**

## অক্ষ `area` — একাধিক বৈধ

কোন সাবসিস্টেম।

| লেবেল | অবস্থা | কর্মী | নোট |
|---|---|---|---|
| `area:architecture` | live | human |  |
| `area:backend` | live | human |  |
| `area:ci` | live | human |  |
| `area:deploy` | live | human |  |
| `area:frontend` | live | human |  |
| `area:gateway` | live | human |  |
| `area:intelligence` | live | human |  |
| `area:mcp` | live | human |  |
| `area:security` | dead | human |  |

## অক্ষ `bridge` — একাধিক বৈধ

দুই রিপোর মধ্যে হস্তান্তরের অবস্থা।

| লেবেল | অবস্থা | কর্মী | নোট |
|---|---|---|---|
| `bridge:landed` | dead | ci |  |
| `bridge:queued` | dead | ci | issue_template_guard.LABEL_PASS-এ আছে, কিন্তু কেউ লেখে না |
| `bridge:verified-submitter` | dead | ci |  |

## অক্ষ `claim` — ঠিক একটি

কে এই ইস্যুতে এখন কাজ করছে।

| লেবেল | অবস্থা | কর্মী | নোট |
|---|---|---|---|
| `status:claimed` | live | ci |  |
| `status:in-progress` | dead | ci | claim_lease-এ ১৮টি কোড-রেফ; ১টি খোলা ইস্যুতে টিকে আছে |
| `status:unclaimed` | live | ci |  |

**নিষেধ `has-pr-implies-not-unclaimed`** — `has-pr` থাকলে `status:unclaimed` নিষিদ্ধ।

> has-pr থাকলে status:unclaimed থাকতে পারবে না — অন্তত status:claimed অথবা একজন assignee লাগবে।

## অক্ষ `claim_note` — একাধিক বৈধ

claim-এর সহায়ক নোট।

| লেবেল | অবস্থা | কর্মী | নোট |
|---|---|---|---|
| `claim:expiry-note-pending` | dead | ci |  |

## অক্ষ `grouping` — একাধিক বৈধ

একসাথে মোকাবিলা করার গ্রুপ (ক্রমের সীমা নয়)।

| লেবেল | অবস্থা | কর্মী | নোট |
|---|---|---|---|
| `group:*` | - | - | মানসহ |
| `group:pipeline-failures` | live | ci |  |
| `group:step-1` | live | ci |  |

## অক্ষ `handoff` — একাধিক বৈধ

কোন ভূমিকার কাছে কাজ হস্তান্তর।

| লেবেল | অবস্থা | কর্মী | নোট |
|---|---|---|---|
| `handoff:coder` | dead | ci |  |
| `handoff:platform` | dead | ci |  |

## অক্ষ `kind` — ঠিক একটি

কাজের ধরন (মানুষের type ও system type একই অক্ষ)।

| লেবেল | অবস্থা | কর্মী | নোট |
|---|---|---|---|
| `type:blocker` | dead | human |  |
| `type:bug` | live | human |  |
| `type:discovery` | dead | human |  |
| `type:docs` | live | human |  |
| `type:epic` | live | human |  |
| `type:feature` | live | human |  |
| `type:ledger` | live | ci | claim/PR-অক্ষ থেকে বাদ — ledger ইস্যু কেউ claim করে না |
| `type:maintenance` | live | human |  |
| `type:platform-alert` | dead | ci |  |
| `type:reliability` | dead | human |  |
| `type:security` | live | human |  |

## অক্ষ `pr_state` — একাধিক বৈধ

এই ইস্যুর জন্য কোনো PR খোলা আছে কি না।

| লেবেল | অবস্থা | কর্মী | নোট |
|---|---|---|---|
| `has-pr` | live | ci |  |
| `no-pr` | live | ci |  |

## অক্ষ `priority` — ঠিক একটি

কাজের জরুরি মাত্রা।

| লেবেল | অবস্থা | কর্মী | নোট |
|---|---|---|---|
| `P0-critical` | dead | human | ১৩টি কোড-রেফ — মোছা যাবে না, ব্যবহারযোগ্য করতে হবে |
| `P1-high` | live | human |  |
| `P1-major` | retired | human | ২টি খোলা ইস্যুতে আছে; P1-high-এ alias |
| `P2-medium` | live | human |  |
| `P3-low` | dead | human |  |

## অক্ষ `queue` — একাধিক বৈধ

PR-এর ব্যর্থতা/অপেক্ষার অবস্থা (queue_* আর hold_* একই অক্ষ)।

| লেবেল | অবস্থা | কর্মী | নোট |
|---|---|---|---|
| `hold:ci-failed` | live | ci |  |
| `hold:fold-conflict` | dead | ci |  |
| `hold:merge-conflict` | live | ci |  |
| `hold:needs-fix` | live | ci | ১৭টি কোড-রেফ — আসল ক্যানন |
| `hold:owner-review` | live | ci |  |
| `queue:batch-host` | dead | ci |  |
| `queue:ci-failed` | retired | ci |  |
| `queue:consolidated` | dead | ci |  |
| `queue:merge-conflict` | retired | ci |  |
| `queue:needs-fix` | retired | ci | ৬টি কোড-রেফ — কোড আপডেট না করে মোছা যাবে না |
| `queue:needs-owner-review` | retired | ci |  |
| `queue:rank-1` | live | ci |  |
| `queue:rank-2` | live | ci |  |
| `queue:rank-3` | live | ci |  |
| `queue:rank-4` | live | ci |  |
| `queue:rank-5` | live | ci |  |
| `queue:rank-6` | dead | ci |  |

## অক্ষ `risk` — একাধিক বৈধ

পরিবর্তনের ঝুঁকি।

| লেবেল | অবস্থা | কর্মী | নোট |
|---|---|---|---|
| `risk:*` | - | - | মানসহ |

## অক্ষ `seq` — একাধিক বৈধ

পুরো backlog-এ ক্রম — গ্রুপে সীমাবদ্ধ নয়।

| লেবেল | অবস্থা | কর্মী | নোট |
|---|---|---|---|
| `seq:*` | - | - | মানসহ |

## অক্ষ `system` — একাধিক বৈধ

মেশিন-নিয়ন্ত্রিত ক্রস-কাটিং সংকেত।

| লেবেল | অবস্থা | কর্মী | নোট |
|---|---|---|---|
| `audit:finding` | live | ci |  |
| `auto-sync` | live | ci |  |
| `ci-failure` | live | ci |  |
| `cross-repo-mirror` | live | ci |  |
| `pipeline-failure` | live | ci |  |
| `possible-duplicate` | dead | ci |  |
| `vulnerability` | live | ci |  |

## alias (একই অর্থে দুই নাম নিষিদ্ধ)

| লেখা হয় | ক্যানন |
|---|---|
| `bug` | `type:bug` |
| `documentation` | `type:docs` |
| `enhancement` | `type:feature` |
| `maintenance` | `type:maintenance` |
| `p1-major` | `P1-high` |
| `queue:ci-failed` | `hold:ci-failed` |
| `queue:merge-conflict` | `hold:merge-conflict` |
| `queue:needs-fix` | `hold:needs-fix` |
| `queue:needs-owner-review` | `hold:owner-review` |
| `type:documentation` | `type:docs` |

## অবসরপ্রাপ্ত লেবেল

| অবসর | উত্তরসূরি | কোড-রেফ |
|---|---|---|
| `P1-major` | `P1-high` | 4 |
| `queue:ci-failed` | `hold:ci-failed` | 6 |
| `queue:merge-conflict` | `hold:merge-conflict` | 3 |
| `queue:needs-fix` | `hold:needs-fix` | 6 |
| `queue:needs-owner-review` | `hold:owner-review` | 2 |

## ডেড লেবেল (০ ব্যবহার, কিন্তু কোড-রেফ আছে — মোছা যাবে না)

| লেবেল | কোড-রেফ | নোট |
|---|---|---|
| `P0-critical` | 13 | ১৩টি কোড-রেফ — মোছা যাবে না, ব্যবহারযোগ্য করতে হবে |
| `P3-low` | 10 |  |
| `area:security` | 0 |  |
| `bridge:landed` | 0 |  |
| `bridge:queued` | 0 | issue_template_guard.LABEL_PASS-এ আছে, কিন্তু কেউ লেখে না |
| `bridge:verified-submitter` | 0 |  |
| `claim:expiry-note-pending` | 0 |  |
| `handoff:coder` | 0 |  |
| `handoff:platform` | 0 |  |
| `hold:fold-conflict` | 0 |  |
| `possible-duplicate` | 0 |  |
| `queue:batch-host` | 0 |  |
| `queue:consolidated` | 0 |  |
| `queue:rank-6` | 2 |  |
| `status:in-progress` | 18 | claim_lease-এ ১৮টি কোড-রেফ; ১টি খোলা ইস্যুতে টিকে আছে |
| `type:blocker` | 0 |  |
| `type:discovery` | 0 |  |
| `type:platform-alert` | 0 |  |
| `type:reliability` | 0 |  |
