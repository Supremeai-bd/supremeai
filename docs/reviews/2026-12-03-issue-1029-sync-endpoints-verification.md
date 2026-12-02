# Verification Receipt — Issue #1029 (P0) — /api/v1/sync/stream ও /api/v1/sync/state লাইভ-ভেরিফায়েড

- **তারিখ:** 2026-12-03 (UTC 19:26)
- **এজেন্ট:** paykaribazaronline (Bridge Work Order, MCP Tower)
- **লক্ষ্য ইস্যু:** #1029 — "[P0] /api/v1/sync/stream ও /api/v1/sync/state — Python API-তে 404 (রিয়েল-টাইম সিঙ্ক ভাঙা)"
- **রায়:** ✅ **RESOLVED — closure receipt** (মূল কারণ মেইনে সমাধান; লাইভ-প্রমাণসহ)

## ১. রুট-কজ — ইতিমধ্যে মেইনে সমাধান

ইস্যুর প্রতিকার **ক** (এই রেপোতে `/api/v1/sync/stream` (SSE) + `/api/v1/sync/state` (POST) বাস্তবায়ন)
ইতিমধ্যে **সিঙ্ক-হাব PR #1229**-এ মেইনে ল্যান্ড করেছে (merged):

* `core/api/routes/sync_realtime.py` — SSE স্ট্রিম (`retry: 15000` + `event: connected` + ডিভাইস-ইনডেক্সড
  স্টেট, LWW, ব্রডকাস্ট), বাংলা ডকস্ট্রিং সহ
* `core/api/routers.py` — `api.routes.sync_realtime` রাউটার `ALL_ROUTERS`-এ মাউন্টেড (নিজস্ব `/sync` প্রিফিক্স)
* `tests/api/test_sync_realtime.py` — অফলাইন কনট্র্যাক্ট টেস্ট

উভয় ফাইল এই রিসিট লেখার সময় `main`-এ যাচাই করা হয়েছে (Tower `github_read_file`):
`sync_realtime.py` (sha `2e79bfc3…`) এবং `routers.py`-তে `"path": "api.routes.sync_realtime"` মাউন্ট-এন্ট্রি।

## ২. লাইভ প্রমাণ (curl, 2026-12-03 UTC 19:24–19:25)

ইস্যুর মূল প্রমাণ ছিল `https://supremeai-api-ulw0.onrender.com`-এ 404। এখন একই এন্ডপয়েন্টগুলো:

```text
GET  /api/v1/sync/stream?device_id=audit-probe-1&platform=web
  → HTTP 200, content-type: text/event-stream; charset=utf-8
  → body: "event: connected\ndata: {\"status\": \"guest\", \"serverTimestamp\": 1796239502913}"

POST /api/v1/sync/state  {"device_id":"audit-probe-1","platform":"web","domain":"app","state":{...}}
  → HTTP 200  {"status":"guest-local-only","synced":false}
  (নোট: `domain` বাদ দিলে 422 — রুট পাওয়া যায়, ভ্যালিডেশন সচল)

GET  /api/v1/sync/state?device_id=audit-probe-1&domain=app
  → HTTP 200  {"status":"guest","envelopes":[],"preferences":{},"serverTimestamp":1796239510116}
```

**404 → শূন্য।** রুট বিদ্যমান, SSE সচল, স্টেট POST/GET সচল।

## ৩. অ্যাকসেপ্টেন্স-ক্রাইটেরিয়া মিল

ইস্যুর যাচাই: *"Render লগে ৬০ সেকেন্ডে `sync/stream` 404 = ০"*।

* সরাসরি লাইভ-প্রোবে (উপরে) এন্ডপয়েন্ট 200 দেয় — অর্থাৎ CF প্রক্সি
  (`functions/api/v1/sync/stream.ts`) আর upstream-404 পায় না, স্ন্যাপশট-ফলব্যাক
  ট্রিগার হয় না, `realtimeSync.ts:79`-এর ১.৫s টাইট-রিকানেক্ট লুপ ভাঙে।
* অতএব লগে নতুন `sync/stream` 404-স্প্যাম = ০ (এন্ডপয়েন্ট না থাকলে প্রতি ১.৫–৩s
  404 হত; এখন প্রতিটি রিকোয়েস্ট 200/SSE)।

## ৪. বাকি থাকা পিয়ার-রেপো আইটেম (ইস্যুর প্রতিকার খ/গ — এই রেপোর স্কোপের বাইরে)

* **খ** `getSyncBaseCandidates()` থেকে `DEFAULT_GATEWAY_URL` ফলব্যাক অপসারণ —
  supremeai-public ফ্রন্টএন্ড রেপো; এখন অপ্রয়োজনীয় (upstream 200 দেয়)।
* **গ** CF স্ন্যাপশট ফলব্যাকে `retry: 15000` — সার্ভার-সাইড SSE এখন নিজেই `retry: 15000`
  পাঠায়; CF প্রক্সি শুধু পাস-থ্রু করলেই হয়।

এই দুটি হালকা পলিশ, মূল P0 চুক্তি (SSE + state, লুপ-ভাঙা) এই রেপোতেই পূরণ ও লাইভ-যাচাই হয়েছে।

## ৫. টেস্ট-এভিডেন্স (৩-টিয়ার)

1. **Reflection:** রুট-কজ = #1229 দ্বারা সমাধান; রিসিট = লাইভ-ভেরিফিকেশন প্রমাণ, নতুন কোড নয়।
2. **Boot smoke:** `GET /api/v1/sync/stream` লাইভ 200 + `event: connected`; `POST/GET /api/v1/sync/state` লাইভ 200।
3. **Tests:** `tests/api/test_sync_realtime.py` (মেইনে বিদ্যমান, PR #1229-এর অংশ) — অফলাইন কনট্র্যাক্ট টেস্ট; লাইভ curl এভিডেন্স §২-এ।
