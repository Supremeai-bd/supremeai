import pytest

from core.effective_policy import ConfigurablePolicyStore


@pytest.fixture(autouse=True)
def _isolated_policy_store(monkeypatch, tmp_path):
    """বাংলা: ConfigurablePolicyStore ডিফল্টে repo-র config/effective_policy.json-এ
    persist করে — প্যাচ না করলে `browser_tasks: False`-জাতীয় admin write টেস্ট-রানে
    ট্র্যাক-করা runtime config-এ লিক করত এবং পরের টেস্ট (task_policy-র 'disabled'
    verdict) নীরবে দূষিত হত। এখন সব persist tmp_path-এ যায়।"""
    monkeypatch.setenv("POLICY_STORE_PATH", str(tmp_path / "effective_policy.json"))


def test_user_rules_override_admin_values_without_changing_features():
    store = ConfigurablePolicyStore()
    store.update_admin({"task_mode": "approval_first"}, {"browser_tasks": True})
    policy = store.update_user("user-1", {"task_mode": "draft_only"})

    assert policy.rules["task_mode"] == "draft_only"
    assert policy.sources["task_mode"] == "user"
    assert policy.features["browser_tasks"] is True


def test_user_policy_isolated_between_users():
    store = ConfigurablePolicyStore()
    store.update_user("user-1", {"allow_submissions": False})

    assert store.snapshot("user-1").rules["allow_submissions"] is False
    assert store.snapshot("user-2").rules["allow_submissions"] is True


def test_admin_can_disable_feature_for_all_users():
    store = ConfigurablePolicyStore()
    store.update_admin(features={"browser_tasks": False})

    assert store.snapshot("user-1").features["browser_tasks"] is False
