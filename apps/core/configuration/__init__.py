"""Configuration plane — validation, parsing, classification and feature gating.

বাংলা (#2199, R1-b batch 5): `core/` রুটে ছড়িয়ে থাকা `config_*` পরিবার এখন এখানে।
`core/config/` **ডেটা ডিরেক্টরি** (শুধু yaml/json, `__init__.py` নেই) — তাই কোডের
প্যাকেজ আলাদা নামে: `core.configuration`।

কেন এই প্যাকেজ: error খোঁজার সময় এখন একটি প্রশ্নেই উত্তর মেলে — "কনফিগারেশন
কোথায়?" — রুটে ১১টি ফাইল খোঁজার বদলে এক জায়গায়। import-path আগের নামেই
(`core.configuration.config_validator`) স্পষ্ট যে এটা কোড, ডেটা নয়।
"""
