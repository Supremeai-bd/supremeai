"""Deploy self-heal wiring guard — brain canary-loop regression gate (2026-12-01).

বাংলা: post-merge deploy-verify + rollback সেলফহিল-চক্রের রিগ্রেশন-গেট।
লাইভ-ব্যর্থতার দুটি স্তর এই টেস্ট আটকায়:
(১) deploy-leg-এর অতি-ছোট টাইমআউট (১৮০সে) free-tier Docker build (১০-২০ মিনিট)
    প্রতীক্ষায় সুস্থ-মার্জকেও ব্যর্থ-ঘোষণা করত → অনন্ত cancel/rollback-লুপ;
(২) rollback workflow-এর service-choice-এ runtime-সার্ভিস (core/brain) না-থাকায়
    পাইপলাইনের অটো-রোলব্যাক dispatch প্রতিবার invalid-choice-এ নীরব-ফেইল করত।
সেই-সাথে release-attestation SSOT-প্রতিশ্রুতি (#1050/#1060) রক্ষায়
core/api/routes/health_routes.py-র inline env-চেইন-ফেরতও নিষিদ্ধ।
"""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
PIPELINE = ROOT / ".github" / "workflows" / "unified-pipeline.yml"
from workflow_split_support import unified_jobs  # noqa: E402 — unified umbrella + _ci-*.yml অংশ (একই রান)
DEPLOY = ROOT / ".github" / "workflows" / "_cd-deploy.yml"
# বাংলা: rollback lane এখন reusable `_cd-rollback.yml` (`unified-pipeline.yml` → `cd-rollback` দিয়ে কল হয়)।
ROLLBACK = ROOT / ".github" / "workflows" / "_cd-rollback.yml"
# #2199: health routes moved to core/api/routes/ with the other route modules
HEALTH = ROOT / "core" / "api" / "routes" / "health_routes.py"


def _load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_deploy_wait_timeout_covers_free_tier_builds() -> None:
    """deploy-leg-এর টাইমআউট ≥ ৬০০সে — free-tier build বাস্তবতা (#1099-family লাইভ-শিক্ষা)."""
    wf = _load(DEPLOY)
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
    wf = _load(PIPELINE)
    dispatch = wf[True]["workflow_dispatch"]  # YAML: `on:` → key True
    options = dispatch["inputs"]["rollback_service"]["options"]
    for service in ("core", "brain"):
        assert service in options, f"rollback choice missing runtime service '{service}'"
    # resolve-targets জবের case-mapping-ও একই সার্ভিস চিনতে হবে
    resolve_job = _load(ROLLBACK)["jobs"]["rollback-resolve-targets"]["steps"]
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


def test_no_workflow_reads_another_jobs_steps() -> None:
    """বাংলা (#1468): `steps.<id>` শুধু নিজের job-এ দৃশ্যমান; অন্য job-এর step পড়লে মান
    নীরবে ফাঁকা হয়। deploy-rollback-এর `steps.resolve-sha` এভাবেই প্রতিটি rollback
    ("Target  is not an ancestor") ১০০% ব্যর্থ করত — সব workflow-এ এই শ্রেণি নিষিদ্ধ।"""
    import json
    import re

    offenders = []
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        for name, job in (_load(path).get("jobs") or {}).items():
            steps = job.get("steps") or []
            ids = {step.get("id") for step in steps if isinstance(step, dict) and step.get("id")}
            blob = json.dumps(steps) + json.dumps(job.get("outputs") or {})
            for ref in sorted(set(re.findall(r"steps\.([A-Za-z0-9_-]+)\.", blob)) - ids):
                offenders.append(f"{path.name}:{name}:steps.{ref}")
    assert not offenders, f"cross-job steps.* references are always empty: {offenders}"


