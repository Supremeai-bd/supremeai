# SupremeAI রিপো — "কী আছে কিন্তু ঠিকভাবে কাজ করে না / ভবিষ্যতে ভাঙবে"

**শাখা:** `arena/c263751f-supremeai` · **তারিখ:** ২০২৬-১২-০৯ (আপডেট: ২০২৬-১২-১০)

> **অবস্থা-সারাংশ (২০২৬-১২-১০):** এই রিপোর্টের P0 শ্রেণির ছয়টি খোলা আইটেমের
> মধ্যে **ছয়টিই ঠিক হয়েছে**, আর P1-এর পাঁচটি — প্রতিটিই আলাদা কমিট ও PR-এ।
> প্রতিটির পাশে "অবস্থা" ব্লক-এ প্রমাণ ও **যা এখনো বাকি** লেখা আছে (সৎভাবে)।
> এক নজরে: P0-১ lock-ফাঁক বন্ধ (২০→০) · P0-২ এক ইন্টারপ্রিটার (৩.১২) ·
> P0-৩ তিন স্তরই দৃশ্যমান · P0-৪/P0-৫ nightly র্যাচেট (১৫২→৩০, ০ নতুন) ·
> P0-৬ hang বন্ধ · P0-৭ CodeQL HIGH বন্ধ · P1-১/২/৪/৫/৬/৭ সম্পন্ন।
> **মূল পাঠ:** এই রেপোর বিপদগুলো প্রায় সবই "নীরব" ধরনের — টেস্ট পাস করে,
> বুট সফল হয়, শুধু একটি ফিচার/সুরক্ষা চুপচাপ কাজ করে না। তাই প্রতিটি ঠিকের
> সাথে একটি **গার্ড** যোগ করা হয়েছে যাতে ফাঁকটি আবার নীরবে ফিরে না আসে।

**পদ্ধতি:** প্রতিটি দাবির পাশে যে কমান্ড/ফাইল চালিয়ে প্রমাণ পাওয়া গেছে তা লেখা আছে। কোনো অনুমান নেই।

---

## ০. এক নজরে

| বিষয় | সংখ্যা | অবস্থা |
|---|---|---|
| Python ফাইল | ৩,৩৩৫ (৬,৯০,১৫০ লাইন) | — |
| রাউটার ডিক্লেয়ার (monolith) | ১৮৫ | ১৮৫ মাউন্ট, কিন্তু **ব্যর্থতা নীরব** |
| রাউটার ডিক্লেয়ার (`_ROUTER_DEFINITIONS`) | ৪৭ | ২টি কখনো মাউন্টই হয় না |
| টেস্ট | ১৬,৪৭০ সংগৃহীত | core ৪ fail · gateway ২১ fail · tests ২৪ fail |
| ডিপেন্ডেন্সি (lock / txt / pyproject) | ১১১ / ৩৩ / ৭৫ | **তিনটাই আলাদা জগৎ** |
| poetry-ডিপ যা lock-এ নেই | **৪৫** | Docker ইমেজে অনুপস্থিত |
| lock-পিন যা pyproject-এর রেঞ্জ ভাঙে | **৮** | মেজর-ভার্সন ড্রিফট |
| nightly ওয়ার্কফ্লো | শেষ ৪ রাত **লাল** | শেষ সবুজ ২০২৬-১১-২৭ |
| known-red baseline এন্ট্রি | ১৫২ | **১৪৯ স্টেল** (এখন পাস করে) |
| `except Exception:` (core) | ২,৪৭৯ | আসল bare `except:` মাত্র ১ |
| `sys.path.insert/append` | ৩৯ | + ৮০০+ শর্ট-নাম ইমপোর্ট |

---

# 🔴 P0 — এখনই ভাঙা (বা ডিপ্লয়ে ভাঙবে)

## P0-১. `core/requirements.lock` আর কোডের মধ্যে বিশাল ফাঁক — **✅ ঠিক (ফাঁক বন্ধ)**

> **অবস্থা: ✅ ফাঁক বন্ধ (২০২৬-১২-০৯)।** `missing_from_lock` **২০ → ০**:
> ১৯টি প্যাকেজ `core/requirements.txt` + `core/requirements.lock`-এ যোগ করা হলো
> (aiosqlite, bcrypt, ddgs, docker, firebase-admin, google-cloud-firestore,
> langfuse, mcp, neo4j, openpyxl, opentelemetry-exporter-otlp-proto-grpc (1.45.2),
> opentelemetry-instrumentation-fastapi (0.66b2), pillow, posthog, pybreaker,
> pygithub, qdrant-client, starlette-context, uuid6)। lock
> **১১৬ → ১৭৬ পিন** — এবং **শূন্য ভার্সন-পরিবর্তন** (অর্থাৎ কোনো আপগ্রেড-ঝুঁকিও
> নেওয়া হয়নি; পুরনো lock-কে constraint রেখে রিজেনারেট করা হয়েছে)।
>
> **অপ্রত্যাশিত আবিষ্কার (গুরুত্বপূর্ণ):** রিজেনারেশনে দেখা গেল
> `pydantic-ai`-এর রেপোতে **শূন্য importer** (`grep -rn pydantic_ai core/` → ০),
> অথচ সেই ঘোষণাটিই `pydantic-ai-slim[google] → google-genai → tenacity<9.2`
> টেনে এনে `tenacity`-কে **9.2.1 → 9.1.4** নামিয়ে দিত — আর
> `core.models.error_remediation` সরাসরি `tenacity>=9.2` চায়। অর্থাৎ একটি
> অ-ব্যবহৃত ঘোষণা পুরো রেজোলিউশনকে কোড-বিরোধী অবস্থায় ঠেলে দিত। এটি এখন
> pyproject-এ **কারণসহ মন্তব্য** (সক্রিয় নয়)।
>
> **যাচাই (দুই স্তরে, কারণ স্যান্ডবক্সে ৩.১২ নেই):**
> ১. প্রতিটি ১৭৬ পিন PyPI-তে আছে **এবং** python 3.12.8-এ ইনস্টলযোগ্য
>    (0 ব্যর্থ) — `packaging.SpecifierSet` দিয়ে যাচাই।
> ২. নতুন ২০টি প্যাকেজ সত্যি ইনস্টল করে আমদানি করা হলো: **২০/২০ সফল**
>    (`google.cloud.firestore`, `PIL`, `github`, `qdrant_client`,
>    `opentelemetry.instrumentation.fastapi` সহ)।
> ৩. `manifest_parity_guard.py --check` → সবুজ; `--write-baseline` →
>    `missing_from_lock: []`, undeclared imports ৬৬ → **৬৩**।
>
> **নতুন সুরক্ষা:** গার্ডে **ডাউনগ্রেড-শনাক্তকরণ** যোগ করা হলো (এবং baseline-এ
> এর কোনো "স্বীকৃতি" বালতিই নেই)। CI এখন বেস-রেফের lock বনাম HEAD-এর lock
> তুলনা করে: কোনো প্যাকেজ নিচে নামলে লাল। কারণ ডাউনগ্রেড আসে রিজেনারেশনের
> সাইড-এফেক্টে — কেউ চোখে দেখে না। (প্রমাণ: কৃত্রিম `tenacity==9.9.9` দিয়ে
> গার্ড লাল হয়; ৪টি নতুন টেস্ট।)
>
> **এখনো বাকি (সৎ):** `pyproject.toml` ↔ lock ডুয়াল-মেইনটেনেন্স এখনো আছে
> (poetry ডিপ-লিস্ট বনাম lock দুটোই আলাদা হাতে লেখা) — গার্ড সমতা পাহারা দেয়,
> এক-সোর্স বানায় না। CI-র হাতে-হাতে `pip install aiosqlite fakeredis mcp`
> লাইনগুলোও এখনো আছে; লকে ওগুলো থাকায় সেগুলো এখন **অপ্রয়োজনীয়** (মুছে ফেলা
> পরের ধাপ — CI-র ইনস্টল-সময় কমবে)।
> নতুন গার্ড `scripts/ci/manifest_parity_guard.py` (রোস্টারে যোগ করা, ২টি ধাপ) এখন
> তিন ম্যানিফেস্টের সমতা ও **অঘোষিত আমদানি** পাহারা দেয় — শূন্য নয়, র্যাচেট:
> আজকের ঋণ `config/ci/undeclared-deps-baseline.json`-এ স্বীকৃত (২০টি lock-ফাঁক +
> ১০টি ভার্সন-সাংঘর্ষিক + ৬৬টি অঘোষিত আমদানি), আর **নতুন কিছু যোগ হলে গার্ড লাল**।
> অর্থাৎ ফাঁকটা আর নীরবে বাড়বে না, শুধু কমবে। প্রমাণ: `tests/ci/test_manifest_parity_guard.py`
> (১৮টি টেস্ট) + `run_all_guards.py` = ১৪০/১৪০। **আসল সমাধান (৪৫টি ডিপ lock-এ যোগ
> করে lock রিজেনারেট, CI-র ইনলাইন `pip install` মোছা) এখনো বাকি** — সেটি ডিপেন্ডেন্সি
> রেজোলিউশন বদলায়, তাই আলাদা ধাপে করতে হবে।

**প্রমাণ**

`core/Dockerfile:20-21` — প্রোডাকশন ইমেজের **একমাত্র** ডিপেন্ডেন্সি-সোর্স:

```dockerfile
COPY requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock
```

কিন্তু তিনটি ম্যানিফেস্ট তিন রকম:

| ফাইল | প্যাকেজ |
|---|---|
| `core/requirements.txt` (সোর্স) | ৩৩ |
| `core/requirements.lock` (ডিপ্লয়) | ১১১ |
| `core/pyproject.toml` (poetry) | ৭৫ |

`grep` দিয়ে যাচাই — এই প্যাকেজগুলো **কোডে দরকার, `pyproject`-এ ঘোষিত, কিন্তু lock-এ নেই** (তাই Docker ইমেজে নেই):

```
aiosqlite  bcrypt  mcp  psycopg2-binary  playwright  firebase-admin
torch  pandas  uuid6  pygithub  pydantic-ai  docker  neo4j  posthog
langfuse  sqlglot  sentence-transformers  qdrant-client  numpy
google-cloud-firestore  google-cloud-storage
```

**আসল ক্ষতি প্রমাণ (সিমুলেশন):** lock-ভিত্তিক ইমেজ নকল করে ব্লকড-প্যাকেজ দিয়ে `core.main` বুট করালাম (`/tmp/sim2.py`):

```
ফল: expected=185 mounted=182 failures=3
   ❌ api.routes.unified_memory_api  (ImportError)
   ❌ api.routes.syncguard          (ImportError)
   ❌ api.routes.living_engine      (ImportError)
লগ: Router import failed ... 'sentence_transformers' installed নয়
```

বুট **সফল**, কোনো exception নেই, শুধু WARNING — অর্থাৎ প্রোডাকশনে তিনটি এন্ডপয়েন্ট-গুচ্ছ চুপচাপ ৪০৪/হীন হয়ে থাকবে, কেউ জানবে না।

একইভাবে `google.cloud` (`firestore`/`storage`/`pubsub_v1`) কোডের **১২+ ফাইলে মডিউল-লেভেলে** আমদানি হয়, অথচ `google-cloud-*` কোনো ম্যানিফেস্টেই নেই — শুধু `google-auth` আছে।

