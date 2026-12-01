"""Deploy self-heal wiring guard — brain canary-loop regression gate (2026-12-01).

বাংলা: post-merge deploy-verify + rollback সেলফহিল-চক্রের রিগ্রেশন-গেট।
লাইভ-ব্যর্থতার দুটি স্তর এই টেস্ট আটকায়:
(১) deploy-leg-এর অতি-ছোট টাইমআউট (১৮০সে) free-tier Docker build (১০-২০ মিনিট)
    প্রতীক্ষায় সুস্থ-মার্জকেও ব্যর্থ-ঘোষণা করত → অনন্ত cancel/rollback-লুপ;
(২) rollback workflow-এর service-choice-এ runtime-সার্ভিস (core/brain) না-থাকায়
    পাইপলাইনের অটো-রোলব্যাক dispatch প্রতিবার invalid-choice-এ নীরব-ফেইল করত।
সেই-সাথে release-attestation SSOT-প্রতিশ্রুতি (#1050/#1060) রক্ষায়
core/health_routes.py-র inline env-চেইন-ফেরতও নিষিদ্ধ।
"""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
PIPELINE = ROOT / ".github" / "workflows" / "unified-pipeline.yml"
ROLLBACK = ROOT / ".github" / "workflows" / "deploy-rollback.yml"
HEALTH = ROOT / "core" / "health_routes.py"


def _load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_deploy_wait_timeout_covers_free_tier_builds() -> None:
    """deploy-leg-এর টাইমআউট ≥ ৬০০সে — free-tier build বাস্তবতা (#1099-family লাইভ-শিক্ষা)."""
    wf = _load(PIPELINE)
    steps = wf["jobs"]["deploy-render-services"]["steps"]
    timeouts = [
        int(step["env"]["RENDER_WAIT_TIMEOUT_SECONDS"])
        for step in steps
        if isinstance(step, dict)
        and isinstance(step.get("env"), dict)
        and "RENDER_WAIT_TIMEOUT_SECONDS" in step["env"]
    ]
    assert timeouts, "deploy leg must set RENDER_WAIT_TIMEOUT_SECONDS"
    assert all(t >= 600 for t in timeouts), (
        f"free-tier Docker builds need >=600s wait; got {timeouts} — "
        "অতি-ছোট টাইমআউট সুস্থ-মার্জকেও ব্যর্থ-ঘোষণা করে অনন্ত rollback-লুপ তৈরি করে"
    )


def test_rollback_lane_knows_every_runtime_service() -> None:
    """rollback workflow-এর choice+case-এ runtime-সার্ভিস (core/brain) বাধ্যতামূলক —
    অনুপস্থিত থাকলে পাইপলাইনের অটো-রোলব্যাক dispatch invalid-choice-এ নীরব-ফেইল করে."""
    wf = _load(ROLLBACK)
    dispatch = wf[True]["workflow_dispatch"]  # YAML: `on:` → key True
    options = dispatch["inputs"]["service"]["options"]
    for service in ("core", "brain"):
        assert service in options, f"rollback choice missing runtime service '{service}'"
    # resolve-targets জবের case-mapping-ও একই সার্ভিস চিনতে হবে
    resolve_job = wf["jobs"]["resolve-targets"]["steps"]
    scripts = [
        (step or {}).get("run", "")
        for step in resolve_job
        if isinstance(step, dict)
    ]
    joined = "\n".join(scripts)
    assert "brain) targets=brain" in joined, "rollback case-mapping missing brain"
    assert "core) targets=core" in joined, "rollback case-mapping missing core"


def test_release_payload_stays_on_ssot() -> None:
    """health_routes-এর release payload একমাত্র core.release_info SSOT থেকে —
    per-surface inline env-চেইনের ফেরত = attestation ভুয়া-অমিল (drift) নিষিদ্ধ."""
    src = HEALTH.read_text(encoding="utf-8")
    assert "from core.release_info import" in src, "release payload must use core.release_info SSOT"
    assert 'os.getenv("RENDER_GIT_COMMIT")' not in src, (
        "inline commit-env chain must not return — SSOT (core.release_info) is the only resolver"
    )


def test_guard_itself_is_wired_into_ci() -> None:
    """এই টেস্ট-ফাইল পাইপলাইনের pytest-লিস্টে ওয়্যার্ড-আছে কি না (#116-শ্রেণির গার্ড)."""
    raw = PIPELINE.read_text(encoding="utf-8")
    assert raw.count("tests/ci/test_deploy_selfheal_wiring.py") >= 2, (
        "নতুন টেস্ট-ফাইল অবশ্যই unified-pipeline.yml-এর pytest-লিস্টে (উভয় টিয়ার) যুক্ত থাকবে"
    )
