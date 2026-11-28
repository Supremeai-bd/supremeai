"""core.services.inbox — Universal Inbox backend (T4, plan §T4).

বাংলা: সব কথোপকথন-চ্যানেলের **এক সৎ registry** + aggregation contract।
স্ট্যাটাস সবসময় বাস্তব config থেকে আসে (env presence) — কখনো বানানো
"connected" ভান নয়; personal channels (Messenger/Instagram/WhatsApp/SMS/Call)
আজ web-এ connect হয় না — সেই দরজা Android APK bridge (OA-007), তাই
স্ট্যাটাস ``apk_bridge`` হলো সত্য, ব্যর্থতা নয়।
"""
