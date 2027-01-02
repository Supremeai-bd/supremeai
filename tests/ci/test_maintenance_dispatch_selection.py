"""বাংলা মন্তব্য: #1496 — job expressions-এর offline dispatch truth-table; live dispatch নয়।"""

import ast
import json
import re
from pathlib import Path

import pytest
from nightly_ops_support import nightly_workflow, nightly_text  # noqa: E402 — split nightly workflow loader

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = nightly_workflow()
JOBS = WORKFLOW["jobs"]
INPUTS = WORKFLOW.get("on", WORKFLOW.get(True))["workflow_dispatch"]["inputs"]
RESOLVE = "resolve-execution-tier"
MUTATING = {"script-index-auto-regen", "pr-queue-rank-sync", "apply-agent-rule-proposals", "failure-register"}
DISABLED = {"dast", "e2e-customer", "load-locust", "db-pool-health"}
LEGACY = {
    "run_garak_redteam": "garak-redteam",
    "run_daily_health_report": "daily-10am-bdt-health-report",
    "run_ai_safety": "ai-safety", "run_passk": "mission-passk",
    "run_live_smoke": "live-smoke", "run_db_retention": "db-retention",
    "run_stale_mutex": "stale-mutex", "run_platform_sweep": "platform-sweep",
    "run_platform_deep_audit": "platform-deep-audit",
    "run_docs_garbage_sweep": "docs-garbage-sweep", "run_rate_limit_trend": "rate-limit-trend",
    "run_branch_retention": "branch-retention", "run_constitution": "constitution",
    "run_self_audit": "self-audit", "run_silent_error": "silent-error",
    "run_workflow_runs_retention": "workflow-runs-retention", "run_chaos_suite": "chaos-suite",
    "run_browser_e2e": "browser-e2e", "run_db_pool_health": "db-schema-contract",
    "run_opportunistic_audit": "evaluate-opportunistic-audit", "run_test_local_runner": "test-local-runner",
}
# বাংলা (2026-12-20 sync): housekeeping/db-backup যেকোনো schedule-এ চলে (any-cron
# শর্ত), আর codeql-weekly/osv-full শুধু weekly cron ('0 21 * * 6')-এ — তাই চারটিই
# workflow-এ আছে কিন্তু পুরনো সেট-তালিকায় ছিল না (dispatch truth-table stale ছিল)।
SCHEDULED_JOBS = set("""ai-safety mission-passk platform-sweep vault-synth-check platform-deep-audit
 graph-health-sweep rate-limit-trend docs-garbage-sweep stale-mutex live-smoke daily-key-health-sweep
 db-retention chaos-suite browser-e2e db-schema-contract branch-retention guard-roster silent-error
 constitution self-audit workflow-runs-retention watchdog failure-register
 secret-hygiene-guards daily-10am-bdt-health-report redis-quota-monitor garak-redteam tracker-freshness
 run-guards-registry-check rate-limit-inventory memory-backend-census apply-agent-rule-proposals
 pr-queue-rank-sync script-index-auto-regen free-tier-watch full-suite-ratchet
 docs-auto-regen env-example-auto-sync zero-cost-capacity-probe ecosystem-scout
 automation-watchdog golden-eval-harness golden-eval-gate cache-pressure-cleanup
 housekeeping db-backup codeql-weekly osv-full
 db-restore-verify""".split())
