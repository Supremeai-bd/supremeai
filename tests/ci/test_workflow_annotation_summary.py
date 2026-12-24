import json
from pathlib import Path

import pytest
import yaml

from ops.ci import workflow_annotation_summary as summary

SHA = "a" * 40


def test_report_counts_all_pages_and_excludes_untrusted_messages():
    def fetch(path, _token):
        if "/attempts/" in path:
            yield {"jobs": [{"id": 10, "check_run_url": "https://api.github.com/repos/org/repo/check-runs/10"}, {"id": 11, "check_run_url": "https://api.github.com/repos/org/repo/check-runs/11"}]}
        elif "/commits/" in path:
            yield {"check_runs": [{"id": 12, "name": "CodeQL", "app": {"slug": "github-advanced-security"}}]}
        elif "/10/" in path:
            yield [{"annotation_level": "warning", "message": "PRIVATE_FIXTURE"}]
            yield [{"annotation_level": "failure", "message": "PRIVATE_FIXTURE"}]
        elif "/11/" in path:
            yield []
        else:
            yield [{"annotation_level": "failure", "message": "PRIVATE_FIXTURE"}]
    result = summary.report("org/repo", "5", "2", SHA, "token", fetch)
    assert "**Total:** 2 error, 1 warning, 0 hint" in result
    assert "Same-SHA CodeQL `12`" in result
    assert "PRIVATE_FIXTURE" not in result and "token" not in result
    assert "attempts/2" in result


def test_failure_does_not_report_clean_or_leak_exception(tmp_path, monkeypatch):
    out = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(out))
    monkeypatch.setattr(summary, "report", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("PRIVATE_FIXTURE")))
    assert summary.main() == 1
    text = out.read_text()
    assert "INCOMPLETE" in text and "PRIVATE_FIXTURE" not in text
    assert "0 warning" not in text


def test_empty_or_invalid_source_cannot_be_reported_as_success():
    with pytest.raises(ValueError):
        summary.report("org/repo", "1", "1", SHA, "token", lambda *_: iter([{"jobs": []}]))
    with pytest.raises(ValueError):
        summary.report("org/repo/unsafe", "1", "1", SHA, "token", lambda *_: iter([]))




def test_unfinished_jobs_mark_snapshot_incomplete():
    def fetch(path, _token):
        if "/attempts/" in path:
            yield {"jobs": [{"id": 10, "status": "in_progress"}, {"id": 11, "status": "completed", "conclusion": "skipped"}]}
        elif "/commits/" in path:
            yield {"check_runs": []}
        else:
            yield []
    result = summary.report("org/repo", "5", "2", SHA, "token", fetch)
    assert "INCOMPLETE SNAPSHOT" in result and "1 job(s)" in result
    assert "skipped: 1" in result


def test_reporter_uses_trusted_default_branch_for_fork_prs():
    path = Path(__file__).resolve().parents[2] / ".github/workflows/unified-pipeline.yml"
    jobs = yaml.safe_load(path.read_text())["jobs"]
    reporter = jobs["warning-summary"]
    checkout = next(step for step in reporter["steps"] if step.get("name") == "Checkout trusted default branch")
    assert checkout["with"]["ref"] == "${{ github.event.repository.default_branch }}"
    assert checkout["with"]["persist-credentials"] is False
    assert all(value == "read" for value in reporter["permissions"].values())


def source_fetch(path, _token):
    if "/attempts/" in path:
        yield {"jobs": [{"id": 10, "status": "completed", "conclusion": "success",
                         "check_run_url": "https://api.github.com/repos/org/repo/check-runs/99"}]}
    elif "/commits/" in path:
        yield {"check_runs": []}
    elif "/check-runs/99/annotations" in path:
        yield [{"annotation_level": "warning"}]
    else:
        raise AssertionError("Job ID must not be used as a check-run ID")


def test_log_warnings_reuse_report_without_copying_sensitive_text():
    def logs(repo, job, token):
        assert (repo, job, token) == ("org/repo", 10, "token")
        return ("ERROR: SECRET_FIXTURE\nWARNING: SECRET_FIXTURE\nINFO: SECRET_FIXTURE\n"
                "DeprecationWarning: SECRET_FIXTURE\n"
                "Falling back to SECRET_FIXTURE\nskipping optional SECRET_FIXTURE\nnormal output\n")
    result = summary.report("org/repo", "5", "2", SHA, "token", source_fetch, log_fetch=logs)
    assert "**Total:** 0 error, 1 warning, 0 hint" in result
    assert "| Actions job `10` | 1 | 1 | 1 | 1 | 1 | 1 |" in result
    assert "**Log totals:** 1 error, 1 warning, 1 info, 1 deprecation, 1 fallback, 1 skip." in result
    assert "SECRET_FIXTURE" not in result and "token" not in result
    assert "job/10" in result
    assert "No plain-log scan" not in result


