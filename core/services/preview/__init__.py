"""লাইভ-প্রিভিউ বিল্ড-টুলকিট (অভ্যন্তরীণ প্যাকেজ)।

বাংলা: আগে একটি ১৪০০-লাইনের ``live_preview.py`` ছিল; এখন দায়িত্ব-ভাগ করা:
``limits`` (সীমা+SRI+ডেটা-টাইপ) · ``paths`` (পাথ ভ্যালিডেশন) ·
``typescript`` (TS/JSX স্ট্রিপার) · ``resolve`` (ইমপোর্ট→ফাইল) ·
``document`` (HTML শেল/বুট) · আর public ``core.services.live_preview``।
"""