def test_rollback_job_receives_resolved_sha_via_job_output() -> None:
    """বাংলা (#1468): resolved SHA job output হয়ে rollback leg-এ পৌঁছায়; ফাঁকা হলে স্পষ্ট ত্রুটি।"""
    wf = _load(ROLLBACK)
    resolve, rollback = wf["jobs"]["rollback-resolve-targets"], wf["jobs"]["rollback"]
    assert resolve["outputs"]["target_sha"] == "${{ steps.resolve-sha.outputs.resolved }}"
    wanted = "${{ needs.rollback-resolve-targets.outputs.target_sha }}"
    by_name = {step.get("name", ""): step for step in rollback["steps"]}
    ancestor = by_name["Validate that the target SHA is an ancestor of dispatch main"]
    assert ancestor["env"]["TARGET_SHA"] == wanted
    assert '[ -z "$TARGET_SHA" ]' in ancestor["run"]
    steps = {step["id"]: step for step in rollback["steps"] if "id" in step}
    assert steps["deploy"]["env"]["EXPECTED_SHA"] == wanted
    assert steps["attest"]["env"]["EXPECTED_SHA"] == wanted


def test_auto_rollback_is_opt_in_pinned_and_uses_rollback_choices() -> None:
    """বাংলা (#1468): production-এ required reviewer নেই — auto rollback শুধু
    vars.AUTO_ROLLBACK_ENABLED=='true' হলে; target একই service-এর verified previous live SHA
    (shallow checkout-এর literal "HEAD~1" নয়); deploy-registry নাম rollback choice-এ ম্যাপ।"""
    steps = _load(DEPLOY)["jobs"]["deploy-render-services"]["steps"]
    step = next(s for s in steps if s.get("name") == "Auto-dispatch rollback after verified release or canary failure")
    run = step["run"]
    condition = " ".join(str(step["if"]).split())
    assert "failure()" in condition
    assert "steps.deploy.outcome == 'success'" in condition
    assert "steps.attest.outcome == 'failure'" in condition
    assert "steps.canary.outcome == 'failure'" in condition
    assert step["env"]["AUTO_ROLLBACK_ENABLED"] == "${{ vars.AUTO_ROLLBACK_ENABLED }}"
    assert '"${AUTO_ROLLBACK_ENABLED:-}" != "true"' in run
    assert 'target="${ROLLBACK_TARGET_SHA:-}"' in run
    assert "${CURRENT_SHA}^" not in run
    assert step["env"]["ROLLBACK_TARGET_SHA"] == "${{ steps.deploy.outputs.rollback_target_sha }}"
    assert "No distinct verified last-known-good target" in run
    assert "HEAD~1" not in run and "2>/dev/null ||" not in run, "dispatch errors must not be masked"
    assert "scraper) rollback_service=browser" in run
    assert "mcp) rollback_service=mcp-tower" in run
    rollback_wf = _load(PIPELINE)
    triggers = rollback_wf.get("on", rollback_wf.get(True))  # YAML 1.1: `on` → True
    options = set(triggers["workflow_dispatch"]["inputs"]["rollback_service"]["options"])
    assert {"api", "core", "brain", "browser", "mcp-tower"} <= options
    assert '-f rollback_service="$rollback_service"' in run
    assert "gh workflow run unified-pipeline.yml --ref main" in run


