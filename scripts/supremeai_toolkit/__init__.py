"""SupremeAI Toolkit — ইউনিফায়েড স্ক্রিপ্ট টুলচেইন (group:foundation-closeout #2403).

# বাংলা মন্তব্য: এই প্যাকেজটি রিপোজিটরির বিচ্ছিন্ন ৩৯০+ স্ক্রিপ্টকে একটি মডুলার,
# বুদ্ধিমান সেন্ট্রাল টুলে সমন্বিত করার ফাউন্ডেশন (seq:1)। Golden Rule:
# "Clean up-এর আগে Reusability Check — beneficial কিছু কোনো অবস্থাতেই ডিলিট করা যাবে না।"
# তাই প্রথম ক্ষমতা = Reusability Audit (প্রমাণ-ভিত্তিক verdict, কখনোই স্বয়ংক্রিয় ডিলিট নয়)।
# এখন শুধু Plan Guard (duplicate-plan স্ক্যান — scan_duplicate_plans.py-এর পোর্টেবল
# উত্তরাধিকার) বাকি। cli / harvest / reusability_audit / standalone_check কোনো caller
# ছাড়াই পড়ে ছিল; ২০২৬-১২ dead-code অডিটে (ব্যাচ ৭) মোছা হয়েছে — সেই কাজ এখন
# scripts/ci/architecture_gap_guardian.py + docs/reviews/2026-12-07-unreachable-modules-audit.csv করে।

Usage:
    python scripts/supremeai_toolkit/plan_guard.py --help
"""

__version__ = "0.4.0"
__all__ = ["plan_guard"]
