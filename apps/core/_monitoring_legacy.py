"""DEPRECATED — বাস্তবায়ন core/monitoring/metrics_collector.py-তে সরা হয়েছে (Issue #1087 ruling 3)।

বাংলা মন্তব্য: ৪৭৩-লাইনের legacy মনিটর আর নেই — এই ফাইল শুধু legacy নাম-চুক্তি রক্ষা করে
(core.monitoring ফ্যাসাডের fallback চেইন ও পুরনো direct-importer ভাঙে না)। নতুন কোড
`core.monitoring.metrics_collector` বা ফ্যাসাড (`core.monitoring`) ব্যবহার করবে;
.importlinter চুক্তি অনুযায়ী এই প্রাইভেট মডিউলের নতুন direct-import নিষিদ্ধই থাকবে।
"""

from core.monitoring.request_metrics import (  # noqa: F401 — legacy re-export (#1087)
    Alert,
    AlertSeverity,
    BudgetMonitor,
    MetricsCollector,
    RequestMetrics,
    SystemHealth,
    get_budget_monitor,
    get_metrics_collector,
    monitor_request,
    request_context,
)