# বাংলা (2026-12-29 sync): db-restore-verify-ও housekeeping/db-backup-র মতো any-cron
# শর্ত (schedule-এ সব রাতেই চলে, needs: db-backup) — পুরনো সেট-তালিকায় ছিল না।
WEEKLY_ONLY = {
    "deep-audit-local", "deep-audit", "platform-deep-audit", "graph-health-sweep",
    "docs-garbage-sweep", "chaos-suite", "browser-e2e", "silent-error",
    "constitution", "self-audit", "automation-watchdog", "ecosystem-scout", "garak-redteam",
    "codeql-weekly", "osv-full",
    # বাংলা (2026-12-27 sync): workflow-এ এরা weekly cron ('0 21 * * 6')-only —
    # daily truth-table থেকে বাদ; weekly-তে চলে। golden-eval জুটি arm-driven
    # (harness = `golden-eval` arm, gate = harness-success নির্ভর) — dispatch টেস্টে আলাদা।
    "docs-auto-regen", "env-example-auto-sync", "full-suite-ratchet",
    "script-index-auto-regen", "golden-eval-harness", "golden-eval-gate",
}
# বাংলা (#3314 sync): kaggle-learning এখন `vars.KAGGLE_ENABLED == 'true'`-গেটেড —
# বর্তমান রিপো-অবস্থায় unset (Kaggle scope যাচাই-পূর্ব বন্ধ; Colab T4 active)।
# তাই দুই truth-table থেকেই বাদ; নিচে ডেডিকেটেড var-gate টেস্ট পিন করে।
VAR_GATED = {"kaggle-learning"}
# The workflow dispatch evaluator models only the two supported schedule payloads.
DAILY_SCHEDULE = "0 21 * * 0-5"
WEEKLY_SCHEDULE = "0 21 * * 6"
# বাংলা: Sunday-only arms must not silently become part of the daily bundle.
# arm → (মূল জব, নির্ভরশীল gate জব): gate জব নিজে arm নয়, শুধু মূল জব সফল হলে চলে।
# বাংলা (2026-12-29 sync): db-backup arm দিলে db-restore-verify-ও চলে — ওর
# condition-ই `contains(arms, ',db-backup,')` গ্রহণ করে (needs: db-backup)।
ARM_DEPENDENTS = {
    "golden-eval": {"golden-eval-harness", "golden-eval-gate"},
    "db-backup": {"db-backup", "db-restore-verify"},
}

def _iso_values(**overrides):
    # বাংলা (#3192/#3198 sync): workflow-এর boolean toggle-এর default এখন true
    # (#3198) — arm-isolation মাপার সময় সেগুলো সব বন্ধ করে শুধু arm-এর প্রভাব দেখা হয়।
    vals = {k: False for k, spec in INPUTS.items() if isinstance(spec, dict) and spec.get("type") == "boolean"}
    vals["run_all"] = False
    vals.update(overrides)
    return vals