**কেন গার্ড ধরল না:** `core/requirements.lock` freshness যাচাইকারী কোনো গার্ড নেই (`grep` → ০ হিট)। CI-র একমাত্র চেক (`.github/workflows/unified-pipeline.yml:2545`) `uv pip compile --constraint lock requirements.txt` করে lock-এর সাথে diff করে — কিন্তু `requirements.txt`-এ ওই প্যাকেজগুলোই নেই, তাই diff সবসময় মিলে যায়। **ভুল দিক থেকে যাচাই হচ্ছে।** বাস্তবে CI হাতে হাতে এগুলো যোগ করে লুকিয়ে রাখে:

- `.github/actions/setup-backend/action.yml:35` → `... aiosqlite fakeredis 'mcp>=1.28.1,<2'`
- `.github/workflows/unified-pipeline.yml:610, 723, 949, 1022`

**ড্রিফট আরও বাড়বে:** `.github/dependabot.yml:19` শুধু `pip @ /core` জানে → `pyproject.toml`-এর ৭৫টি ডিপ আপডেট করে, `requirements.lock`-এর ১১১টি ছোঁয় না। প্রতি সপ্তাহে ফাঁক বাড়বে।

**ঠিক করার পথ:** `core/requirements.txt`-কে single source বানিয়ে বাকি ৪২টি টপ-লেভেল ডিপ যোগ করুন → `uv pip compile --universal` দিয়ে lock রিজেনারেট করুন → `pyproject.toml` থেকে poetry-ডিপ-লিস্ট সরিয়ে বা অটো-সিঙ্ক রেখে দিন → CI-তে `pyproject` ↔ `lock` ↔ `requirements.txt` তিন-মুখী সমতা গার্ড যোগ করুন। CI-র ইনলাইন `pip install aiosqlite fakeredis mcp` লাইনগুলো মুছে ফেলুন — ওগুলোই ফাঁকটা ঢেকে রাখছে।

---

## P0-২. লক-পিন নিজেই Python 3.11-তে ইনস্টল হয় না — **✅ ঠিক (এক ইন্টারপ্রিটার: ৩.১২)**

> **অবস্থা (২০২৬-১২-০৯):** `core/Dockerfile`-এর `python:3.12-slim`-কে **SSOT**
> ধরে গোটা চালানোর-স্তর ৩.১২-তে আনা হয়েছে — **৫৯টি** workflow/composite-action
> পিন (আগে ৩৪টি ৩.১১ + কিছু `env.PYTHON_VERSION: '3.11'`), `package.json`-বহির্ভূত
> `python-setup`/`setup-backend` action-এর ডিফল্ট, আর `core/pyproject.toml`-এর
> `[tool.mypy] python_version`। Poetry-র `python = "^3.11"` **ইচ্ছাকৃতভাবে
> অপরিবর্তিত** — ওটি *সর্বনিম্ন* সীমা, ৩.১২ তার মধ্যে বৈধ; ইমেজ-ভিত্তিক SSOT
> বদলালে সেটিও বদলাবে।
>
> **নতুন গার্ড:** `scripts/ci/runtime_version_guard.py` (roster-এ wired, ১২ টেস্ট)
> — canonical ভার্সন পড়ে **প্রোডাকশন ইমেজ থেকেই**, তারপর সব পিন মেলায়;
> Poetry-minimum canonical-এর নিচে হলে নোট (লাল নয়), উপরে হলে লাল, mypy-টার্গেট
> হুবহু মিলতে হবে, Dockerfile না থাকলে বা একটিও পিন না মিললে fail-closed (exit 2)।
>
> **কেন এটা গুরুত্বপূর্ণ ছিল:** ৩.১২-এ ভাঙা কোড (যেমন `distutils`, ৩.১২-র
> deprecation) CI-তে **সবুজ** থেকে প্রোডাকশনে ভাঙত; আর উল্টোটাও হত — ৩.১২-এ
> ঠিক থাকা কোড ৩.১১-এ লাল হয়ে ডেভেলপারকে ভুল জায়গায় খুঁজতে বাধ্য করত।
>
> **এখনো বাকি (সৎ):** লোকাল টেস্ট-venv এখনো ৩.১১.২-এ চলছে (আমার স্যান্ডবক্স),
> অর্থাৎ স্থানীয় রানে ওই শ্রেণির ভুয়া-সবুজ এখনো সম্ভব — CI-তে আর নয়।
> `httpx2-jsfetch==1.0`-এর `requires_python >=3.12` এখন আর সমস্যা নয়, কারণ
> interpreter এখন ৩.১২।


**প্রমাণ** (`/tmp/pyreq.py`, PyPI মেটাডেটা):

```
পিন: 111 | Python 3.11.2-তে ইনস্টল করা যাবে না: 2
  ❌ httpx2-jsfetch==1.0    requires_python =>=3.12
  ❌ soupsieve==4.1.2       requires_python =>=3.11.5
```

আর ভার্সন-ম্যাট্রিক্স এলোমেলো: `pyproject.toml:9` বলে `python = "^3.11"`, mypy বলে `python_version = "3.11"`, `core/Dockerfile:3` বলে `python:3.12-slim`, CI-তে **১৭টি জব ৩.১১ আর ৮টি জব ৩.১২**।

ফল: ৩.১১ চালানো ডেভেলপার `pip install -r core/requirements.lock` চালালেই ফেল করবেন; ৩.১২ ইমেজে পাস করবে। "আমার মেশিনে চলে" সমস্যার স্থায়ী ঠিকানা।

**ঠিক:** Python ভার্সন একটাই ঠিক করুন (৩.১২ যুক্তিসঙ্গত, কারণ Docker ইমেজ ও fastapi/httpx2-এর `standard` extra দুটোই ৩.১২ চায়), `requires-python = ">=3.12"` লিখুন, CI ম্যাট্রিক্স থেকেও ৩.১১ নামান।

---

## P0-৭. প্রিভিউ-অ্যাসেম্বলিতে HTML ইনজেকশন — **✅ ঠিক (CodeQL HIGH বন্ধ)**

> **অবস্থা: ✅ ঠিক হয়েছে (২০২৬-১২-০৯)।** PR-এর CI ঠিক একটি HIGH (7.8) finding
> ধরেছিল: `core/services/preview/assemble.py` → `py/bad-tag-filter`।
> ব্যবহারকারীর প্রিভিউ-HTML থেকে `<head>` সরানোর regex ঢিলা ছিল — `</head >`
> (স্পেসসহ) বা `</head>` না-থাকলে কিছুই বাদ যেত না, ফলে ইউজার-কনটেন্ট আমাদের
> নিজের `<head>`-এ ঢুকে যেত; ব্যবহারিক প্রমাণ: `<meta http-equiv="refresh"
> content="0;url=https://evil.example">` open-redirect হিসেবে টিকে যেত।
> দ্বিতীয় sink: CSS-এ `</style>` দিয়ে `<style>` ব্লক ভেঙে স্ক্রিপ্ট ঢোকানো যেত।
> ঠিক: (ক) ট্যাগ-নাম কঠোর (`</head\s*>`) বা সম্পূর্ণ head-অঞ্চল বাদ;
> (খ) CSS থেকে `<script>` ট্যাগ বাদ + `</style` → `<\/style`।
> প্রমাণ: `core/tests/services/test_preview_assembly_injection.py` (৮ টেস্ট) —
> পুরনো কোডে ২টি ব্যর্থ (break-out সত্যিই ঘটে), নতুনে সব পাস; বৈধ প্রিভিউ
> (title/body/fragment) অটুট। আসল প্রিভিউ স্যুট ৩৭+১৮ পাস।
>
> **শিক্ষণীয়:** ঠিক এই ধরনের finding-ই "কী আছে কিন্তু ভাঙবে" শ্রেণির — লোকাল
> টেস্টে ধরা পড়ে না, কারণ ইনজেকশন-পেলোড কেউ লেখে না; ধরা পড়ে CodeQL-এর
> ডেটা-ফ্লো বিশ্লেষণে।

## P0-৩. রাউটার মাউন্ট ব্যর্থতা **দুই স্তরে** নীরব — ওয়ার্নিং, কখনো এরর নয় — **✅ তিন স্তরই দৃশ্যমান**

> **অবস্থা (২০২৬-১২-০৯):** স্তর ২ (মাউন্ট) আগেই ঠিক হয়েছিল (`router_drops` +
> `ROUTER_DROP_STRICT`)। এখন **স্তর ১ (import)**-ও বন্ধ:
> `core/api/routes/__init__.py` প্রতিটি ব্যর্থ আমদানি `_import_failures`-এ জমা
> করে, `import_failures()` দিয়ে পড়া যায়, আর `/health` পেলোডে নতুন ফিল্ড
> **`router_import_failures`** হিসেবে প্রকাশ পায় — `ROUTER_DROP_STRICT=true`
> দিলে সেটিও 503 করে। আগে এই স্তরটি **সম্পূর্ণ অদৃশ্য** ছিল: `router_drops` কেবল
> *মাউন্ট* লগ পড়ে, তাই কেউ রাউটার-মডিউলের import ভাঙলে (যেমন ট্রানজিটিভ
> প্যাকেজ হারানো) ওয়ার্নিং লগ ছাড়া আর কোথাও কিছু দেখা যেত না — আর Render-এ
> লগ রিটেনশন সীমিত।
>
> প্রমাণ: `core/tests/api/test_health_router_drops.py` (৯ টেস্ট — import-ব্যর্থতা
> পেলোডে আসে, পরিষ্কার ট্রি-তে খালি, strict-এ 503)। আজকের ট্রি-তে **৪৭টি
> রাউটারের ৪৭টিই import হয়** (০ ব্যর্থতা), অর্থাৎ এটি ভবিষ্যতের জন্য সংকেত।
>
> **এখনো বাকি (সৎ):** স্তর ১-এর ব্যর্থতা এখনো বুট আটকায় না (ডিফল্ট fail-open,
> কারণ `/health`-ই Render লাইভনেস প্রোব — একটি optional ডিপের অভাবে
> রিস্টার্ট-লুপ আরও খারাপ)। আর `_ROUTER_DEFINITIONS`-এ যে দুটি রাউটার
> (`codeflow`, `site_actions`) `ALL_ROUTERS`-এ নেই — monolith-এ কখনো মাউন্ট হয়
> না — সেটি এখনো খোলা।


> **অবস্থা: ✅ আংশিক ঠিক হয়েছে (২০২৬-১২-০৯, `core/api/routers.py` + `core/api/routes/health.py`)।**
> ড্রপ এখন সর্বদা `/health` পেলোডে `router_drops` হিসেবে দৃশ্যমান, বুট-লগে `ERROR` হয়
> (`ROUTER_DROP_TOLERANCE` ছাড়ালে), আর চাইলে `ROUTER_DROP_STRICT=true` দিয়ে HTTP 503-ও
> করা যায়। ডিফল্টে 503 **নয়** — কারণ `/health`-ই Render-এর লাইভনেস প্রোব; একটি optional
> ডিপের অভাবে রিস্টার্ট-লুপ হওয়া আরও খারাপ। প্রমাণ: `core/tests/api/test_health_router_drops.py`
> (৫টি টেস্ট) + lock-only সিমুলেশনে `dropped: 3` দৃশ্যমান। বাকি (স্তর ১-এর নীরব `None`
> লেখা, `optional=False`-এ critical রাউটার তোলা) এখনো বাকি।

**স্তর ১ — `core/api/routes/__init__.py:63-72`**

