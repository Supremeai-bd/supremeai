"""DEPRECATED — বাস্তবায়ন core/health/comprehensive_check.py-তে সরা হয়েছে (Issue #1087 রায় ১)।

বাংলা মন্তব্য: সমান্তরাল হেলথ-সত্য-উৎস দূর করতে ComprehensiveHealthChecker এখন
`core.health.comprehensive_check`-এ — একক public API `core.health.health_monitor`
(get_health_monitor() singleton)। এই ফাইল শুধু পুরনো নাম-চুক্তি রক্ষা করে (বিদ্যমান
importer ভাঙে না): `core.health_check` থেকে আসা প্রতিটি নাম এখন একই বস্তুর re-export।
নতুন কোড `core.health.health_monitor` (অথবা ভারী চেকে সরাসরি
`core.health.comprehensive_check`) ব্যবহার করবে; এই legacy পাথে নতুন import
নিষিদ্ধ — .importlinter চুক্তি অনুযায়ী।
"""

# legacy re-export (#1087 রায় ১) — noqa: এগুলোই এই shim-এর একমাত্র উদ্দেশ্য
from core.contracts.canonical_status import HealthStatus  # noqa: F401
from core.health.comprehensive_check import (  # noqa: F401
    ComprehensiveHealthChecker,
    HealthCheckResult,
    health_checker,
)