def enabled(job, *, event="workflow_dispatch", arms="", online=True, main=True, values=None, schedule=DAILY_SCHEDULE, repo_vars=None):
    # বাংলা: শুধু এই expression grammar ব্যাখ্যা করি; eval/shell/network চালাই না।
    condition = JOBS[job].get("if", True)
    if isinstance(condition, bool):
        return condition
    settings = {key: spec.get("default", "") for key, spec in INPUTS.items()}
    settings.update(values or {})
    settings["arms"] = arms
    replacements = {
        "github.event_name": event, "github.event.schedule": schedule,
        "github.ref": "refs/heads/main" if main else "refs/heads/rehearsal",
        "needs.resolve-execution-tier.outputs.is_local_online": "true" if online else "false",
        "needs.evaluate-opportunistic-audit.outputs.should_run": "false",
    }
    # বাংলা: `${{ … }}` মোড়ক, `!cancelled()` আর `needs.<job>.result` — dependent gate job
    # (যেমন golden-eval-gate) সরাসরি arm নয়, তার needs-জব চললে তবেই চলে; তাই result
    # পুনরাবৃত্তভাবে সেই জবের enabled() থেকে নির্ধারিত (চললে 'success', না চললে 'skipped')।
    condition = condition.strip()
    if condition.startswith("${{") and condition.endswith("}}"):
        condition = condition[3:-2].strip()
    condition = condition.replace("!cancelled()", "true")
    condition = re.sub(
        r"needs\.([\w-]+)\.result",
        lambda m: repr(
            "success"
            if enabled(m[1], event=event, arms=arms, online=online, main=main, values=values, schedule=schedule)
            else "skipped"
        ),
        condition,
    )
    for key in sorted(replacements, key=len, reverse=True):
        condition = condition.replace(key, repr(replacements[key]))
    condition = re.sub(r"inputs\.(\w+)", lambda m: repr(settings.get(m[1], "")), condition)
    # বাংলা (#3217): `vars.<NAME>` — repo-variable context (CORE_NIGHTLY_OFFLOAD_MODE)।
    # মডেল: unset → খালি স্ট্রিং (shadow-mode default, বিদ্যমান টেস্ট-অর্থ অপরিবর্তিত)।
    _vars = dict(repo_vars or {})
    condition = re.sub(r"vars\.(\w+)", lambda m: repr(_vars.get(m[1], "")), condition)
    condition = condition.replace("&&", " and ").replace("||", " or ")

    def visit(node):
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name) and node.id in {"true", "false"}:
            return node.id == "true"
        if isinstance(node, ast.BoolOp):
            values = [bool(visit(v)) for v in node.values]
            return all(values) if isinstance(node.op, ast.And) else any(values)
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            left, right = visit(node.left), visit(node.comparators[0])
            if isinstance(node.ops[0], ast.Eq):
                return left == right
            if isinstance(node.ops[0], ast.NotEq):
                return left != right
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            args = [visit(a) for a in node.args]
            if node.func.id == "contains":
                return str(args[1]).lower() in str(args[0]).lower()
            if node.func.id == "format":
                return args[0].format(*args[1:])
            # বাংলা: status-check functions — dispatch শুরু হলে কোনো আগের job fail হয়নি,
            # তাই `always()`/`success()` সত্য, `failure()`/`cancelled()` মিথ্যা (offline model)।
            if node.func.id == "always":
                return True
            if node.func.id == "success":
                return True
            if node.func.id in {"failure", "cancelled"}:
                return False
        raise AssertionError(f"বাংলা: unsupported test expression: {ast.dump(node)}")

    return bool(visit(ast.parse(condition, mode="eval").body))


def selected(**kwargs):
    # বাংলা (#1493): dispatch arms-এর বাইরে একমাত্র read-only observer আলাদাভাবে যাচাই।
    # 2026-12-16 fix: the observer lives in unified-pipeline.yml (born-broken pointer to
    # the nightly loader kept this suite red since #2333).
    from workflow_split_support import unified_jobs
    observer = unified_jobs()["warning-summary"]
    assert str(observer["if"]).startswith("always()") and observer["continue-on-error"] is True
    assert observer["permissions"] == {"actions": "read", "checks": "read", "contents": "read"}
    assert observer["steps"][-1]["run"] == "python3 ops/ci/workflow_annotation_summary.py"  # #2578: scripts/ → ops/
    # বাংলা: নাইটলি umbrella-র `warning-summary` (`if: always()`) কোনো dispatch arm নয় —
    # সে প্রতিবার (needs fail হলেও) চলে; তাই selected() থেকে বাদ, নইলে প্রতিটি dispatch-এ ঢুকে যায়।
    # বাংলা (#3192 sync): `dispatch-nightly-to-public` (if: নেই — প্রতিটি dispatch/schedule-এ
    # honest-skip সহ চলে) warning-summary-এর মতোই bridge infrastructure, কোনো arm নয়।
    return {job for job in JOBS if job not in {"warning-summary", "dispatch-nightly-to-public"} and enabled(job, **kwargs)}


def test_default_dispatch_runs_the_full_maintenance_sweep():
    # বাংলা (fix(ci) #3165, 2026-12-31): manual dispatch = অপারেটরের ঘোষণা —
    # ডিফল্টই full sweep; Tier-1-only এখন স্পষ্ট opt-out (`-f run_all=false`)।
    jobs = selected()
    assert MUTATING <= jobs
    assert not (jobs & DISABLED)
    assert "production-passive-baseline" not in jobs


# বাংলা (#3198 sync): toggle default true হওয়ায় Tier-1-only opt-out এখন
# run_all=false + সব toggle বন্ধের সমন্বয় (_iso_values)।
def test_explicit_run_all_false_opt_out_keeps_tier1_only():
    assert selected(values=_iso_values()) == {RESOLVE}