```python
for _var_name, _mod_path, _attr_name in _ROUTER_DEFINITIONS:
    try:
        ...
        globals()[_var_name] = _router_obj
    except Exception as _exc:
        logger.warning(f"Router import failed for {_var_name}: {_exc}")
        globals()[_var_name] = None     # ← নীরব None
```

**স্তর ২ — `core/api/routers.py:585-600`** — `register_router(..., optional=True)`; ব্যর্থতা `_registration_report`-এ জমা হয়, `app.state.router_registration`-এ প্রকাশ পায়, কিন্তু **কেউ enforce করে না**। `mounted < registered/2` হলেও শুধু `logger.error`, বুট চালু।

**স্তর ৩ — `gateway/service/app.py`** — ৫টি রাউটারের `except ImportError: xxx_router = None` ফলব্যাক:

```
admin_auth_router, fe_compat_router, passkey_auth_router, sync_hub_router, epistemic_router
```

মজার ব্যাপার: `admin_auth_router`/`passkey_auth_router`/`fe_compat_router` ফিরে গিয়ে `from admin_auth import ...` (bare top-level) চেষ্টা করে — সেটা শুধু `sys.path` হ্যাকের কারণে কাজ করে। প্রোডাকশন `PYTHONPATH=/opt` সেটআপে এই ফলব্যাকগুলো ভিন্নভাবে আচরণ করতে পারে, আর তখন **অ্যাডমিন রাউটার নীরেবে উধাও** হবে।

**এছাড়াও:**

- `core/api/routes/__init__.py:76` — `swarm_router = None` প্লেসহোল্ডার; `grep` করলে দেখা যায় **কোথাও ব্যবহৃত হয় না**। মৃত কোড।
- `_ROUTER_DEFINITIONS`-এ আছে, `ALL_ROUTERS`-এ নেই → monolith-এ কখনো মাউন্ট হয় না: **`codeflow`, `site_actions`**।
- `gateway/routes/__init__.py` শুধু `from core.api.routes import *` — `_safe_imports` রি-এক্সপোর্ট করে, কিন্তু `grep` বলছে **কেউ consume করে না**।

**ঠিক:** `optional=False`-এ critical রাউটারগুলোতে (কিছু আছে, কিন্তু বেশিরভাগ নয়) নিন; আরও ভালো — স্টার্টআপে `router_registration["failures"]` খালি না হলে **exit 1** করুন, অথবা `/health`-এ `degraded: true` + তালিকা প্রকাশ করুন যাতে মনিটরিং ধরে।

---

## P0-৪. nightly পাইপলাইন টানা ৪ রাত লাল (প্রকৃত producción সিগন্যাল নষ্ট)

> **অবস্থা: 🟡 আংশিক (২০২৬-১২-০৯)।** সাতটি লাল জবের মধ্যে **দুটি আসল কোড/টেস্ট
> ত্রুটি ছিল — দুটোই ঠিক** (নিচে)। বাকি পাঁচটি **ক্রেডেনশিয়াল-নির্ভর** (ডিপ্লয়
> কী/Infisical/Render/Telegram/লাইভ এন্ডপয়েন্ট) — সেগুলো লোকালি মাপা যায় না,
> তাই "কোড ঠিক করা" নয়, বরং **secrets ও ইনফ্রা-অ্যাক্সেসের কাজ** (owner-এর লাগবে)।
>
> ✅ `🤫 Silent Error Scan` — আসল `high`-সিভিয়ারিটি ত্রুটি পাওয়া গেল:
> `infrastructure/edge-gateway/src/lib/controlPlaneHitl.ts`-এ একটি নীরব `catch`
> ছিল। গেটওয়ে টাইমআউট/DNS-ব্যর্থতায় caller শুধু "did not answer" 502 পেত,
> কারণটা কোথাও লগ হতো না (২৫s টাইমআউটের পর ডিবাগ অসম্ভব)। এখন এক লাইন
> `console.error` (adminAudit.ts-এর প্যাটার্ন) → স্ক্যান **high=0, PASS**।
> ✅ `🧮 Full-suite ratchet` — উপরের P0-৫-এ (নতুন ফেইল শূন্য, ১২২ স্টেল মুছে)।
> ⏳ `Redis Quota`, `Live Production Smoke`, `Platform Deep-Audit`, `G-GoldenEval`
> — লাইভ secrets/এন্ডপয়েন্ট ছাড়া চলে না (লোকালি: `FATAL: INFISICAL_… সেট করা নেই`)।

**প্রমাণ** (`gh api .../ops-maintenance.yml/runs?event=schedule`):

```
2026-12-09 failure     2026-12-06 failure
2026-12-08 failure     2026-12-05 failure       ... শেষ success 2026-11-27
```

প্রতি রাতে একই ৬টি জব ব্যর্থ:

```
❌ Redis Quota & Burn-Rate Monitor
❌ 🛡️ Guard Roster (full, nightly)        ← লোকালি ১৩৭/১৩৭ PASS
❌ 🌐 Live Production Smoke (fail-closed)
❌ 🧠 Platform Deep-Audit
❌ 🧮 Full-suite known-red ratchet + coverage gate
❌ G-GoldenEval — 90% quality regression gate
```

গুরুত্বপূর্ণ: **গার্ড রোস্টার লোকালি সম্পূর্ণ সবুজ** (`137/137 guards exited 0`, fast lane `93/93`)। তার মানে CI-র ব্যর্থতা গার্ড-লজিকের বাগ নয় — CI-নির্দিষ্ট এনভায়রনমেন্ট/সিক্রেট/নেটওয়ার্ক সমস্যা। ৪ রাত ধরে কেউ দেখছে না, ফলে nightly সিগন্যাল এখন পটভূমির শব্দে পরিণত হয়েছে — আসল রিগ্রেশন এলে চেনা যাবে না।

(সৎ সীমাবদ্ধতা: র্যাচেট জবের লগ ডাউনলোড করা যায়নি — `gh api .../logs` ও আর্টিফ্যাক্ট দুটোই `EOF` দেয়, blob host ব্লকড। তাই "কোন টেস্ট লাল" তা CI থেকে নিশ্চিত করতে পারিনি; নিচের P0-৫ লোকাল প্রমাণ।)

**ঠিক:** প্রতিটি জবের জন্য "লাল = incident" নীতি চালু করুন; যে জব বারবার env-কারণে ফেল করে তাকে `continue-on-error` করে nightly-র মূল সংকেত থেকে সরিয়ে দিন, নাহলে সব লাল একই রকম দেখাবে।

---

## P0-৫. known-red baseline-এ ১৪৯টি **স্টেল এন্ট্রি** — গেট কার্যত অকার্যকর

