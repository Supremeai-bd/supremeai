"""DEPRECATED shim — CONFIG MERGE (Issue #1086): সব বাস্তবায়ন এখন core/config_validator.py-তে।

বাংলা মন্তব্য (#1086): config_validation.py-এর সত্যিকারের বাস্তবায়ন
(SettingsValidationMixin, ConfigCheck, ConfigValidationReport, env-লেভেল
build_config_validation_report) এখন স্কিমা-চালিত ইঞ্জিনের সাথে এক মডিউলে
(core/config_validator.py) — দুই রায়ের ড্রিফট কাঠামোগতভাবে বন্ধ। এই ফাইল
শুধু re-export shim — ৬ importer (core/config.py-র relative import সহ)
অপরিবর্তিত থাকে; পরবর্তী রিলিজে মুছে ফেলার প্রার্থী (মডিউল-র্যাচেট ১০ → ৯)।
"""

from core.configuration.config_validator import (  # noqa: F401 — re-export contract (#1086)
    PLATFORM_APEX_HOSTS,
    ConfigCheck,
    ConfigValidationReport,
    SettingsValidationMixin,
    _FORMAT_CHECKS,
    _REQUIRED_VARS,
    build_config_validation_report,
)
