-- Retire browser-use / OpenHands integration flags (Refs #1742).
-- বাংলা: দুটো adapter-কে কেউ import করত না; native বিকল্প আছে —
--   * browser automation → browser/autonomous_browser.py (Playwright/CDP, SemanticDOM
--     → vision → HITL cascade, URL policy, browsing memory)
--   * coding agent → headless agent registry (gemini-cli, cline, aider …)
-- code থেকে flag সরানো হয়েছে (core/feature_flags.RUNTIME_FLAG_NAMES-এ আর নেই), তাই
-- DB row থাকলে admin flag list-এ "ভূত" হিসেবে দেখাত অথচ set_flag প্রত্যাখ্যান করত।
-- 20261206 seed (ON CONFLICT DO NOTHING) নতুন project-এ row দুটো বসালেও এই migration
-- পরে চলে মুছে দেয়। Idempotent: আবার চালালে 0 row।

DELETE FROM public.feature_flags
WHERE feature_name IN ('browser_use_enabled', 'openhands_enabled');
