"""বাংলা: নতুন workflow/job নয়; privileged audit শুধু existing main-nightly arm-এ।"""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_existing_daily_key_arm_owns_bounded_audit_and_history():
    data = yaml.load(
        (ROOT / ".github/workflows/ops-maintenance.yml").read_text(),
        Loader=yaml.BaseLoader,
    )
    job = data["jobs"]["daily-key-health-sweep"]
    assert "refs/heads/main" in job["if"]
    assert "0 21 * * *" in job["if"]
    assert ",daily-key-health-sweep," in job["if"]
    steps = job["steps"]
    audit = next(
        step for step in steps if "llm_key_model_audit.py" in step.get("run", "")
    )
    assert "!cancelled()" in audit["if"]
    assert "--max-requests 80" in audit["run"]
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