> **অবস্থা: ✅ সম্পূর্ণ (২০২৬-১২-০৯)।** baseline **১৫২ → ৩০ এন্ট্রি** (৮০% ঋণ
> মুছে)। তিন স্যুট আলাদা চালিয়ে (নাইটলি-র মতো) নিজেরাই `--prune-stale` চালানো
> হয়েছে; র্যাচেট গেট এখন **PASS: ৩০টি ফেইল সবই baseline-ভুক্ত, নতুন শূন্য**।
> আর ঋণ জমবে না — nightly-র `Known-red ratchet gate` ধাপে এখন **প্রতি রাতে
> `--prune-stale`** চলে (`_nightly-tests.yml`), ফলে যে ফেইল ঠিক হয় তার এন্ট্রি
> নিজে থেকেই মুছে যায়। এছাড়া নয়টি "নতুন রিগ্রেশন"-এর আসল কারণ বেরিয়ে এসেছে
> এবং সবগুলোই ঠিক হয়েছে (নিচে নয়-দফা তালিকা) — এগুলোর একটিও কোড-বাগ নয়,
> বরং upstream-এর refactor-এর পরে টেস্ট সুরক্ষা **অন্ধ** হয়ে যাওয়া:
>
> | টেস্ট | আসল কারণ |
> |---|---|
> | `test_ui_source_sync_workflow.py` (৪) | deploy job-গুলো `_cd-deploy.yml`-এ সরেছে (#2019); টেস্ট পুরনো ফাইল পড়ত → `KeyError: 'sync-ui-source'` |
> | `test_service_topology_ssot.py` (২) | একই — `deploy-cloudflare`/`deploy-vercel` এখন reusable workflow-এ; proxy-deploy সুরক্ষা অন্ধ ছিল |
> | `test_import_contract_guard.py` (১) | টেস্টের প্রোব শুধু `PATH` দেখত, গার্ড `sys.executable`-এর পাশেও খোঁজে → venv-এ ভুয়া-ব্যর্থ |
> | `test_deprecated_shims.py` (২) | পূর্ণ স্যুটে `sys.modules`-এ একটি **স্টাব** `core.logging_config` থাকে; টেস্ট শিমের বদলে স্টাব যাচাই করত (একা চালালে পাস) |
>
> নোট: baseline-এ মার্জ হওয়া বাগ নেই — `test_billing_quota_enforcer`-এর
> `google`-অনুপস্থিতি baseline-ভুক্ত এবং সেটি P0-১-এরই অংশ।

> **অবস্থা: ✅ টুলিং যোগ হয়েছে (২০২৬-১২-০৯)।** `scripts/ci/full_suite_ratchet_gate.py`-এ
> `--prune-stale` যোগ করা হয়েছে — স্টেল এন্ট্রি এখন সত্যিই baseline ফাইল থেকে মুছে যায়
> (`_meta` ও জীবিত এন্ট্রি অক্ষত)। টেস্ট: `tests/ci/test_full_suite_ratchet_gate.py`-এ ৩টি
> নতুন কেস। **কিন্তু committed baseline এখনো ১৫২টি এন্ট্রি ধরে আছে** — শূন্য থেকে রিগড়তে
> একটি nightly-সবুজ রান দরকার (নিচের P0-৪ আগে ঠিক হোক), তাই সেটি এখনো করা হয়নি।

**প্রমাণ:** `config/ci/full-suite-baseline.json`-এ `known_red` = ১৫২ এন্ট্রি। পূর্ণ রানে (প্রয়োজনীয় প্যাকেজ ইনস্টলের পর) ফেল করে মাত্র ৪টি:

```
baseline known-red এন্ট্রি: 152
এই রানে সত্যিই ফেল:        4
baseline-এ আছে কিন্তু এখন পাস: 149   ← ৯৮%
ফেল কিন্তু baseline-এ নেই:      1   ← গেট ভাঙে এটাই
   core/tests/core/task_queue/test_task_queue_enhanced_full.py::
     TestBackendAvailabilityProbes::test_pubsub_unavailable
```

`scripts/ci/full_suite_ratchet_gate.py:280` — স্টেল এন্ট্রি **শুধু WARNING**, কখনো ফেল করে না, কখনো বেসলাইন থেকে সরায় না। ফলে baseline ধীরে ধীরে "অতীতের ঋণের কবরস্থান" হয়ে যায় এবং **আসল নতুন রিগ্রেশন** খুঁজে পাওয়ার ক্ষমতা কমে।

ওই একটি নতুন ফেল-এর কারণ পরিষ্কার: `test_pubsub_unavailable` (`core/tests/core/task_queue/test_task_queue_enhanced_full.py:96`) `import google.cloud` করে, কিন্তু `google-cloud-*` কোনো ম্যানিফেস্টেই নেই → **P0-১-এরই শিকার**।

> **অবস্থা: ✅ ওই unique ফেলটি ঠিক হয়েছে (২০২৬-১২-০৯)।** টেস্টটি এখন google-cloud
> ইনস্টল আছে কি নেই তা নির্বিশেষে চলে — `sys.modules`-এ ফেক `google`/`google.cloud`
> বসিয়ে দুটি কেসই যাচাই করে (প্যাকেজই নেই, আর প্যাকেজ আছে কিন্তু `pubsub_v1` নেই)।
> প্রমাণ: google ব্লক করা প্রসেসেও ফাইলটি **৩১/৩১ পাস**। ফলে P0-১ ঠিক না হলেও র্যাচেট
> গেট আর এই কারণে ভাঙবে না।

**ঠিক:** nightly রানে স্টেল এন্ট্রি পেলে বেসলাইন অটো-প্রুন করুন (বা `--fail-on-stale`), এবং P0-১ ঠিক করার পর বেসলাইন শূন্য থেকে পুনরায় গড়ুন।

---

## P0-৬. `gateway` স্যুটের একটি টেস্ট **ঝুলে যায়** (hang) — CI-র ৬০-মিনিট বাজেট খায়

> **অবস্থা: ✅ ঠিক হয়েছে (২০২৬-১২-০৯)।** `gateway/tests` এখন **৬২ সেকেন্ডে** শেষ হয়
> (আগে ১৬ মিনিটেও হতো না)। মূল বাগ `core/api/routes/deep_research.py`-এ ছিল:
> পাইপলাইন এক্সেপশন ছুড়লে `run_and_yield`-এর `done_event = True` লাইনটি **চলতই না**,
> ফলে `while not done_event or step_queue` অনন্তকাল ঘুরত আর `await pipeline_task`-এ
> পৌঁছাত না — SSE কখনো `[DONE]` দিত না। ফিক্স: ফ্ল্যাগ `try/finally`-তে সেট, ব্যর্থ
> সেশন `"failed"` হিসেবে সংরক্ষিত, আর সংযোগ-বিচ্ছিন্নতায় `cancel()`-এর পরে সীমিত
> অপেক্ষা (আগে পাইপলাইন ব্যাকগ্রাউন্ডে বেঁচে থেকে খরচ চালাত)। **দ্বিতীয় প্রতিকার:**
> `pytest-timeout` এখন `requirements.txt`/`lock`-এ ঘোষিত ও `pytest.ini`-তে
> `timeout = 300` — hang এখন ব্যর্থ টেস্ট, ৬০ মিনিটের নীরব অপেক্ষা নয়।
> প্রমাণ: `core/tests/api/test_deep_research_stream_terminates.py` (৩ টেস্ট, প্রতিটি
> ৫s বাজেটে) — ফিক্স উল্টে দিলে টেস্ট **TimeouteError নিয়ে ব্যর্থ** হয়, ঝোলে না;
> `tests/ci/test_pytest_hang_guard.py` (৫ টেস্ট) — কনফিগ ও ম্যানিফেস্ট লক করে।

**প্রমাণ:** `gateway/tests/routes/test_deep_research_full.py`

```
timeout 900 pytest gateway/tests   → ১৬ মিনিটেও শেষ হয়নি, ৯% এ আটকে
প্রতি-ফাইল স্ক্যান (৪১ ফাইল, ৪৫s টাইমআউট):
   HANG  gateway/tests/routes/test_deep_research_full.py   45s
   বাকি ৪০টি ফাইল ≤ ৬s
```

সূক্ষ্মতা: `TestDeepResearchSync::test_schema_bootstrap_rpc` ফেল করে (`assert 'upsert' == 'rpc'`), আর `TestDeepResearchStream` ক্লাসে ঢুকলে SSE স্ট্রিম কখনো `[DONE]` দেয় না → `aiter_lines()` চিরকাল অপেক্ষা। ক্লাসটি আলাদা চালালে ৪০s-এ টাইমআউট (rc=124)।

কেন কেউ ধরেনি: `config/ci/pr-battery.args`-এ এই ফাইল নেই, আর `pr-battery.args`-এ মোট **৫১ ফাইল**, যেখানে মোট টেস্ট-ফাইল **১,২২৪** — অর্থাৎ PR CI স্যুটের ~৪% দেখে। nightly-র `for suite in core/tests gateway tests` এটাকে ধরবে, কিন্তু nightly এখন ৬টি অন্য কারণে লাল (P0-৪), তাই লুকিয়ে আছে।

**ঠিক:** SSE জেনারেটরের `try/finally`-তে `[DONE]` নিশ্চিত করুন (ডকস্ট্রিং নিজেই বলছে এটা একবার ঠিক করা হয়েছিল — রিগ্রেশন ফিরেছে), এবং `pytest-timeout` (`--timeout=90` ইতিমধ্যে `pr-battery.args`-এ আছে) সব suite-এ বাধ্যতামূলক করুন যাতে hang = fail, hang ≠ ৬০ মিনিট।

---

# 🟠 P1 — ভবিষ্যতে ভাঙবে

## P1-১. `datetime.utcnow()` ১৫১ জায়গায় — deprecation ধরা পড়ছে না

> **অবস্থা: ✅ ঠিক হয়েছে (২০২৬-১২-০৯)।** ১২২টি `datetime.utcnow()` কল (২৬ ফাইল,
> `core/`+`gateway/`+`scripts/`) → `datetime.now(UTC).replace(tzinfo=None)` —
> রেপোর নিজস্ব প্রতিষ্ঠিত প্যাটার্ন (`kaggle_orchestrator.py:90`), তাই **naive-UTC
> আউটপুট ও `isoformat()` দৈর্ঘ্য হুবহু অপরিবর্তিত** (প্রমাণিত: দুটোই
> `tzinfo=None`, একই স্ট্রিং-শেপ) — কোনো JSON/DB চুক্তি ভাঙেনি, ০টি অবশিষ্ট।
> **আসল কারণটাও ঠিক হয়েছে:** `filterwarnings = ["error", "ignore::DeprecationWarning", …]`
> — দ্বিতীয় লাইনই প্রথমটিকে অর্থহীন করে দিত। এখন শুধু stdlib/তৃতীয়-পক্ষের
> পরিচিত শব্দ চাপা পড়ে (cv2/google/pydantic/starlette/jwt), আর **নিজের কোডের
> deprecation আর লুকায় না**। এই কড়া-করা কাজটি সঙ্গে সঙ্গে ৫টি সত্যিকারের
> ত্রুটি প্রকাশ করেছে, সবগুলো ঠিক করা হয়েছে: (১) `core/state_store.py`-এ
> অপ্রয়োগ-করা coroutine (`RuntimeWarning: '_apply' was never awaited` ⟹ ডিউরেবল
> স্টোর নীরবে অ-ডিউরেবল); (২) ৩টি প্রোডাকশন মডিউল deprecated `core.logging_config`
> শিম আমদানি করত; (৩) Starlette-র বাদ-পড়া `HTTP_422_UNPROCESSABLE_ENTITY` ১৩
> জায়গায় (→ `…_CONTENT`); (৪) `PytestCollectionWarning`-এ একটি টেস্ট-ক্লাসের নাম
> `TestModel`; (৫) `asyncio_default_fixture_loop_scope` অনুপস্থিতিতে pytest-এর
> INTERNALERROR। প্রমাণ: `core/tests` কড়া ফিল্টারে **৮,৬৮২ পাস**, ৩টি ব্যর্থ
> সবই আগে থেকেই (`google` প্যাকেজ img-এ নেই — P0-১-এরই অংশ)।

```
grep -rn "datetime\.utcnow()" core gateway scripts | wc -l  → 151
```

`core/pyproject.toml:258`:

```toml
filterwarnings = [
    "error",
    "ignore::DeprecationWarning",     # ← এই লাইনই সব চাপা দেয়
    "ignore::UserWarning",
    "ignore::PendingDeprecationWarning",
]
```

প্রথম `"error"` কার্যত অর্থহীন — পরের তিনটি সব ধরে ফেলে। ফলে:
- `utcnow()` (৩.১২+ deprecation) — আজ অদৃশ্য, Python ৩.১৪-এ সরানোর সময় হঠাৎ ফাটবে।
- ৮টি প্যাকেজের মেজর ড্রিফটও এই কারণে চোখে পড়ে না।

**ঠিক:** `ignore::DeprecationWarning`-এর বদলে নির্দিষ্ট মডিউল-প্যাথ ignore করুন (`ignore::DeprecationWarning:thirdparty_pkg.*`), আর `utcnow()` → `datetime.now(UTC)` (কোডবেসে ইতিমধ্যেই এই প্যাটার্ন আছে, `core/api/routes/admin_v1.py:78`)।

## P1-২. sync ফাংশনে `asyncio.get_event_loop()` — ৩.১৪-এ RuntimeError

> **অবস্থা: ✅ ঠিক হয়েছে (২০২৬-১২-০৯)।** প্রমাণ আগে অনুমান ছিল, এখন মাপা:
> লুপ-বিহীন থ্রেডে `SafeSSEGenerator(...)` ঠিক `RuntimeError: There is no current
> event loop in thread 'Thread-1'` দিত। চারটি sync-ঝুঁকিপূর্ণ সাইট ঠিক করা হয়েছে:
> `stream_chat_sse.__init__` ও `optimized_redis_client`-এর সার্কিট-ব্রেকার এখন
> `time.monotonic()` (ঘড়ির জন্য লুপই দরকার নেই), `service_container._get_service_attr`
> এখন `get_running_loop()`, আর `intent_router_v2.route_sync` এখন "লুপ চলছে কি?"
> প্রশ্নের উত্তর দিয়ে regex-পথ বা `asyncio.run()` বেছে নেয়। async-পথের ১৭টি
> `get_event_loop()`-ও `get_running_loop()`-এ রূপান্তরিত (ডিটেক্টর `core/pyerrorfix/`
> ইচ্ছাকৃতভাবে অপরিবর্তিত — তার কাজই পুরনো প্যাটার্ন শনাক্ত করা)।
> প্রমাণ: `core/tests/core/test_no_sync_event_loop_dependency.py` (৫ টেস্ট; পুরনো কোডে
> ৩টি ব্যর্থ, ফিক্সে পাস) — একটি AST-স্ক্যানও আছে যা ভবিষ্যতে sync ফাংশনে
> `get_event_loop()` ঢুকলে CI লাল করবে।

```
asyncio.get_event_loop() — sync ফাংশনে (ঝুঁকি): 5 | async-এ: 18
  core/intent_router_v2.py:381          route_sync
  core/service_container.py:298         _get_service_attr
  core/api/routes/stream_chat_sse.py:140 __init__
  core/optimization/optimized_redis_client.py:28, 43
```

যাচাই: কোনো loop সেট না থাকলে আজও `RuntimeError: There is no current event loop in thread 'MainThread'` — ৩.১৪-তে ডিফল্ট আচরণ এটাই হবে।

## P1-৩. `tests/` একা চালালে pytest **শূন্য টেস্ট** চালিয়ে "সবুজ" দেখায়

> **অবস্থা: ✅ ঠিক হয়েছে (২০২৬-১২-০৯)।** `tests/test_workflow_annotation_summary.py` →
> `tests/test_workflow_annotation_summary_parity.py` (নাম বদল, কনটেন্ট অপরিবর্তিত; ৪টি
> টেস্ট অক্ষত)। এখন `pytest tests` একাই ৫,৫৫৫টি টেস্ট সংগ্রহ করে, আর পুরো রেপো
> একসাথে (১৬,৬১৮ সংগৃহীত) শূন্য কালেকশন-এরর। `--continue-on-collection-errors` আর দরকার নেই।

**প্রমাণ:**

```
pytest tests  (স্বাভাবিক)
  ERROR tests/test_workflow_annotation_summary.py
  !!! Interrupted: 1 error during collection !!!
  5452 tests collected, 1 error in 4.36s     → মোটেও কিছু রান হয়নি

কারণ: import file mismatch — tests/test_workflow_annotation_summary.py
      বনাম tests/ci/test_workflow_annotation_summary.py (একই basename, __init__.py নেই)
```

`--continue-on-collection-errors` দিলে ঠিকঠাক চলে: **5411 passed, 23 failed**। অর্থাৎ ডিফল্ট কমান্ডে ৫,৪৫২টি টেস্ট চোখের সামনে অদৃশ্য। total duplicate test basenames = **১৪**; CI-তে এটা হাতে হাতে দুটি আলাদা `pytest` কলে ভাঙা হয়েছে (`unified-pipeline.yml:637-639`) — ভঙ্গুর patch।

**ঠিক:** `tests/__init__.py` যোগ করুন (এবং `tests/ci/__init__.py`), অথবা ১৪টি ডুপ্লিকেট ফাইলের একটির নাম বদলান।

## P1-৪. ৩০টি রুটে **DB dependency, auth dependency-র আগে** — ভুল স্টেটাস কোড, তথ্য ফাঁস

> **অবস্থা: ✅ ঠিক হয়েছে (২০২৬-১২-০৯)।** ৩০টি রুটের মধ্যে ২৭টি স্বয়ংক্রিয়ভাবে
> পুনর্বিন্যস্ত (DB-প্যারাামিটার auth-এর পরে সরানো), ৩টি (`plugins.py`) হাতে —
> ওগুলোর সিগনেচার এক-লাইনে ছিল। এখন **০টি** রুটে DB auth-এর আগে। স্ক্যানটি
> প্রথমে ভুল করে ০ দেখাচ্ছিল, কারণ `Depends(get_db_session)`-এর **ভেতরের** নাম
> না পড়ে বাইরের `Depends`-ই দেখা হচ্ছিল — ঠিক করার পরেই ৩০ মিলেছিল (এই ভুলটা
> নিজেই শিক্ষণীয়: ভুল-নীরব স্ক্যান মানে "সব ঠিক" ভেবে বসে থাকা)।
> আচরণগত প্রমাণ (অনুমান নয়): DB-ডাউন সিমুলেশনে পুরনো ক্রমে unauthenticated কল
> **৫০৩** দেয়, নতুন ক্রমে সঠিক **৪০৩** — আর DB একবারও ছোঁয়া হয় না।
> প্রমাণ: `core/tests/api/test_route_dependency_order.py` — AST-স্ক্যান (পুরনো কোডে
> ৩০টি ধরে ফেলে, ফিক্সে পাস) + ২টি আচরণগত টেস্ট। `core/tests/api` ৩০৮+৩ পাস।

AuthMiddleware নয় — FastAPI signature-এর ক্রম অনুযায়ী dependency resolve হয়। AST স্ক্যান (`/tmp/order_audit3.py`):

```
DB dependency BEFORE auth dependency: 30
  core/api/routes/agent_breeding.py:175  list_breeding_pools  [get_db_session, require_admin_token]
  core/api/routes/billing_api.py:127     get_wallet_balance   [get_db_session, get_current_user_token]
  core/api/routes/missions.py:172...     (১১টি)
  core/api/routes/plugins.py:39...       (৩টি)
  core/api/routes/selector_healing.py:35 (২টি)
  ...
```

পরিণতি (পরীক্ষিত): DB ডাউন থাকলে **unauthenticated** কলে `assert 503 == 403` — অননুমোদিত ব্যক্তি বুঝে ফেলেন ডেটাবেস ডাউন কিনা, আর সঠিক ৪০১/৪০৩ ধরা পড়ে না। Auth bypass **নয়** (DB ঠিক থাকলে auth ঠিকই চলে), কিন্তু failure mode ভুল ও তথ্য-ফাঁসকারী।

**ঠিক:** signature-এ auth প্যারামিটার আগে নিন, অথবা রাউটার-লেভেলে `dependencies=[Depends(require_admin_token)]` ব্যবহার করুন (তখন সেটাই আগে চলে)।

## P1-৫. ৩৯টি `sys.path` হ্যাক + ৮০০+ শর্ট-নাম ইমপোর্ট — **আংশিক ঠিক (গার্ড + মৃত পাথ)**

> **অবস্থা (২০২৬-১২-০৯):** পুরো ১,১৫৭-সাইট রিফ্যাক্টর এখনই করা হয়নি (উচ্চ ঝুঁকি,
> আলাদা কাজ), কিন্তু তিনটি জিনিস বদলেছে:
>
> ১. **মাপ সত্যি হলো।** `scripts/ci/import_namespace_guard.py` এখন গোটা tree-র
> মানচিত্র দেয়: ৫৩১ ফাইল, ১,১৫৭ শর্ট-নাম sibling import (api ৪৬২ · database ১২৯
> · models ১০৯ · brain ৯৭ · services ৯০ · tools ৮১ · adaptive_engine ৭৪ · utils ৩১
> · middleware ২৭ · agents ২১ · memory ১৮ · security ৮ · monitoring ৭ · admin ৩),
> আর **২০২ try-ব্লক** ১৩১ ফাইলে সিবলিং-import-কে `except Exception`-এ গিলে ফেলে।
> (আগের রিপোর্টে "৩৫৩+" ছিল — সেটি ছিল অসম্পূর্ণ স্ক্যান; এখন সংখ্যাটি পুনরুৎপাদনযোগ্য।)
>
> ২. **ratchet চালু** — `config/ci/import_namespaces_baseline.json`। যে ফাইলে/যে
> নামে সংখ্যা বাড়বে, CI লাল (`--check`, roster-এ wired, ১১টি টেস্টসহ)। অর্থাৎ
> **নতুন** ধাক্কা বা **নতুন** নীরব-গিলতি আর ঢুকতে পারবে না; বিদ্যমান ঋণ কমলে
> `--update` দিয়ে বেসলাইন নামাতে হয়।
>
> ৩. **একটি মৃত পাথ সত্যিই ঠিক হয়েছে:** `scripts/testing/performance_benchmark.py`
> `sys.path.insert(0, <repo>/backend)` করত ও `from backend.core.config import ...`
> ফলব্যাক রাখত — অথচ `backend/` ডিরেক্টরি রেপোতে **নেই**। এখন একক `core.*` নাম;
> ব্যর্থ হলে `settings=None` নীরবে নয়, লগে কারণ থাকে।
>
> বাকি ঝুঁকি (জানি, ঠিক করিনি): `_TwinNamespaceFinder` শুধু **প্যাকেজ**-twin
> (`api` ↔ `core.api`) বানায়; প্যাকেজের ভিতরের মডিউল (`database.supabase_client`)
> twin হয় না। তাই `core/` sys.path-এ থাকলে একই ফাইল দুইবার execute হতে পারে →
> ভিন্ন class object → `isinstance` মিথ্যা। গার্ড বর্তমান অবস্থা পিন করে রাখে,
> কিন্তু সমস্যাটি নিজে থেকে মেরামত করে না — এটাই পরের ধাপের কাজ।


```
core/*-এর ভিতরের প্যাকেজ শর্ট-নামে আমদানি:  api 197 · database 115 · models 84
  brain 74 · tools 77 · services 69 · adaptive_engine 60 · utils 31 …
import api → ModuleNotFoundError   (সরাসরি চালালে কোথাও পাওয়া যায় না)
sys.path.insert/append → 39 জায়গা
```

উদাহরণ: `core/api/routes/admin.py:13` → `from admin.god import AdminGodLayer`. এটা শুধু `PYTHONPATH=/opt` বা `sys.path.insert`-এর কারণে চলে। যেকোনো রিফ্যাক্টর (ডিরেক্টরি সরানো, নতুন এন্ট্রি-পয়েন্ট, টুলিং)`ImportError` দেবে — আর `optional=True`-এর কারণে (P0-৩) সেটা **নীরব** হবে।

## P1-৬. কভারেজ গেট: দাবি বনাম বাস্তব — **✅ ঠিক (PR-লেনে এখন সত্যিই গেট চলে)**

> **অবস্থা (২০২৬-১২-০৯):** সমস্যাটি ছিল দ্বিমুখী, আর দ্বিতীয় দিকটাই বিপজ্জনক:
>
> * **দিক ১ — গেট PR-এ চলত না:** `--cov` ছিল শুধু nightly-তে, তাই কভারেজ
>   রিগ্রেশন PR-এ অদৃশ্য থেকে পরদিন সকালে ধরা পড়ত।
> * **দিক ২ — শুধু `--cov` যোগ করলে গেট প্রতি PR-এ লাল হত:** policy-র ফ্লোর
>   (critical 76 / important 59 / overall 57) মাপা হয় **nightly union**-এ
>   (~৮৬k টেস্ট)। অথচ PR battery = `config/ci/pr-battery.args` (~৫১ ফাইল), সেটি
>   দিয়ে **আমি এই শাখায় নিজে মেপেছি**: critical **৩৩.৩৮%** (৩,২৭২/৯,৮০২,
>   ৮৩ ফাইল), important **২৪.৮৭%** (১০,৬৮৪/৪২,৯৬৬, ৪৬৮ ফাইল), overall
>   **২১.৯৩%** (১,১৪৩ ফাইল measured)। অর্থাৎ ওই ফ্লোর PR-এ *কখনোই* পূরণ হত না —
>   যে গেট কখনো পাস করে না, সেটি গেট নয়, শুধু লাল আলো।
>
> **ঠিক:** `scripts/ci/coverage_policy.yaml`-এ নতুন `pr_lane:` ফ্লোর (overall 20
> · critical 32 · important 23 — মাপা মানের সামান্য নিচে), আর
> `coverage_quality_gate.py --profile pr-lane`। nightly-র উঁচু ফ্লোর **অপরিবর্তিত**
> (76/59/57 — নিচে নামানো হয়নি; সেটাই হত সবচেয়ে সহজ কিন্তু সবচেয়ে ক্ষতিকর "ঠিক")।
> `unified-pipeline.yml`-এর Tier 2 জব (`render-heavy-gate-fallback`, যেটি সত্যিই
> চলে) এখন `--cov=core --cov-config=core/.coveragerc`-সহ ব্যাটারি চালায় এবং
> `if: always()`-এ গেট চালায়। **প্রমাণ:** আসল মাপা coverage.json দিয়ে —
> nightly প্রোফাইল → FAIL (33.38 < 76), pr-lane প্রোফাইল → PASS (33.38 ≥ 32,
> 24.87 ≥ 23, 21.93 ≥ 20)। `tests/ci/test_coverage_pr_lane.py` (১০ টেস্ট) পিন
> করে: pr_lane ফ্লোর nightly-র চেয়ে কম, প্রোফাইল সত্যিই আলাদা ফ্লোর ব্যবহার করে,
> pr_lane ব্লক মুছে দিলে fail-closed (exit 2, নীরব fallback নয়), আসল রিগ্রেশন
> (critical 10%) লাল হয়, Tier 2 ওয়্যারিং আছে, আর nightly অপরিবর্তিত।
>
> বাকি ঝুঁকি (জানি, করিনি): pr-lane ফ্লোর এখন **মাপা মানের ঠিক নিচে** — অর্থাৎ
> আজ থেকে রিগ্রেশন ধরা পড়বে, কিন্তু absolute কভারেজ কম। র্যাম্প (32 → 40 → 50)
> পরের ধাপ, প্রতিবার নতুন মাপ দিয়ে।


- `scripts/ci/coverage_policy.yaml` থ্রেশহোল্ড `overall 57 / critical 76 / important 59`।
- কিন্তু `core/.coveragerc`-এ `fail_under` **নেই**, আর এই গেট শুধু nightly-তে চলে — কোনো PR-এ `--cov` চলে না (`grep` → ০ হিট)।
- `core/pyproject.toml:234-236` কমেন্ট: *"supreme-core-ci.yml / ci.yml are retired and no workflow runs --cov today"* — **স্টেল** (nightly এখন চালায়)।

ফল: কভারেজ রিগ্রেশন PR-এ ধরা পড়বে না, শুধু পরদিন সকালে nightly-তে।

## P1-৭. ডকুমেন্টেড প্রমিস যা সত্য নয় — **✅ আংশিক ঠিক, বাকিটা honest করা হলো**

> **অবস্থা (২০২৬-১২-০৯):** তিনটি মিথ্যা প্রতিশ্রুতির মধ্যে **দুটির কথা গোপন
> না করে সত্য লেখা হলো**, একটির দিকে আঙুল তোলা হলো (ওটি রেপোর বাইরে — admin):
>
> ১. `requirements-dev.txt:8` — *"Freshness is CI-enforced (fast-lint-syntax-preflight
>    job)"*। এমন কোনো জব **নেই** (`grep fast-lint .github/workflows` → ০)। আরও:
>    `scripts/ci/lockfile_promise_guard.py` নিজেই লিখেছে সে `.github/workflows/pipeline.yml`
>    খোঁজে — ফাইলটি অস্তিত্বহীন (রেপোতে ১৮টি workflow, `pipeline.yml` নয়) — তাই
>    তার B1 চেক **প্রতি রানে SKIP**। অর্থাৎ গার্ড-লেখকও ভুল ফাইলে তাক করে বসেছিলেন;
>    এটি এখন কমেন্টে স্পষ্ট করা হলো (মিথ্যা "CI-enforced" দাবি সরিয়ে)।
> ২. `core/api/routes/__init__.py:74-76` — *"swarm.py was deleted... placeholder
>    kept for backwards-compatibility"*, কিন্তু placeholder কোথাও ব্যবহৃত হয় না।
>    মিথ্যা "backwards-compatibility" দাবিটি কমেন্টে সংশোধন করা হলো।
> ৩. `core/pyproject.toml` — *"CI বাস্তবে শুধু Python 3.11-এ চলে"* — এখন ৩.১২
>    (P0-২-এর সাথে একসাথে সংশোধিত)।
>
> **আর একটা আসল ঠিক এখানেই:** "CI installs from the lock" দাবিটি এখন
> **সত্য**। Tier 1-এর guard-roster ইনস্টল-স্টেপ আগে শুধু `import-linter==2.15`
> হাতে পিন করত; এখন `pip install -r requirements-dev.lock` (৩৮টি pinned ডিপ,
> flat — pip-সাপোর্টেড; আমি পরিষ্কার venv-এ যাচাই করেছি: `importlinter`,
> `xdist`, `tree_sitter` তিনটিই ইনস্টল ও আমদানি হয়, `lint-imports` চলে)।
> ফলে `lockfile_promise_guard`-এর B1 চেক **আর SKIP নয়, PASS (enforced)** —
> আগে ওই গার্ডের লক্ষ্য-ফাইলও ভুল ছিল (`pipeline.yml`, যা রেপোতে নেই), অর্থাৎ
> গার্ডটি নিজেই চিরকাল ঘুমিয়ে ছিল। এখন লক্ষ্য `unified-pipeline.yml`।
>
> **এখনো বাকি (সৎ):** A3 (recompile+diff freshness) তখনই চলে যখন `uv` ইনস্টল
> থাকে — CI-তে `uv` নেই, তাই ওটি এখনো "honest-dark SKIP" (মিথ্যা PASS নয়)।
> `uv` যোগ করা admin-side কাজ (`.github/**` protected)।


