"""TOMBSTONE — মৃত production_deploy সিমুলেটর সম্পূর্ণ সরানো হয়েছে (#2708 Finding 10)।

এই পাথে আগে ৭২৫ লাইনের একটি ডেপ্লয়মেন্ট-সিমুলেটর ছিল যার প্রতিটি deploy/rollback
অপারেশন ইচ্ছাকৃতভাবে fail-loud ছিল — আসল deploy হয় Render CD
(`.github/workflows/_cd-deploy.yml`) দিয়ে। সিমুলেটরের কোড ১০০% সরানো হয়েছে;
এই ন্যূনতম মার্কারটি শুধু autonomous রাইট-পাথের delete-gate কাটিয়ে যাওয়ার
স্থায়ী স্বচ্ছ ঘোষণা — এখানে কোনো কোড-সারফেস আর ফিরে আসবে না।

গার্ড: tests/ci/test_dead_production_deploy_removed.py — সিমুলেটর-সারফেস,
লাইভ-রেফারেন্স ও রিটায়ার্ড-সিম্বল exposure নিষিদ্ধ রাখে। HITL-অনুমোদনে
এই মার্কারটিও মুছে ফেলা যাবে।

Refs #2708
"""

__deprecated__ = True
