"""বাংলা: নতুন workflow/job নয়; privileged audit শুধু existing main-nightly arm-এ।"""

from pathlib import Path

import yaml
from nightly_ops_support import nightly_workflow

ROOT = Path(__file__).resolve().parents[2]


def test_existing_daily_key_arm_owns_bounded_audit_and_history():
    data = nightly_workflow(loader=yaml.BaseLoader)
    job = data["jobs"]["daily-key-health-sweep"]
    assert "refs/heads/main" in job["if"]
    assert "github.event_name == 'schedule'" in job["if"]
    assert "0 21 * * *" not in job["if"]
    assert ",daily-key-health-sweep," in job["if"]
    steps = job["steps"]
    audit = next(
        step for step in steps if "llm_key_model_audit.py" in step.get("run", "")
    )
    assert "!cancelled()" in audit["if"]
    assert "max_requests=0" in audit["run"]
    assert "max_requests=80" in audit["run"]
    assert '--max-requests "$max_requests"' in audit["run"]
    assert "--max-models 4" in audit["run"]
    assert "--deadline 240" in audit["run"]
    assert "SUPABASE_SERVICE_ROLE_KEY" not in audit["env"]
    assert "INFISICAL_CLIENT_SECRET" in audit["env"]
    assert (
        "vars.LLM_AUDIT_FREE_ACCOUNT_SMOKE"
        in audit["env"]["LLM_AUDIT_FREE_ACCOUNT_SMOKE"]
    )
    assert "--free-account-smoke" in audit["run"]
    artifact = next(
        step
        for step in steps
        if step.get("with", {}).get("path") == "ci-reports/llm-key-model-audit.json"
    )
    assert artifact["if"] == "always()"
    assert artifact["with"]["retention-days"] == "30"
    assert artifact["with"]["if-no-files-found"] == "error"
    verifier = next(
        step for step in steps if "daily_key_verifier.py" in step.get("run", "")
    )
    assert "!cancelled()" in verifier["if"]
    assert steps.index(audit) < steps.index(artifact) < steps.index(verifier)
    assert not any(
        "llm" in name.lower() and "audit" in name.lower() for name in data["jobs"]
    )


def test_nightly_preflight_bootstraps_before_loading_repository_code():
    # বাংলা: clean hosted runner-এ checkout-এর আগে repo-local action load করা যায় না।
    data = nightly_workflow(loader=yaml.BaseLoader)
    job = data["jobs"]["resolve-execution-tier"]
    steps = job["steps"]
    checkout = [
        i
        for i, step in enumerate(steps)
        if step.get("uses", "").startswith("actions/checkout@")
    ]
    assert checkout, (
        "preflight needs an external checkout before any repository-local code"
    )
    # বাংলা (#2080 Phase 3): "repository code" মানে **রিপো-পাইথন চালানো** ধাপ —
    # `run:` যেটা `scripts/` থেকে কিছু চালায়। আগের সংজ্ঞা `uses: ./`-কেও ধরত,
    # অথচ একটা লোকাল কম্পোজিট (`.github/actions/python-setup`) পাইথন চালায় না —
    # সেটা বুটস্ট্র্যাপের অংশ, রিপো-কোড নয়। ফলে preflight কম্পোজিটে সরানোর পর
    # টেস্টটা নিজের সংজ্ঞার কারণেই লাল হচ্ছিল (repo-তে আগে থেকেই)।
    local_code = [
        i
        for i, step in enumerate(steps)
        if "ops/" in step.get("run", "") or "scripts/" in step.get("run", "")
    ]
    assert local_code and checkout[0] < min(local_code)
    # বাংলা (#2080 Phase 3): preflight এখন `./.github/actions/python-setup` কম্পোজিট
    # ব্যবহার করে (ডুপ্লিকেট-বর্জনের জন্য একটাই জায়গা), আর সেই কম্পোজিটের ভেতরেই
    # pinned `actions/setup-python@` বসানো। তাই এখানে **সরাসরি** setup-python খোঁজা
    # মানে চুক্তিটা নয়, বাস্তবায়নের আকৃতিটা পিন করা — আর কম্পোজিটে সরানোর পরেই
    # টেস্টটা অকারণে ভাঙল (repo-তে আগে থেকেই লাল ছিল)। এখন চুক্তিটাই যাচাই করি:
    # checkout → python setup (সরাসরি বা কম্পোজিটের ভেতরে) → repo-local কোড।
    setup = next(
        (
            i
            for i, step in enumerate(steps)
            if step.get("uses", "").startswith(("actions/setup-python@", "./.github/actions/python-setup"))
        ),
        None,
    )
    assert setup is not None, "preflight-এ python setup ধাপ নেই (সরাসরি বা কম্পোজিটে)"
    if steps[setup]["uses"].startswith("./"):
        composite = (ROOT / steps[setup]["uses"] / "action.yml").read_text(encoding="utf-8")
        assert "actions/setup-python@" in composite, (
            "কম্পোজিট python-setup-এ pinned actions/setup-python নেই — তাহলে preflight "
            "চুক্তি (pinned রানটাইম) ভাঙে"
        )
    assert checkout[0] < setup < min(local_code)
    assert steps[checkout[0]]["with"]["persist-credentials"] == "false"
    assert (
        job["outputs"]["execution_tier"]
        == "${{ steps.runner-check.outputs.execution_tier }}"
    )
    assert (
        job["outputs"]["is_local_online"]
        == "${{ steps.runner-check.outputs.is_local_online }}"
    )
    assert "refs/heads/main" in job["if"]
    tier_check = next(step for step in steps if step.get("id") == "runner-check")
    assert tier_check["env"]["ALLOW_LOCAL_CI"] == "true"
    assert tier_check["env"]["GH_TOKEN"]