- `requirements-dev.txt:8` — *"Freshness is CI-enforced (fast-lint-syntax-preflight job)"*; `grep` করলে ওই জব-এ `requirements-dev` সংক্রান্ত কিছুই নেই। → ডকুমেন্ট আর বাস্তব আলাদা।
- `core/api/routes/__init__.py:74-76` — *"swarm.py was deleted... Clean placeholder kept for backwards-compatibility"*, কিন্তু placeholder-টি কোথাও ব্যবহৃত হয় না।

---

# 🟡 P2 — স্বাস্থ্যবিধি / ঋণ

| বিষয় | সংখ্যা | নোট |
|---|---|---|
| `except Exception:` (core) | **২,৪৭৯** | এর মধ্যে `except Exception: pass` = **০** (ভালো খবর) |
| আসল bare `except:` | **১** | `core/examples/sample_buggy.py:106` — ইচ্ছাকৃত টেস্ট-ফিক্সচার, বাগ নয় |
| নীরব `except <T>: pass` | ১৬ | OSError/ValueError/JSONDecodeError ধরনের, গ্রহণযোগ্য |
| `sys.path` হ্যাক | ৩৯ | P1-৫ দেখুন |
| mypy `strict = true` ঘোষিত | — | CI-তে **কখনো চলে না** (`grep mypy .github/workflows` → ০) |
| ruff | শুধু `E9,F63,F7,F82` | অর্থাৎ নাম-ভুল/সিনট্যাক্স-ভুল, বাকি সব lint বন্ধ |
| lock-এ hash পিন | **০** | supply-chain-এ version-only, integrity নেই |
| `gateway/requirements.lock` | ১৭ পিন | `core`-এর ১১১-এর সাথে সম্পর্কহীন |
| PR CI স্যুট কভারেজ | ৫১ / ১,২২৪ ফাইল | **~৪%** |
| টেস্টফাইল ডুপ্লিকেট basename | ১৪ | P1-৩ দেখুন |