def test_unavailable_logs_cannot_look_clean_or_leak_exception():
    def logs(*args):
        raise RuntimeError("SECRET_FIXTURE")
    result = summary.report("org/repo", "5", "2", SHA, "token", source_fetch, log_fetch=logs)
    assert "INCOMPLETE LOG SCAN" in result and "1 unavailable" in result
    assert "SECRET_FIXTURE" not in result and "0 warning-like" not in result
    assert "**Total:** 0 error, 1 warning, 0 hint" in result  # annotation evidence remains usable


def test_skipped_and_running_jobs_are_not_fetched_as_completed_logs():
    def fetch(path, _token):
        if "/attempts/" in path:
            yield {"jobs": [{"id": 10, "status": "completed", "conclusion": "skipped"},
                             {"id": 11, "status": "in_progress"}]}
        elif "/commits/" in path:
            yield {"check_runs": []}
        else:
            raise AssertionError("Missing check links cannot be guessed from job IDs")
    def logs(*args):
        raise AssertionError("No completed executed jobs")
    result = summary.report("org/repo", "5", "2", SHA, "token", fetch, log_fetch=logs)
    assert "INCOMPLETE SNAPSHOT" in result and "1 pending" in result
    assert "1 skipped" in result and "0 scanned" in result


def test_missing_check_url_marks_annotation_snapshot_incomplete():
    def fetch(path, _token):
        if "/attempts/" in path:
            yield {"jobs": [{"id": 10, "status": "completed"}]}
        elif "/commits/" in path:
            yield {"check_runs": []}
        else:
            raise AssertionError("Cannot substitute job id for missing check id")
    result = summary.report("org/repo", "5", "2", SHA, "token", fetch)
    assert "INCOMPLETE ANNOTATIONS" in result
    assert "No plain-log scan" in result


def test_redirect_drops_auth_and_rejects_plain_http():
    import urllib.request
    req = urllib.request.Request("https://api.github.com/repos/org/repo/actions/jobs/10/logs",
                                 headers={"Authorization": "Bearer SECRET_FIXTURE"})
    handler = summary.LogRedirectHandler()
    redirected = handler.redirect_request(req, None, 302, "Found", {},
                                          "https://logs.blob.core.windows.net/signed")
    assert not any(key.lower() == "authorization" for key in redirected.headers)
    with pytest.raises(ValueError):
        handler.redirect_request(req, None, 302, "Found", {}, "http://example.com/logs")


def test_log_download_is_bounded_and_timeout_is_set(monkeypatch):
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self, size):
            assert size == summary.MAX_LOG_BYTES + 1
            return b"x" * size
    class Opener:
        def open(self, req, timeout):
            assert timeout > 0
            assert req.full_url.endswith("/actions/jobs/10/logs")
            return Response()
    monkeypatch.setattr(summary.urllib.request, "build_opener", lambda *_: Opener())
    with pytest.raises(ValueError, match="limit"):
        summary.job_log("org/repo", 10, "token")


def test_log_scan_deadline_marks_remaining_jobs_incomplete(monkeypatch):
    times = iter([0, 100])
    monkeypatch.setattr(summary.time, "monotonic", lambda: next(times))
    def logs(*args):
        raise AssertionError("Deadline has elapsed")
    result = summary.report("org/repo", "5", "2", SHA, "token", source_fetch, log_fetch=logs)
    assert "INCOMPLETE LOG SCAN" in result and "1 unavailable" in result


def test_check_id_is_not_used_as_actions_job_link():
    result = summary.report("org/repo", "5", "2", SHA, "token", source_fetch)
    assert "Actions job `99`" in result
    assert "job/10" in result and "job/99" not in result


def test_main_requests_plain_log_scan(tmp_path, monkeypatch):
    output = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(output))
    def report(*args, **kwargs):
        assert kwargs["log_fetch"] is summary.job_log
        return "fixture summary\n"
    monkeypatch.setattr(summary, "report", report)
    assert summary.main() == 0
    assert output.read_text() == "fixture summary\n"


@pytest.mark.parametrize("url", [
    "https://api.github.com/repos/other/repo/check-runs/99",
    "https://evil.example/repos/org/repo/check-runs/99",
    "https://api.github.com/repos/org/repo/check-runs/99?secret=fixture",
])
def test_foreign_or_malformed_check_urls_are_not_followed(url):
    def fetch(path, _token):
        if "/attempts/" in path:
            yield {"jobs": [{"id": 10, "status": "completed", "check_run_url": url}]}
        elif "/commits/" in path:
            yield {"check_runs": []}
        else:
            raise AssertionError("No guessed or foreign annotation request")
    result = summary.report("org/repo", "5", "2", SHA, "token", fetch)
    assert "INCOMPLETE ANNOTATIONS" in result
    assert url not in result


def test_log_categories_do_not_expose_workflow_commands_or_html():
    payload = "::warning::SECRET_FIXTURE <script>alert(1)</script>\nWARNING deprecation fallback skipped"
    result = summary.report("org/repo", "5", "2", SHA, "token", source_fetch, log_fetch=lambda *_: payload)
    assert "| Actions job `10` | 0 | 2 | 0 | 1 | 1 | 1 |" in result
    assert "SECRET_FIXTURE" not in result and "<script>" not in result and "::warning::" not in result