def test_rollback_dispatch_is_exclusive_lane() -> None:
    """বাংলা (deploy-rollback একীভূতকরণ): rollback dispatch-এ শুধু rollback job চলে —
    preflight/deploy/cleanup/mirror ইত্যাদি skip; rollback নিজস্ব concurrency group-এ (main push-এর
    পেছনে আটকে না, pending push-কেও cancel না করে); default `none` মানে সাধারণ রান।"""
    wf = _load(PIPELINE)
    jobs = unified_jobs()
    rollback_jobs = _load(ROLLBACK)["jobs"]
    inputs = wf[True]["workflow_dispatch"]["inputs"]
    assert inputs["rollback_service"]["default"] == "none"
    assert "'rollback'" in wf["concurrency"]["group"]
    lane = "github.event_name == 'workflow_dispatch' && inputs.rollback_service != 'none'"
    assert jobs["cd-rollback"]["if"] == lane
    assert jobs["cd-rollback"]["uses"] == "./.github/workflows/_cd-rollback.yml"
    assert jobs["cd-rollback"]["secrets"] == "inherit"
    assert rollback_jobs["rollback-resolve-targets"]["if"] == "inputs.rollback_service != 'none'"
    assert rollback_jobs["rollback"]["if"] == "inputs.rollback_service != 'none' && github.ref == 'refs/heads/main'"
    assert rollback_jobs["rollback"]["needs"] == "rollback-resolve-targets"
    # Bengali: independent housekeeping/mirror workflows নিজের dispatch guard রাখে;
    # rollback lane-এর সঙ্গে unified deploy DAG-এ আর জুড়ে থাকে না.
    for name in ("resolve-execution-tier", "cd-deploy"):
        assert "inputs.rollback_service == 'none'" in str(jobs[name].get("if", "")), name
    assert "ci-ops-sync" not in jobs and "ci-mirror-sync" not in jobs
    ops = _load(ROOT / ".github" / "workflows" / "_ci-ops-sync.yml")["jobs"]
    assert "inputs.rollback_service == 'none'" in str(ops["cleanup-pipeline-logs"].get("if", ""))
    mirror = _load(ROOT / ".github" / "workflows" / "_ci-mirror-sync.yml")["jobs"]
    assert "inputs.rollback_service == 'none'" in str(mirror["public-mirror-sync"].get("if", ""))


def test_job_budget_covers_polling_and_release_verification() -> None:
    # বাংলা মন্তব্য: শুধু polling budget বাড়ালে লাভ নেই; parent job আগে বন্ধ হতে পারবে না।
    # বাংলা মন্তব্য: ১২ মিনিটে pre-deploy snapshot, provider retry, poll overrun, attestation, canary ও checkout/report ধরি।
    deploy_jobs = _load(DEPLOY)["jobs"]
    rollback_jobs = _load(ROLLBACK)["jobs"]
    verification_margin_seconds = 720
    for name, job in (("deploy-render-services", deploy_jobs["deploy-render-services"]), ("rollback", rollback_jobs["rollback"])):
        polling_seconds = sum(
            int(step["env"]["RENDER_WAIT_TIMEOUT_SECONDS"])
            for step in job["steps"]
            if "RENDER_WAIT_TIMEOUT_SECONDS" in (step.get("env") or {})
        )
        assert polling_seconds > 0, f"{name}: explicit deploy polling budget required"
        job_seconds = int(job["timeout-minutes"]) * 60
        required_seconds = polling_seconds + verification_margin_seconds
        assert job_seconds >= required_seconds, (
            f"{name}: job {job_seconds}s cannot cover polling {polling_seconds}s "
            f"plus release-verification margin {verification_margin_seconds}s"
        )


def test_rollback_warning_observer_is_readonly_and_cannot_gate_rollback() -> None:
    # বাংলা (#1493): rollback-এও reporting চলবে, কিন্তু production ক্ষমতা/গেট নেই।
    jobs = _load(PIPELINE)["jobs"]
    rollback_jobs = _load(ROLLBACK)["jobs"]
    reporter = jobs["warning-summary"]
    # বাংলা: WAITING-triage gating (non-Rank-1 PR-এ skip) সহ — তবু always() দিয়ে শুরু
    assert reporter["if"].startswith("always()") and reporter["continue-on-error"] is True
    assert reporter["permissions"] == {"actions": "read", "checks": "read", "contents": "read"}
    assert "environment" not in reporter
    assert reporter["steps"][-1]["run"] == "python3 scripts/ci/workflow_annotation_summary.py"
    assert "warning-summary" not in rollback_jobs["rollback"]["needs"]
    assert "warning-summary" not in rollback_jobs["rollback-resolve-targets"].get("needs", [])