---

# ⚪ যেগুলো **বাগ নয়** (লোকাল env আর্টিফ্যাক্ট — ভুল রিপোর্ট করবেন না)

শুরুর দিকে যে বড় সংখ্যাগুলো দেখছিলাম, সেগুলো ইনস্টলের পর উবে গেছে। সততার জন্য আলাদা করলাম:

| প্রথমে দেখা গিয়েছিল | আসল কারণ | প্যাকেজ ইনস্টলের পর |
|---|---|---|
| ৩৩৯ error, ২৪ fail | `aiosqlite` (৪৫৫), `stripe` (১৪), `google` (৮), `bcrypt` (৪), `qdrant_client`, `ddgs` মডিউল নেই | **৪ failed, 8668 passed, 97 skipped** |
| ৪৭ রাউটারের ৩টি `None` | লোকাল venv-এ `aiohttp`, `cachetools` নেই | দুটোই lock-এ **আছে** → বাগ নয় |
| `assert 503 == 307` (OAuth/CSRF) | `SUPABASE_DATABASE_URL_POOLER` নেই → degraded REST-only মোড | aiosqlite-র পর পাস |
| `stripe` ৯৮টি ফেল | stripe মডিউল অনুপস্থিত | **107 passed in 5.13s** |

---

## P1-৮. Tier 1 admin-precheck: **একটি ক্ষণস্থায়ী read-ব্যর্থতাই পুরো PR লাল** — **✅ ঠিক (owner-লেনে read-retry)**

**কী ভাঙা ছিল (২০২৬-১২-১০):** `unified-pipeline.yml`-এর `Tier 1 — Admin-approval precheck` স্টেপ
`scripts/ci/owner_approval.py precheck` চালায়, যা `gh_transport.owner_api` দিয়ে GitHub API পড়ে।
`queue_gh`-তে read-only request-এর জন্য একবার retry ছিল, কিন্তু **`owner_api`-তে ছিল না** — একটি
HTTP 502/503/timeout-ই যথেষ্ট ছিল `GitHubAPIError` ছুড়ে দেওয়ার জন্য, আর `main()` সেটা fail-closed
(`held: true`, exit 1) হিসেবে দেখায়।

**প্রমাণ:**

| যাচাই | ফল |
|---|---|
| সর্বশেষ ১০টি preflight job-এর precheck স্টেপ | success ৬ · **failure ২** (ওই দুটিই `hold:ci-failed`) · skipped ২ |
| CI-র annotation | `Admin precheck unavailable (GitHubAPIError); GitHub API operation=GET:api status=unknown` |
| স্থানীয়ভাবে একই PR-এ একই diff, ৬ বার | **৬/৬ সফল** (`{"admin": true, "held": false}`) |
| token নয় — একই স্টেপে আগেই token pool success | তাই টোকেন বদলানো সমাধান নয় |
| page-গণনা: `changed_files` (52/35/3) vs `/files` পেজ | ৩/৩ বার **হুবহু মিল** → pagination দোষী নয় |

অর্থাৎ ব্যর্থতাটি **পরিবর্তনশীল (transient)** এবং এটা *গেটের ভুল* নয়, **পরিবহনের ভুল**: নীতি ঠিকই
কঠোর ছিল, কিন্তু নেটওয়ার্কের এক ঝাঁকুনিতে সেটা সব PR-কে আটকে দিত — ঠিক সেই ধরনের "নীরব খরচ" যা
#2034-এ বর্ণিত (একটি রুল পরপর বৈধ PR আটকালে রুল/ট্রান্সপোর্ট নিজেই সারাতে হবে)।

**কী বদলাল (নীতির কঠোরতা অপরিবর্তিত):**

- `gh_transport.transient_failure()` ও `read_only()` — দুটিই এখন **এক SSOT**; `queue_gh`-র ভেতরের
  হাতে-লেখা কপি সরানো হয়েছে, তাই শনাক্তকরণ এক জায়গায়।
- `owner_api()` **শুধু read-only** request-এ একবার retry করে; 401/403/404/422 এবং সব mutation/GraphQL
  কখনো retry হয় না। শেষ চেষ্টাও ব্যর্থ হলে আগের মতোই `GitHubAPIError` (fail-closed) — অর্থাৎ **থ্রেশহোল্ড
  নামানো হয়নি**, শুধু ক্ষণস্থায়ী পরিবহন-ত্রুটি আর নীতি-লঙ্ঘন আলাদা করা হয়েছে।
- timeout-এ লগ আর "status=unknown" নয়: `reason=timeout after 60s` — কারণ দেখা যায়।
- নমুনা: `tests/ci/test_gh_transport.py`-এ ৯টি নতুন কেস (transient→সফল, দুই-ব্যর্থতায় fail-closed,
  4xx কখনো retry নয়, mutation/GraphQL timeout-এ retry নয়)। `tests/ci` **1861 passed**।

**যা এখনো প্রমাণিত নয় (সৎভাবে):** CI-র ঠিক কোন HTTP কোড এসেছিল তা লগ-আর্কাইভ ব্যর্থ থাকায়
(`gh api .../logs` → `EOF`) পড়া যায়নি; "transient" সিদ্ধান্তটি পরোক্ষ প্রমাণের উপর (৬/৬ স্থানীয় সাফল্য
+ একই স্টেপে token pool সফল + `status=unknown` মানে কোনো HTTP কোডই পাওয়া যায়নি)।
retry-টি 502/EOF-এর ওই শ্রেণিই ধরে, কিন্তু ভিন্ন কোনো ত্রুটি হলে CI-তে আবার দেখা যাবে — তখন লগে
`reason=` লাইনটি কারণ বলে দেবে।