def test_report_counts_notice_annotations_as_hints():
    def fetch(path, _token):
        if "/attempts/" in path:
            yield {"jobs": [{"id": 10, "status": "completed", "conclusion": "success",
                             "check_run_url": "https://api.github.com/repos/org/repo/check-runs/10"}]}
        elif "/commits/" in path:
            yield {"check_runs": []}
        elif "/check-runs/10/annotations" in path:
            # failure + warning + notice, mirroring a real advisory-laden job
            yield [{"annotation_level": "failure"}, {"annotation_level": "warning"},
                   {"annotation_level": "notice"}, {"annotation_level": "notice"}]
        else:
            raise AssertionError("unexpected path")
    result = summary.report("org/repo", "5", "2", SHA, "token", fetch)
    assert "**Total:** 1 error, 1 warning, 2 hint" in result
    assert "| Actions job `10` | 1 | 1 | 2 |" in result
    assert "Hint (notice) annotations" in result


# বাংলা: cross-repo-issue-sync প্রতিটি issue/comment event-এ চলে (দিনে ৫০+ run) — সেখানে
# always-on reporter মানে job দ্বিগুণ; relay noise কমানোর মালিক-নির্দেশের সাথে সাংঘর্ষিক। বাদ।
def _is_reusable_only(path: Path) -> bool:
    triggers = yaml.safe_load(path.read_text(encoding="utf-8")).get(True) or {}
    return isinstance(triggers, dict) and set(triggers.keys()) == {"workflow_call"}


# বাংলা (governance fix B): pr-queue-events প্রতিটি queue:rank-N label বদলে চলে — reporter মানে PR-এ বাড়তি check।
# বাংলা (Step 2/L1 consolidation): standalone warning-summary observer সরানো — high-frequency controller + low-frequency scheduled workflows।
# বাংলা (simplification ২০২৬-১৬-১২): pr-queue-events/controller মুছে গেছে; ci-pr.yml প্রতি PR-push-এ
# চলে — high-frequency relay, তাই reporter (বাড়তি check) নয়।
HIGH_FREQUENCY_RELAYS = {
    "cross-repo-issue-sync.yml",
}
ALL_WORKFLOWS = sorted((Path(__file__).resolve().parents[2] / ".github/workflows").glob("*.yml"))
WORKFLOWS = [
    p for p in ALL_WORKFLOWS if p.name not in HIGH_FREQUENCY_RELAYS and not _is_reusable_only(p)
]


@pytest.mark.parametrize("name", sorted(HIGH_FREQUENCY_RELAYS))
def test_high_frequency_relays_carry_no_reporter(name):
    path = Path(__file__).resolve().parents[2] / ".github/workflows" / name
    assert "warning-summary" not in yaml.safe_load(path.read_text())["jobs"]


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.name)
def test_every_workflow_reporter_is_always_nonblocking_readonly_and_terminal(path):
    jobs = yaml.safe_load(path.read_text())["jobs"]
    reporter = jobs["warning-summary"]
    assert reporter["name"] == "Summarize Workflow Warnings"
    # বাংলা: unified-pipeline-এ WAITING-triage gating যোগ থাকে (non-Rank-1 PR-এ skip) — always() দিয়েই শুরু
    assert reporter["if"] == "always()" or reporter["if"].startswith("always() && ")
    assert reporter["continue-on-error"] is True
    # বাংলা (perf 2026-12-24): ci-pr.yml-এ promote-next-rank-1 ও warning-summary প্যারালালি চলে।
    parallel_terminals = {"warning-summary"}
    if path.name == "ci-pr.yml":
        parallel_terminals.add("promote-next-rank-1")
    assert set(reporter["needs"]) == set(jobs) - parallel_terminals
    assert reporter["permissions"] == {"actions": "read", "checks": "read", "contents": "read"}
    assert reporter["timeout-minutes"] == 5
    assert "environment" not in reporter
    checkout, run = reporter["steps"]
    assert checkout["with"]["ref"] == "${{ github.event.repository.default_branch }}"
    assert checkout["with"]["persist-credentials"] is False
    assert checkout["uses"].startswith("actions/checkout@")
    assert run["run"] == "python3 ops/ci/workflow_annotation_summary.py"
    assert run["env"] == {
        "GH_TOKEN": "${{ github.token }}", "SOURCE_RUN_ID": "${{ github.run_id }}",
        "SOURCE_RUN_ATTEMPT": "${{ github.run_attempt }}", "SOURCE_HEAD_SHA": "${{ github.sha }}",
    }
    for name, job in jobs.items():
        if name == "warning-summary":
            continue
        dependencies = job.get("needs", [])
        if isinstance(dependencies, str):
            dependencies = [dependencies]
        assert "warning-summary" not in dependencies  # observer can never gate production
