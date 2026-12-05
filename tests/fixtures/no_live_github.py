"""Shared autouse fixture: no test may reach a live GitHub repo with the runner's credentials.

Imported by tests/conftest.py, core/tests/conftest.py and gateway/tests/conftest.py.
"""


# বাংলা (2026-12-03 লিক): একটি টেস্টের mock পুরনো হয়ে যাওয়ায় token-ওয়ালা agent sandbox-এ
# `pytest` চালালেই লাইভ PR-এর queue label বদলে যাচ্ছিল (admin-hold মুছে rank বসানো সহ)।
# CI-র test step-এ token নেই বলে সেখানে ধরা পড়েনি। নিরাপত্তা-জাল: টেস্ট চলাকালীন GitHub
# credential সরানো ও gh-এর config খালি tmp-এ — কোনো টেস্ট আর আসল repo-তে লিখতে পারবে না।
# কোনো টেস্টের token দরকার হলে সে নিজে monkeypatch.setenv করে (এই fixture-এর পরে চলে)।
import pytest as _pytest

_GH_CREDENTIAL_ENV = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")


@_pytest.fixture(autouse=True)
def _no_live_github_credentials(monkeypatch, tmp_path_factory):
    for name in _GH_CREDENTIAL_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GH_CONFIG_DIR", str(tmp_path_factory.getbasetemp() / "gh-config-empty"))