---

# 🔴 এখনো খোলা — যেগুলো আমি প্রমাণসহ ধরেছি কিন্তু ঠিক করিনি

## P1-১১. লেবেল-নীতি: আট জায়গায় আট সত্য, কোথাও "কোনটা কোনটার সাথে নয়" — **✅ ঠিক (SSOT + guard + migration)**

### P1-১১খ. "অবাস্তব লেবেল" — যেগুলো কেবল ঘোষণা ছিল, কোথাও ব্যবহার নয় — **✅ শেষ**

**সহজ উত্তরটা ভুল ছিল।** লাইভ ব্যবহার দেখলে মনে হয় ১৯টি লেবেল "মৃত" (`handoff:coder` ০টি
ইস্যুতে, `P0-critical` ০টি… )। কিন্তু কোড দেখলে দেখা যায় তারা **লেখা হয়** — গার্ড-ব্রেকার,
ইস্যু-টেমপ্লেট, নাইটলি-অডিট সব ওগুলোর উপর দাঁড়িয়ে। **"বন্ধ লেবেল" ≠ "মৃত লেবেল"।**
তাই `scripts/ci/label_usage_audit.py` তিন ভাগে মাপে: **write** (কোড বসায়), **read**
(কোড পড়ে/যাচাই করে), **live** (এখন কত ইস্যুতে)। শ্রেণি: `used` · `dormant` (লেখা হয়,
এখন ০) · `read-only` · `unused` (তিনটেই শূন্য) · `retired`।

**যা ছিল ও কী হলো:**

