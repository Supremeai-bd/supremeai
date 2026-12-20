import os

import pytest


# 1. Test SUPABASE_SERVICE_ROLE_KEY check in production
# বাংলা মন্তব্য (#1580): পুরনো test `Settings().supabase_service_key` থেকে ValueError আশা করত —
# সেই property-guard ইচ্ছাকৃতভাবে সরানো হয়েছে: SSOT `config_classification` এখন key-টিকে
# CONDITIONAL ("backend service-client paths enabled" হলে লাগে) ধরে, আর production fail-fast
# `SUPABASE_URL`/`SUPABASE_KEY`/`ENCRYPTION_KEY`-এ। তবু key না থাকলে তা চুপচাপ হারায় না —
# boot/`/config/validation-report` রিপোর্টে "error" হিসেবে ধরা পড়ে। test এখন সেই আসল চুক্তি
# assert করে, এবং os.environ সরাসরি না বদলে monkeypatch দিয়ে (আগে ENV লিক হতো)।
def test_supabase_service_role_key_prod_check(monkeypatch):
    from core.configuration.config_classification import ConfigClass, get_config_spec
    from core.configuration.config_validation import build_config_validation_report

    spec = get_config_spec("SUPABASE_SERVICE_ROLE_KEY")
    assert spec is not None
    assert ConfigClass.SECRET in spec.classes
    assert ConfigClass.CONDITIONAL in spec.classes

    monkeypatch.setenv("ENV", "production")
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    report = build_config_validation_report(env="production")
    checks = {c.name: c for c in report.checks}
    assert checks["SUPABASE_SERVICE_ROLE_KEY"].status == "error"

    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "sb-role-present")
    report = build_config_validation_report(env="production")
    checks = {c.name: c for c in report.checks}
    assert checks["SUPABASE_SERVICE_ROLE_KEY"].status == "ok"
    assert "sb-role-present" not in report.model_dump_json(), "secret value must never be logged"


# 2. Test Rate Limiter Memory Limit
def test_rate_limiter_memory_limit():
    from core.rate_limit import _BOUNDED_CACHE_MAX

    assert _BOUNDED_CACHE_MAX <= 2000, "Fallback cache max size should be <= 2000"


# 3. Test Config RATE_LIMIT_USE_SIMPLIFIED prod default
def test_config_rate_limit_use_simplified_prod_default():
    from core.config import Settings

    os.environ["ENV"] = "production"
    # Ensure it's not set
    if "RATE_LIMIT_USE_SIMPLIFIED" in os.environ:
        del os.environ["RATE_LIMIT_USE_SIMPLIFIED"]

    # Should default to False in production
    s = Settings(_env_file=None)
    assert s.RATE_LIMIT_USE_SIMPLIFIED is False

    if "ENV" in os.environ:
        del os.environ["ENV"]
