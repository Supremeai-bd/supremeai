"""Pin the approval split in `.github/workflows/unified-pipeline.yml`.

GitHub pauses every job that declares an `environment` carrying required
reviewers. The `production` environment **has** required reviewers, so each job
that declares `environment: production` costs a human click — per job, per run.
Ten jobs carried it, which turned every pull request into ten "Review
deployments" prompts. The jobs below never needed the environment; they used it
as secret scoping and paid a reviewer for it.

The rule these tests now enforce:

* **No PR-reachable job may declare an `environment`.** Anything that can fire on
  `pull_request` must be machine-decidable. This is the regression that made the
  gate unlivable, and it is silent — CI just sits in `waiting`.
* `production-approval` is used by **no** job (#1420). Owner approval is the PR
  "Approve" button by an org owner, verified by the trusted-base guard; the
  waiting PR sits outside the queue (`hold:owner-review`) so it never
  stalls the run or the queue.
* `production` may only be declared by main-only platform deploys that consume
  environment-scoped credentials — clicking approve once per deploy is a
  deliberate cost, clicking approve per PR is not.

Two failures stay silent until production:

1. **Deploys re-gated.** Putting `production-approval` on a deploy or merge job
   re-introduces a manual approval on every merge, so auto-deploy stalls and
   the queue backs up.
2. **Admin-critical merges ungated.** `merge-verified-pr` running on an
   `OWNER_REVIEW` decision would land a gate/secret/data/deploy change on a green
   CI signal alone; it may only follow `AUTO_MERGE` (the guard issues
   `AUTO_MERGE`/`owner_approved` only after a verified org-owner approval).

Upstream owns the exact environment names (`tests/test_tiny_brain_guard.py`
asserts the gate's name), so this suite asserts the *relationship* between them
rather than a hardcoded total.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

PIPELINE = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "unified-pipeline.yml"
DEPLOY = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "_cd-deploy.yml"
ROLLBACK = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "_cd-rollback.yml"
# Bangla (queue retired): the owner-review-hold gate job retired with the PR-queue lane.
APPROVAL_ENV = "production-approval"
SCOPING_ENV = "production"

# The complete set of jobs that may pause for a human, and why.
APPROVAL_ALLOWLIST = {
    "deploy-and-verify": SCOPING_ENV,        # vars.RENDER_*_SERVICE_ID, main-only
    "deploy-render-services": SCOPING_ENV,   # production RENDER_API_KEY_*, main-only
    "deploy-cloudflare": SCOPING_ENV,        # env-scoped Cloudflare credentials, main-only
    "deploy-vercel": SCOPING_ENV,            # env-scoped Vercel credentials, main-only
    # বাংলা: reusable `_cd-rollback.yml`-এর dispatch-only (main) job — PR-এ কখনো চলে না।
    "rollback": SCOPING_ENV,                  # production RENDER_API_KEY_*, dispatch-only
    "sync-ui-source": SCOPING_ENV,            # production Cloudflare/Pages credentials, main-only
    "blue-green-kv-switch": SCOPING_ENV,      # production CLOUDFLARE_API_TOKEN, main-only push
}

DEPLOY_JOBS = (
    "deploy-render-services",
    "deploy-cloudflare",
    "deploy-vercel",
    "deploy-and-verify",
)


@pytest.fixture(scope="module")
def jobs() -> dict:
    merged = dict(yaml.safe_load(PIPELINE.read_text(encoding="utf-8"))["jobs"])
    merged.update(yaml.safe_load(DEPLOY.read_text(encoding="utf-8"))["jobs"])
    merged.update(yaml.safe_load(ROLLBACK.read_text(encoding="utf-8"))["jobs"])
    return merged


@pytest.fixture(scope="module")
def pipeline_text() -> str:
    return PIPELINE.read_text(encoding="utf-8")


def test_pipeline_parses(jobs):
    # Bangla (queue retired): the PR-queue lane (gate/decision/merge jobs) is gone;
    # the unified pipeline is deploy+sync only, PR landing lives in ci-pr.yml.
    assert "cd-deploy" in jobs
    assert not ({"owner-review-hold", "ai-evaluate-and-approve", "merge-verified-pr"} & set(jobs))


def test_no_job_uses_the_approval_environment(jobs):
    gated = sorted(name for name, spec in jobs.items() if spec.get("environment") == APPROVAL_ENV)
    assert gated == [], (
        f"`{APPROVAL_ENV}` paused every protected run at 'Review deployments' and "
        "blocked the queue; owner approval is the PR Approve button now (#1420)"
    )


# Bangla (queue retired): merge-verified-pr retired - native auto-merge in ci-pr.yml
# only merges when required checks (incl. codeql) pass and reviews approve.


def test_only_allowlisted_jobs_may_pause_for_a_human(jobs):
    """Any new `environment:` is a new manual approval — it must be deliberate."""
    pausing = {name: spec.get("environment")
               for name, spec in jobs.items() if spec.get("environment")}
    assert pausing == APPROVAL_ALLOWLIST, (
        "`production` has required reviewers, so every job that declares an "
        "environment stops the run until a human approves it. Add a job here "
        "only if it genuinely needs an environment-scoped credential (and never "
        "if it can fire on pull_request). See the ENVIRONMENT RULE comment in "
        "unified-pipeline.yml."
    )


def test_scoping_environment_stays_on_the_main_only_deploy_path(jobs):
    """The regression: a PR check that waits for a human is not a check.

    `production` is used as credential scoping, not as a review gate. Because it
    also carries required reviewers, any job using it that can fire on a pull
    request turns that PR into a "Review deployments" prompt. There is no
    exception any more: owner approval is a PR review, not an environment.
    """
    offenders = []
    for name, spec in jobs.items():
        if spec.get("environment") != SCOPING_ENV:
            continue
        condition = str(spec.get("if") or "")
        # A job is PR-reachable unless it is pinned to pushes on main.
        if "refs/heads/main" not in condition:
            offenders.append(name)
    assert not offenders, (
        f"{offenders} declare `environment: {SCOPING_ENV}` but are not pinned to "
        "main; GitHub will hold every pull request they touch at "
        "'Review deployments'. Drop the environment (it only scoped secrets) or "
        "pin the job to main."
    )


@pytest.mark.parametrize("name", DEPLOY_JOBS)
def test_deploy_and_merge_jobs_are_not_human_gated(jobs, name):
    assert jobs[name].get("environment") != APPROVAL_ENV


# Bangla (queue retired): the gate job retired with the PR-queue lane.


# Bangla (queue retired): the hold job retired; no unified job merges PRs at all.


def test_environment_rule_is_documented_in_the_workflow(pipeline_text):
    """The rule must be readable where the mistake gets made."""
    assert "ENVIRONMENT RULE" in pipeline_text
    assert "REQUIRED REVIEWERS" in pipeline_text


# Bangla (queue retired): the AI landing decision retired with the PR-queue lane;
# the advisory AI review lives in ci-pr.yml-adjacent tooling (owner decision 2026-12-10).


# Bangla (queue retired): the AI advisor wiring retired with the PR-queue lane;
# ai_pr_evaluator.py remains a downgrade-only library (see its own unit tests).