def test_schema_audit_alone_cannot_trigger_mutating_arms():
    assert selected(arms="db-schema-contract", values=_iso_values()) == {RESOLVE, "db-schema-contract"}


@pytest.mark.parametrize("arm", sorted(MUTATING))
def test_mutating_arm_requires_exact_explicit_selection(arm):
    assert selected(arms=arm, values=_iso_values()) == {RESOLVE, arm}
    for other in ("", "db-schema-contract", "x-" + arm, arm + "-extra", "db-schema-contract, " + arm):
        assert not enabled(arm, arms=other, values=_iso_values())


def test_multiple_explicit_arms_without_substring_aliasing():
    assert selected(arms="db-schema-contract,rate-limit-inventory", values=_iso_values()) == {
        RESOLVE, "db-schema-contract", "rate-limit-inventory",
    }


@pytest.mark.parametrize("legacy,job", LEGACY.items())
def test_existing_live_boolean_inputs_stay_compatible_without_blast_radius(legacy, job):
    assert legacy in INPUTS
    assert selected(values=_iso_values(**{legacy: True})) == {RESOLVE, job}


@pytest.mark.parametrize("online", [True, False])
def test_deep_audit_uses_only_the_correct_runner_tier(online):
    chosen = "deep-audit-local" if online else "deep-audit"
    assert selected(arms="deep-audit", online=online, values=_iso_values()) == {RESOLVE, chosen}
    assert selected(values=_iso_values(run_deep_audit=True), online=online) == {RESOLVE, chosen}


@pytest.mark.parametrize("online", [True, False])
def test_daily_schedule_runs_daily_tier_without_weekly_only_arms(online):
    chosen = "deep-audit-local" if online else "deep-audit"
    jobs = selected(event="schedule", online=online, schedule=DAILY_SCHEDULE)
    assert jobs == (SCHEDULED_JOBS - WEEKLY_ONLY) | {RESOLVE}
    assert chosen not in jobs
    assert not (jobs & WEEKLY_ONLY)


@pytest.mark.parametrize("online", [True, False])
def test_sunday_schedule_runs_daily_and_weekly_tiers(online):
    chosen = "deep-audit-local" if online else "deep-audit"
    jobs = selected(event="schedule", online=online, schedule=WEEKLY_SCHEDULE)
    expected = (SCHEDULED_JOBS | WEEKLY_ONLY) - {"deep-audit-local", "deep-audit"}
    expected |= {RESOLVE, chosen}
    assert jobs == expected


@pytest.mark.parametrize("job", sorted(WEEKLY_ONLY - {"deep-audit-local", "deep-audit", "golden-eval-harness", "golden-eval-gate"}))
def test_weekly_jobs_remain_available_by_explicit_dispatch(job):
    assert enabled(job, arms=job)


def test_golden_eval_arm_still_dispatches_harness_and_gate():
    # বাংলা: harness নিজে arm নয় — `golden-eval` arm চালায়; gate harness সফল হলেই।
    assert enabled("golden-eval-harness", arms="golden-eval")
    assert enabled("golden-eval-gate", arms="golden-eval")


@pytest.mark.parametrize("online", [True, False])
def test_deep_audit_weekly_jobs_remain_available_by_explicit_dispatch(online):
    chosen = "deep-audit-local" if online else "deep-audit"
    assert selected(arms="deep-audit", online=online, values=_iso_values()) == {RESOLVE, chosen}


def test_daily_and_sunday_crons_are_disjoint_at_shared_local_time():
    from pathlib import Path
    import re

    workflow = (ROOT / ".github/workflows/ops-maintenance.yml").read_text()
    crons = re.findall(r'^    - cron: "([^"]+)"', workflow, flags=re.MULTILINE)
    assert crons == [DAILY_SCHEDULE, WEEKLY_SCHEDULE]
    assert DAILY_SCHEDULE.endswith("0-5") and WEEKLY_SCHEDULE.endswith("6")


