# Defensive Audit Checklist (own-code review)

নিজের code-এর defensive review-এর জন্য per-class **confirmation gate**-এর তালিকা।
নিয়ম একটাই: **প্রমাণ ছাড়া দাবি নয়** — প্রতিটি class-এর জন্য "Claim only if"
(কী প্রমাণ থাকলে তবেই finding বলা যাবে) আর "NOT proof" (ভুলবশত প্রমাণ ভাবা যাবে না)
দেওয়া আছে। এটা CI failure triage-এর 7-Question Gate
(`ops/ci/failure_triage.py`-এর `gate` field) আর PR AI review-এর checklist
হিসেবে ব্যবহারের জন্য।

> উৎস-স্বীকৃতি: Confirmation-gate ধারণা ও গঠন (প্রতি class-এ "or-it-didn't-happen"
> gate + false-positive trap list) অনুপ্রাণিত হয়েছে
> [elementalsouls/Claude-BugHunter](https://github.com/elementalsouls/Claude-BugHunter)
> থেকে (code: MIT; content: CC BY 4.0)। এখানকার প্রতিটি item আমাদের নিজের
> stack-এর জন্য defensive ভাষায় পুনর্লেখা।

## Universal evidence rules (সব class-এর আগে)

1. **Terminal/log evidence first:** "ঠিক হয়েছে/ভাঙা আছে" দাবির আগের শর্ত —
   আসল command output (exit code, test result, response body)। নিজের চোখে
   না দেখা আচরণ দাবি নয়।
2. **NOT proof (সাধারণ trap):** error message-এ input echo হওয়া, শুধু
   status-code বদলানো, শুধু দেরি হওয়া, কোড দেখে "নিরাপদ মনে হওয়া" — কোনোটাই
   প্রমাণ নয়।
3. **Scope rule:** শুধু নিজের repo/owned surface-এ প্রয়োগ করো; তৃতীয় পক্ষের
   system-এ active probe আমাদের scope নয়।

## Per-class gates

### SSRF (Server-Side Request Forgery)
- **Claim only if:** server নিজে user-supplied URL fetch করে এমন আচরণের
  প্রমাণ আছে (outbound request log / canary hit) **এবং** allowlist বা
  metadata-IP (169.254.169.254) blocklist কোডে নেই।
- **NOT proof:** শুধু error message-এ URL ফিরে আসা; external URL-এ আলাদা
  error code (validator থেকেও আসতে পারে)।
- **দেখবো কোথায়:** URL-fetching feature (link preview, webhook test, import),
  `httpx/requests.get(user_url)` pattern।

### IDOR / Broken Object Level Authorization
- **Claim only if:** কোনো route resource id নেয় কিন্তু ownership/tenant
  check নেই — অন্য user-এর id দিয়ে পড়া/বদলানোর প্রমাণসহ।
- **NOT proof:** শুধু frontend-এ button hidden থাকা।
- **দেখবো কোথায়:** `GET/PATCH /{id}` route গুলো; ownership predicate আছে কিনা।

### Authentication / OAuth / JWT
- **Claim only if:** এর একটির প্রমাণ — `state`/`nonce` যাচাই নেই; redirect_uri
  exact-match allowlist ছাড়া; JWT `alg` pin করা নেই বা `exp` যাচাই নেই;
  refresh token rotation নেই।
- **NOT proof:** শুধু "secret কোডে আছে" (leaked হলে সেটা আলাদা finding +
  rotate করতে হবে, auth-design flaw নয়)।
- **দেখবো কোথায়:** token verify middleware, OAuth callback handler।

### CORS
- **Claim only if:** credentialed request-এ `Access-Control-Allow-Origin`
  user-origin প্রতিফলিত হয় (`*` + credentials দুটোই হলে সরাসরি FAIL)।
- **NOT proof:** শুধু `*` থাকা credential ছাড়া public GET-এ।
- **দেখবো কোথায়:** CORS middleware config।

### Injection (SQL / command / template)
- **Claim only if:** untrusted input string-concat দিয়ে query/command/
  template তৈরি হয় এমন কোডের প্রমাণ (grep: `+ var +`, f-string SQL,
  `shell=True`, `render_template_string(user_input)`)।
- **NOT proof:** শুধু input field থাকা (parameterized হলে নিরাপদ)।
- **দেখবো কোথায়:** DB query গুলো, subprocess call গুলো।

### File Upload
- **Claim only if:** extension/content-type whitelist নেই, **বা** random
  storage নাম নেই, **বা** executable/served directory-তে upload থাকে —
  অন্তত একটা প্রমাণসহ।
- **NOT proof:** শুধু upload endpoint থাকা।
- **দেখবো কোথায়:** upload route, storage path construction।

### Insecure Deserialization
- **Claim only if:** untrusted input-এ `pickle.loads`, `yaml.load` (unsafe),
  অথবা সমমানের unsafe parser-এর প্রমাণ।
- **NOT proof:** `json.loads` (নিরাপদ parser)।
- **দেখবো কোথায়:** request body parse করার জায়গা।

### Race Condition / Idempotency
- **Claim only if:** state-changing endpoint (payment, quota, status)-এ
  idempotency key বা unique constraint/lock নেই, আর double-submit-এর
  প্রমাণ আছে।
- **NOT proof:** শুধু "async code আছে"।
- **দেখবো কোথায়:** POST handlers, quota/billing paths।

### API Misconfiguration
- **Claim only if:** debug/admin endpoint unauthenticated, **বা** production-এ
  verbose stack-trace error, **বা** mass-assignment (request-এর সব field
  সরাসরি model-এ) — প্রমাণসহ।
- **NOT proof:** শুধু health endpoint public থাকা।
- **দেখবো কোথায়:** route registration, error handler, pydantic model config।

### Secrets Handling
- **Claim only if:** secret log/error/response-এ যায়, অথবা `.env`
  version control-এ আছে — grep প্রমাণসহ।
- **NOT proof:** env var নাম code-এ থাকা (সেটা স্বাভাবিক)।
- **দেখবো কোথায়:** logging call, exception handler, `.gitignore`।

## Reporting gate (7 questions, সংক্ষেপে)

কোনো finding "fixed/open" বলার আগে: ① প্রমাণ আছে? ② scope-এ (আমাদের code)?
③ impact জানা? ④ reproducible? ⑤ known-flake pattern নয়? ⑥ fix lane আছে?
⑦ automation policy অনুমতি দেয়? — উত্তর মিলিয়ে
`ops/ci/failure_triage.py`-এর gate outcome: **pass / kill / chain / downgrade**।