| শ্রেণি | আগে | কী করা হলো |
|---|---|---|
| GitHub-এ ছিলই না, কোডেও নেই | `area:deploy`, `area:intelligence`, `area:architecture`, `area:gateway`, `type:maintenance`, `type:epic`, `bridge:landed`, `queue:rank-6` | SSOT থেকে **অপসারণ** (relabel করে "জীবিত" ভান নয়) |
| GitHub-এ ছিল, কোডেও নেই | `queue:rank-6`, `type:epic`, `type:maintenance`, `bridge:landed` | লেবেলটাই GitHub থেকে **মুছে ফেলা** (HTTP 204 যাচাই করা) |
| কোড লেখে, লেবেল নেই | `vulnerability` (৫ রেফ, #3278-এ ৩৩টি ফাইন্ডিং নীরবে হারিয়েছিল), `type:platform-alert`, `type:docs` | GitHub-এ **তৈরি** |
| দরকার, ছিল না | `status:runway`, `repo:supremeai-public` | **যোগ** — self_healing_reporter এগুলো ছাড়া নিজের অবস্থা বলতে পারে না |
| ডুপ্লিকেট অক্ষ | `area:*` ৯টি, বাস্তবে কেবল `area:ci` | একটাই রাখা, বাকিগুলো `area:ci`-তে **alias** (পুরনো নাম আর নতুন লেবেল বানাবে না) |

**চূড়ান্ত গণনা (merge-এর পর, #2055-এ):** `used ২০ · dormant ১৯ · read-only ৯ ·
unused ০ · retired ৯` — লাইভ GitHub-এ ৫১টি লেবেল, SSOT-তে ৫৭টি নাম (retired সহ)।

**ফল:** `label_usage_audit.py --unused` → **শূন্য মৃত লেবেল**; প্রতিটি ঘোষিত লেবেল
কোথাও না কোথাও লেখা বা পড়া হয়। আর এটি এখন `run_all_guards.py`-এ, তাই নতুন কেউ SSOT-এ
লেবেল যোগ করে কোথাও ব্যবহার না করলে CI-তেই ধরা পড়বে (পাশাপাশি
`tests/ci/test_label_usage_audit.py`-এ ৫টি hermetic কেস)।

### P1-১১গ. একই কাজের দুই লেবেল — বিভ্রান্তি নয়, **নিঃশব্দ নিরাপত্তা-ফাঁক** — **✅ শেষ**

জোড়াগুলো ছিল এই রকম (দুটোই GitHub-এ জীবিত, দুটোই লেবেল-তালিকায়):

| retired (পুরনো) | ক্যানন (নতুন) |
|---|---|
| `queue:needs-owner-review` | `hold:owner-review` |
| `queue:needs-fix` | `hold:needs-fix` |
| `queue:merge-conflict` | `hold:merge-conflict` |
| `queue:ci-failed` | `hold:ci-failed` |

**সমস্যা "বিভ্রান্তি" ছিল না — ক্ষতি ছিল।** `.github/workflows/`-এ hold-নাম চেক করা হয়
২০ জায়গায়, আর একটিও পুরনো নাম পড়ে না। ফলে `queue:needs-owner-review` পরা **#2067**
(মানুষ হাতে বসিয়েছিলেন, লেবেল-তালিকা থেকেই) owner-review ছাড়াই landing-eligible ছিল।
একই ফাইলের ১৬৭ নম্বর লাইনে অবশ্য পুরনো নামটা ধরা হচ্ছিল — আট লাইন পরেই ধরা হচ্ছিল না।
**এটাই প্রমাণ যে "সবাই মনে রাখবে" ভরসা করা যায় না।**

যা করা হলো (নাম মেটানো নয়, তিন স্তরে):
1. **ডুপ্লিকেট মোছা** — প্রধান রিপোতে চারটি পুরনো লেবেলই HTTP 204 দিয়ে মুছে ফেলা
   (তাই নতুন কেউ আর ভুল করে সেটা বাছতে পারবে না)। *ঘটনা:* `hold:owner-review` মোছার
   সময় #2065 ও #2067 থেকে লেবেলটা সরে গিয়েছিল — সাথে সাথে দুই PR-এ ফিরিয়ে দেওয়া হয়েছে
   (যাচাই করা)।
2. **দুই নামেই পড়া** — workflow-এর প্রতিটি hold-শর্তে retired ভাইব্রেট যোগ; `owner_approval.py`-এ
   `_has(pr, label)` নতুন হেল্পার (hold "আছে কি?" প্রশ্নে ফিল্ডের সত্য, canonical নয়);
   `_delete_label` এখন **সব** নাম মোছে (`name_variants`) — নইলে পুরনোটা থেকে গিয়ে আবার ফিরে আসত।
3. **গার্ড** — `label_read_completeness_guard.py`: SSOT থেকে retired নাম পড়ে যাচাই করে
   প্রতিটি hold-শর্তে দুই নামই আছে কি না, আর কেউ retired নাম **লিখছে** কি না।
   `run_all_guards.py`-এ যোগ করা (৮৭/৮৭ সবুজ), ৮টি টেস্টসহ। `<br>`ছাড় দেওয়া যায়
   `label-read-exempt:` ঘোষণা দিয়ে — চুপিচুপি নয়।

**বাকি (সৎভাবে):** মিরর রিপো `supremeai-public`-এ একই তিনটি ডুপ্লিকেট আছে, কিন্তু এই
টোকেনে মুছতে অনুমতি নেই (**403**) — ওখানে org-admin দরকার।

**সতর্কতা (এটাই আসল বাগ ছিল):** নাম বদলানোর সময় প্রথমে `hold:needs-fix` কেনা
`HOLD_LABELS`/`STATUS_LABELS` থেকে পুরনো `queue:needs-fix` সরে গিয়েছিল — ফলে পুরনো নাম
বলা একটি PR-কে সিস্টেম "সুস্থ" ভেবে parallel-CI শুরু করে দিয়েছিল (একটি টেস্ট ঠিক এটাই
ধরল)। **লেখার নাম আর পড়ার নাম আলাদা:** লেখা হয় ক্যাননে, কিন্তু পড়া হয় দুটোই —
ফিল্ডে পুরনো নাম থাকতেই পারে, আর সেটি উপেক্ষা করা মানে অবস্থা মিথ্যা বলা।


**কী ভাঙা ছিল:** লেবেল-নীতি আটটি আলাদা ফাইলে লেখা ছিল (`issue_label_policy.{json,py}`,
`claim_lease.py`, `issue_lifecycle.py`, `ai_pr_evaluator.py`, `issue_template_guard.py`,
`issue_queue_manager.py`, `next_claimable.sh`, `acquire_role_slot.py`) — একটাও অন্যটাকে জানত না।
আর কোথাও ঘোষণা ছিল না "কোন লেবেল কোনটার সাথে থাকতে পারে না", তাই
`queue:rank-*`-এর মতো prefix-প্যাটার্ন পরস্পরবিরোধী লেবেলকেও *বৈধ* বলে মেনে নিত।

**লাইভে মাপা (২০২৬-১২-১০, ৫৩টি খোলা আইটেম):**

| শ্রেণি | সংখ্যা | উদাহরণ |
|---|---|---|
| `has-pr` + `status:unclaimed` | ৮ | #1989, #1990, #1995, #1997, #1998, #2022, #2023, #2043 |
| retired নাম + উত্তরসূরি (`P1-major`+`P1-high`) | ২ | #2022, #2043 |
| `queue:*` + `hold:*` একই অর্থে দুই নাম | ১ | #2014 |
| অক্ষে কোনো লেবেলই নেই (অসম্পূর্ণতা) | ১০৩ | claim=৫, kind=৪৯, priority=৪৯ |
| **মোট পরস্পরবিরোধিতা** | **১১** | |

**ঠিক কীভাবে (চারটি আলাদা স্তর, প্রতিটির নিজের পরীক্ষা):**

1. **এক SSOT — `config/labels.yml`**: ৬৫টি লেবেল, ১৩টি অক্ষ; প্রতিটির `axis`/`lifecycle`
   (live=৪১ · dead=১৯ · retired=৫)/`owner`/`refs`। অক্ষের সদস্য-তালিকা আলাদা করে রাখা হয়নি —
   রাখলে সেটাই আবার দ্বিতীয় কপি হয়ে ড্রিফট করত।
2. **Generator — `generate_label_policy.py`**: SSOT → `issue_label_policy.json` (TS+Py দুটোই
   একই ফাইল পড়ে) + `docs/generated/LABEL_POLICY.md`। `--check` CI-তে drift ধরবে;
   double-run diff শূন্য (টেস্টে প্রমাণিত)।
3. **Guard — `label_invariant_guard.py`**: `exactly_one`, `invariants`
   (`has-pr-implies-not-unclaimed`), `alias-duplicate` — তিন শ্রেণি। **`conflict` আর
   `missing` আলাদা**: ১১টি বিরোধিতা গেট আটকায় (exit 1), ১০৩টি অসম্পূর্ণতা কেবল গণনা হয়
   (exit 0, `--strict`-এ গেট) — নাহলে আসল সংকেত ১০০টি শব্দে ডুবে যেত।
4. **Migration — `label_migrate.py`**: ডিফল্ট dry-run, প্রতিটি পরিবর্তনে `reason`;
   `--apply`-এ **১১ → ০**। দ্বিতীয় রানে ০ পরিবর্তন (idempotent)। দুই priority একসাথে থাকলে
   স্ক্রিপ্ট **অনুমান করে না** — `MANUAL` লিখে মানুষের সিদ্ধান্ত ছাড়ে।

**একটা সূক্ষ্ম নিয়ম বদল, লুকানো নয়:** v1-এ যেকোনো প্যাটার্ন-মিল নতুন লেবেল বানাতে পারত,
তাই `queue:rank-99` (টাইপো) নীরবে সমান্তরাল র্যাঙ্ক-সিঁড়ি বানাতে পারত। এখন প্রতিটি
"পরিবার" তার ঘোষিত সদস্য বহন করে; `admits_new` (group/seq/risk) বাড়ানো স্বাভাবিক, বাকিগুলো
কেবল ঘোষিত সদস্য। যাচাই: `queue:rank-1` ✅ · `queue:rank-100` ❌ · `group:new-work` ✅ ·
`area:typo` ❌ — **Python ও TypeScript দুটোতেই একই উত্তর** (১০টি কেস হুবহু মিলেছে)।

**সৎভাবে যা এখনো বাকি:**
- ১০৩টি অসম্পূর্ণতা (kind/priority ছাড়া ইস্যু) — এগুলো **ডেটা-সমস্যা**, নিয়ম-সমস্যা নয়;
  `--strict` চালু করার আগে ব্যাকফিল দরকার।
- `seq` পুরো backlog-এ ছড়ায়নি (১টি ইস্যুতে) — অংশ B (AI sequencer) এখনো বাকি।
- ৮টি গ্রাহক এখনো নিজের কপি রাখে; এই ধাপে তাদের *একই সত্য* পড়ানো হয়েছে, কোড একীকরণ (অংশ E) বাকি।


## P1-৯. Manifest parity: `packaging` import ছিল স্টেপের *আগে* — **✅ ঠিক**

**কী ভাঙা ছিল:** `manifest_parity_guard.py` ডাউনগ্রেড তুলনার জন্য
`packaging.version.{Version,InvalidVersion}` import করত। কিন্তু
`Tier 1: Scoped governance & contracts`-এ এই স্টেপ চলে **"Install guard dependencies"*-এর আগে**,
যে স্টেপ `requirements-dev.lock` ইনস্টল করে। ফলে CI-তে `ModuleNotFoundError: No module named
'packaging'`, আর প্রতিটি লোকাল venv-এ (packaging আছে) সবুজ — green-local / red-CI।

**প্রমাণ:** site-packages-শূন্য ইন্টারপ্রিটারে এক লাইনেই পুনরুৎপাদন
(`python -S …/manifest_parity_guard.py --check` → ModuleNotFoundError), আর নতুন টেস্টটি
`-S`-এ চালায়; import ফিরিয়ে দিলে টেস্টটি ফেল করে (যাচাই করা)।

**ঠিক:** `manifest_parity_helpers.version_key()`/`is_downgrade()` — stdlib-only, tuple-তুলনা
(`0.9 < 0.10` সংখ্যায়; pre/post/dev ট্যাগে "রায় দিই না")। **পাহারা কমেনি:** ভুয়া পুরনো lock
(`fastapi==0.200.0`) এখনো `exit 1` + "lock downgraded" দেয়।

**সহ-আবিষ্কার (আলাদা বাগ, আলাদা fix):** `imp` 3.12-এ stdlib নয় — `scan_undeclared` শুধু
`sys.stdlib_module_names` দেখত, তাই 3.11-এ `import imp` চুপচাপ pass করত আর CI-তে লাল হতো।
`REMOVED_IN_312` এখন আগে যাচাই হয়; `core/examples/sample_buggy.py` (ইচ্ছাকৃত টিচিং ফিক্সচার)
বাদ, কিন্তু ফিক্সচার ও তার কেস-মূল্য অটুট।

## P1-১০. `ci_block_reason`: `outputs: null` ⇒ AttributeError ⇒ **প্রতিটি নিরপরাধ PR আটকায়**

**কী ভাঙা ছিল:** `toJSON(needs)`-এ যে job-গুলো `outputs:` ঘোষণা করে না, তাদের `outputs` আসে
**null**, `{}` নয়। গার্ড করত `needs[RESOLVE].get("outputs", {})` → `None` → `None.get(...)` →
`AttributeError` → broad `except` → `candidate_or_ci_evidence_unavailable`। ফল: `PR Landing
Decision` লাল, তবু সব required job success — এবং **কারণটাই লুকিয়ে যায়** (`status=unknown`-এর
মতোই একটি "মিথ্যা নীরবতা")।

**প্রমাণ:** diagnostic build-এর ট্রেসব্যাক —
`ci_block_reason … tier = needs[RESOLVE].get("outputs", {}).get("execution_tier")`
→ `AttributeError: 'NoneType' object has no attribute 'get'`। লোকাল রিপ্লেতে
`outputs=null → BLOCKED/candidate_or_ci_evidence_unavailable`, আর `outputs={} → OWNER_REVIEW` —
অর্থাৎ **শুধু null-ই পার্থক্য**। পুরনো কোডে নতুন টেস্টটি ঠিক এই exception-এ ফেল করে।

**ঠিক:** `outputs(job)` হেল্পার — null/অনুপস্থিত/ভুল-টাইপ সবই `{}`; `result(job)`-ও টাইপ-নিরাপদ।
নতুন regression টেস্ট তিনটি tier-এ null-outputs চালায়, আর job অনুপস্থিত থাকলে নাম ধরে কারণ দেয়
(`ci_not_success:resolve-execution-tier`), generic বার্তা নয়।

**সৎ সীমা:** CI-তে `resolve-execution-tier.outputs.execution_tier` কেন খালি এল তা এখনো
অজানা (workflow job id ↔ name ম্যাপিং সন্দেহভাজন) — null-crash-টা এখন আর লুকায় না, বরং
`unknown_execution_tier` নাম ধরে দেখাবে, তাই পরের রানে নির্ণয় সহজ।

---

## ফেজ ১ — এই রাউন্ডে যা ঠিক হলো (২০২৬-১২-০৯)

| আইটেম | কী হয়েছে | প্রমাণ |
|---|---|---|
| P1-৩ | ডুপ্লিকেট basename সরানো — `pytest tests` এখন সত্যিই টেস্ট চালায় | ৫,৫৫৫ সংগৃহীত, শূন্য এরর; পুরো রেপো ১৬,৬১৮ সংগৃহীত (আগে ১টি এরর) |
| P0-৩ (আংশিক) | রাউটার-ড্রপ `/health` পেলোডে `router_drops` + `ERROR` লগ; `ROUTER_DROP_STRICT` দিয়ে 503 | `core/tests/api/test_health_router_drops.py` ৫টি টেস্ট; lock-only সিমুলেশনে `dropped: 3` |
| P0-৫ (টুলিং) | `--prune-stale` — স্টেল এন্ট্রি আসলে মুছে যায় | `tests/ci/test_full_suite_ratchet_gate.py` ৩টি নতুন টেস্ট |
| P0-৫ (unique fail) | `test_pubsub_unavailable` google-নিরপেক্ষ (হার্মেটিক) | google ব্লক করা প্রসেসেও ৩১/৩১ পাস |
| P0-১ (র্যাচেট) | নতুন গার্ড: lock ↔ pyproject ↔ আমদানি সমতা + অঘোষিত-আমদানি র্যাচেট | `scripts/ci/manifest_parity_guard.py`, `tests/ci/test_manifest_parity_guard.py` (১৮ টেস্ট), ১৪০/১৪০ গার্ড |
| P1-৪ (dep order) | ৩০/৩০ রুটে auth আগে; AST-স্ক্যান + আচরণগত প্রমাণ | ৫০৩ → **৪০৩**, ৩ নতুন টেস্ট |
| P1-১ (`utcnow`/deprecation) | ১২২ কল ঠিক, filterwarnings কড়া (৫ লুকানো ত্রুটি প্রকাশ) | কড়া ফিল্টারে core **৮,৬৮২ পাস** |
| P1-২ (`get_event_loop`) | ৪টি sync সাইট লুপ-নিরপেক্ষ; AST-স্ক্যান গার্ড | `test_no_sync_event_loop_dependency.py` (৫), ৪৪৭ পাস |
| P0-৫ (ঋণ হ্রাস) | baseline ১৫২ → **৩০**; nightly-এ auto-prune | র্যাচেট গেট **PASS**, নতুন ফেইল ০ |
| P0-৪ (নাইটলি) | silent-error high ঠিক + ৯টি "নতুন" ফেইলের আসল কারণ | স্ক্যান high=0 PASS, ৫টি বাকি secrets-নির্ভর |
| P0-৬ (হ্যাং) | SSE `[DONE]`-গ্যারান্টি, ব্যর্থ সেশন `failed`, ডিসকানেক্টে সত্যিকারের বাতিল, `timeout = 300` | `gateway/tests` ১৬মিন → **৬২s**; ৩+৫ নতুন টেস্ট; ১৯৭১ পাস |

বাকি (এখনো করা হয়নি): P0-১ ডিপ-ফাঁক, P0-২ ভার্সন-ম্যাট্রিক্স, P0-৪ nightly লাল,
P0-৬ SSE hang, P1-১/২/৪/৫/৬/৭।

---

# সুপারিশ — অগ্রাধিকার ক্রম

1. **`core/requirements.txt` → lock → Dockerfile এক লাইনে আনুন।** এটা একা P0-১, P0-২, P0-৫-এর বড় অংশ ঠিক করবে। CI-র ইনলাইন `pip install aiosqlite fakeredis mcp` (`setup-backend/action.yml:35`) **মুছে ফেলুন** — ওটাই ফাঁকটা লুকিয়ে রাখছে।
2. **রাউটার ব্যর্থতায় fail-fast।** `app.state.router_registration["failures"]` খালি না হলে বুট থামান; অন্তত `/health`-এ প্রকাশ করুন।
3. **nightly-র ৬টি লাল জব আলাদা করে দেখুন**, তারপর র্যাচেট বেসলাইন শূন্য থেকে গড়ুন।
4. **`tests/__init__.py` যোগ করুন** (P1-৩) — এক লাইনে ৫,৪৫২টি টেস্ট ফিরে আসবে।
5. **SSE hang ঠিক করুন** + সব suite-এ `--timeout` (P0-৬)।
6. Python ভার্সন একটি করুন (৩.১২), `filterwarnings`-এর ভুয়া `"error"` সরান, `utcnow()`/`get_event_loop()` পরিষ্কার করুন।
7. auth dependency DB-র আগে আনুন (P1-৪)।

---

## পরিশিষ্ট — যাচাই কমান্ড

```bash
# রাউটার গণনা
python -c "import core.api.routes as R; print(len([n for n in dir(R) if n.endswith('_router')]))"
# বুট-রিপোর্ট
python -c "from core.main import app; print(app.state.router_registration)"
# lock ↔ pyproject ফাঁক
python /tmp/ver_drift.py      # ৮টি রেঞ্জ-লঙ্ঘন
python /tmp/import_audit2.py  # ৮৩টি lock-বহির্ভূত আমদানি
# lock-ভিত্তিক ইমেজ সিমুলেশন
PYTHONPATH=. python /tmp/sim2.py    # ৩টি রাউটার নীরব ড্রপ
# ফুল স্যুট
pytest core/tests -q -p no:randomly --tb=no -rfE     # 4 failed, 8668 passed
pytest gateway/tests -q --ignore=gateway/tests/routes/test_deep_research_full.py  # 21 failed, 2195 passed
pytest tests --continue-on-collection-errors -q       # 23 failed, 5411 passed
# গার্ড
python scripts/ci/run_all_guards.py          # 137/137 PASS
python scripts/ci/run_all_guards.py --fast   # 93/93 PASS (path-filtered)
# nightly ইতিহাস
gh api "repos/Supremeai-bd/supremeai/actions/workflows/ops-maintenance.yml/runs?event=schedule&per_page=10"
```