def test_run_all_remains_explicit_full_sweep_not_passive_rehearsal():
    jobs = selected(values={"run_all": True})
    assert MUTATING <= jobs
    assert not (jobs & DISABLED)
    assert "production-passive-baseline" not in jobs


@pytest.mark.parametrize("legacy", [False, True])
def test_passive_rehearsal_branch_and_run_all_constraints_are_preserved(legacy):
    # বাংলা (#3165): ডিফল্ট run_all=true যুগে নিম্ন চেকগুলো opt-out (run_all=false) রেজিমে যাচাই।
    kwargs = ({"values": {"run_dast": True, "run_all": False}} if legacy
              else {"arms": "production-passive-baseline", "values": {"run_all": False}})
    assert not enabled("production-passive-baseline", **kwargs)
    assert enabled("production-passive-baseline", main=False, **kwargs)
    kwargs["values"] = {**kwargs.get("values", {}), "run_all": True}
    assert not enabled("production-passive-baseline", main=False, **kwargs)


@pytest.mark.parametrize("legacy", [False, True])
def test_passive_rehearsal_never_joins_the_default_full_sweep(legacy):
    # বাংলা (#3165): run_all ডিফল্ট true হওয়ার পরেও rehearsal-only arm ডিফল্ট sweep-এ নয়।
    kwargs = {"values": {"run_dast": True}} if legacy else {"arms": "production-passive-baseline"}
    assert "production-passive-baseline" not in selected(**kwargs)


def test_kaggle_learning_is_var_gated():
    """বাংলা (#3314 sync): kaggle-learning এখন vars.KAGGLE_ENABLED-gate — unset রিপো-অবস্থায়
    দৈনিক/সাপ্তাহিক কোনো truth-table-এই নেই; var সেট হলে schedule-এ চলে।"""
    assert enabled("kaggle-learning", event="schedule", repo_vars={"KAGGLE_ENABLED": "true"})
    assert not enabled("kaggle-learning", event="schedule")
    assert enabled("kaggle-learning", arms="kaggle-learning", repo_vars={"KAGGLE_ENABLED": "true"})


@pytest.mark.parametrize("job", sorted(DISABLED))
def test_disabled_arms_cannot_be_resurrected(job):
    # বাংলা (#3314 sync): offload-guard (CORE_NIGHTLY_OFFLOAD_MODE) দিয়ে মোড়ানো হলেও
    # ভেতরে literal False থাকতেই হবে — আর কোনো dispatch-আকৃতিতে জাগবে না।
    condition = str(JOBS[job]["if"])
    # বাংলা: bare `if: false` হলে "False"; offload-guard মোড়ানো হলে "... (False)"।
    assert condition == "False" or "(False)" in condition, condition
    assert not enabled(job, arms=job, values={"run_all": True})


def test_input_cap_reclaimed_from_noop_and_no_undeclared_input_references():
    # বাংলা: cap = dispatch-form সীমা। ২৬ = ২৫ noop-less arm/legacy input + ১টি
    # কার্যকর rollback_service pass-through (housekeeping → _ci-ops-sync gate)।
    assert len(INPUTS) <= 26
    assert INPUTS["arms"]["type"] == "string"
    assert INPUTS["arms"]["default"] == ""
    assert "run_load_locust" not in INPUTS
    # বাংলা: কার্যকর (flattened) nightly রান — `_nightly-*.yml`-এর tier input caller-এর needs output-এ ফেরে।
    refs = set(re.findall(r"inputs\.(\w+)", json.dumps(WORKFLOW["jobs"], ensure_ascii=False)))
    assert refs <= INPUTS.keys()


ARMS = sorted(set(re.findall(r"contains\(format\(',\{0\},', inputs.arms\), ',([^,]+),'\)",
                            nightly_text())))


