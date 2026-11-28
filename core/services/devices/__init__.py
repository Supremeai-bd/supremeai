"""core.services.devices — device-session registry (T5 sync contract, plan §T5).

বাংলা: Android APK bridge (supremeai-public, OA-007)-এর monorepo-দরজা।
APK user-permission নিয়ে device-এ notification/reply পড়ে — এই registry-তে
device-session নিবন্ধিত হয় এবং sync contract দিয়ে ইভেন্ট আসে। চুক্তি:

* শুধুমাত্র **user-permission** surface — unofficial API/scraping নয়;
* ইভেন্ট-চ্যানেল বৈধতা একমাত্র উৎস `core.services.inbox.registry`-র
  ``apk_bridge`` সেট থেকে (import — কোনো কপি নয়);
* fail-closed: pairing ছাড়া sync বারিত, storage unconfigured হলে routes 503।
"""