@pytest.mark.parametrize("arm", ARMS)
def test_every_dispatch_selector_is_isolated(arm):
    if arm == "production-passive-baseline":
        assert selected(arms=arm, main=False, values=_iso_values()) == {arm}
    elif arm == "kaggle-learning":
        # বাংলা (#3314 sync): var-gated — var সেট করলেই arm এককভাবে চলে (isolation প্রমাণ)।
        assert selected(arms=arm, values=_iso_values(), repo_vars={"KAGGLE_ENABLED": "true"}) == {RESOLVE, arm}
        assert selected(arms=arm, values=_iso_values()) == {RESOLVE}  # unset = বন্ধ
    else:
        job = "deep-audit-local" if arm == "deep-audit" else arm
        assert selected(arms=arm, values=_iso_values()) == {RESOLVE, *ARM_DEPENDENTS.get(arm, {job})}


@pytest.mark.parametrize("arms", ["all", "run_all", "*", "unknown-arm", "db-schema-contract-extra"])
def test_unknown_or_wildcard_arms_do_not_broaden_dispatch(arms):
    # বাংলা (#3165): broadening না-হওয়ার বৈচিত্র্য এখন run_all=false opt-out-এর নিচে।
    assert selected(arms=arms, values=_iso_values()) == {RESOLVE}


def test_access_control_probes_are_explicit_staging_only():
    # বাংলা: লাইভ HTTP probe — schedule/run_all কখনো চালাবে না; শুধু exact arm।
    job = "access-control-probes"
    assert selected(arms=job, values=_iso_values()) == {RESOLVE, job}
    assert job not in selected(event="schedule")
    assert job not in selected(values={"run_all": True})
    assert not enabled(job, arms=job, values={"run_all": True})
    env = JOBS[job]["env"]
    assert env["STAGING_BASE_URL"] == "${{ vars.STAGING_BASE_URL }}"
    steps = "\n".join(str(step.get("run", "")) for step in JOBS[job]["steps"])
    assert "ops/ci/tenant_negative_battery.py" in steps  # #2578: scripts/ → ops/
    assert "ops/security/idor_runtime_matrix.py" in steps
    assert "production host" in steps


# বাংলা (#3217): CORE_NIGHTLY_OFFLOAD_MODE — nightly heavy-arm double-execution
# বন্ধের চুক্তি। offload=on হলে ডুপ্লিকেটেড ভারী arm লোকালে স্কিপ (public runner একবার চালায়);
# unset (shadow default) হলে আগের মতোই লোকালে চলে।
OFFLOAD_HEAVY_ARMS = {"chaos-suite", "browser-e2e", "full-suite-ratchet", "codeql-weekly", "osv-full"}


def test_offload_mode_skips_duplicated_heavy_arms_locally():
    offload = {"CORE_NIGHTLY_OFFLOAD_MODE": "offload"}
    jobs = selected(schedule=WEEKLY_SCHEDULE, repo_vars=offload)
    for arm in OFFLOAD_HEAVY_ARMS:
        assert arm not in jobs, f"offload-মোডে {arm} লোকালে চলা নিষিদ্ধ — public runner-ই চালায়"
    assert "dispatch-nightly-to-public" not in jobs  # bridge infrastructure, selected() থেকে বাদই


def test_shadow_mode_default_keeps_heavy_arms_local():
    # বাংলা: repo variable unset → আগের আচরণ অক্ষত (shadow double-run)।
    jobs = selected(schedule=WEEKLY_SCHEDULE)
    assert OFFLOAD_HEAVY_ARMS <= jobs, "shadow-ডিফল্টে ভারী weekly arm-গুলো লোকালে চলবেই"


def test_offload_mode_daily_arms_unaffected():
    # বাংলা: offload কেবল public-runner-এ ডুপ্লিকেটেড ভারী arm স্কিপ করে — daily
    # ops arm (housekeeping/db-backup/ratchet-বাইরের জব) স্বাভাবিক থাকবে।
    offload = {"CORE_NIGHTLY_OFFLOAD_MODE": "offload"}
    assert "housekeeping" in selected(event="schedule", schedule=DAILY_SCHEDULE, repo_vars=offload)
    assert "db-backup" in selected(event="schedule", schedule=DAILY_SCHEDULE, repo_vars=offload)
    assert "live-smoke" in selected(event="schedule", schedule=DAILY_SCHEDULE, repo_vars=offload)
