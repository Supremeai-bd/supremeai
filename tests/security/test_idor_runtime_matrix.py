"""Regression tests for honest IDOR assessment outcomes; no target requests are made."""

from __future__ import annotations

import json

import pytest

from scripts.security import idor_runtime_matrix as matrix


def test_only_explicit_expected_statuses_prove_a_clean_row() -> None:
    row, findings, inconclusive = matrix._evaluate_resource(
        "GET", "/api/v1/projects/test-resource", 401, 200, 404
    )

    assert row["verdict"] == "ok"
    assert row["assessment_complete"] is True
    assert findings == []
    assert inconclusive == []
    assert matrix._assessment_status([row]) == "complete"
    assert matrix._build_report("complete", [row], [], [], [])["verified"] == {
        "unauthenticated_denied": True,
        "owner_allowed": True,
        "cross_account_denied": True,
    }


@pytest.mark.parametrize("status", [429, 500, -1])
def test_unexpected_or_error_cross_account_status_is_inconclusive(status: int) -> None:
    row, findings, inconclusive = matrix._evaluate_resource(
        "GET", "/api/v1/projects/test-resource", 401, 200, status
    )
    report = matrix._build_report(
        matrix._assessment_status([row]), [row], findings, inconclusive, []
    )

    assert findings == []
    assert row["verdict"] == "inconclusive"
    assert row["assessment_complete"] is False
    assert report["assessment_status"] == "partial"
    assert report["verified"]["cross_account_denied"] is None
    assert inconclusive[0]["check"] == "cross_account_denied"


def test_anonymous_access_is_a_confirmed_finding_and_not_a_clean_row() -> None:
    row, findings, inconclusive = matrix._evaluate_resource(
        "GET", "/api/v1/projects/test-resource", 200, 200, 404
    )
    report = matrix._build_report(
        matrix._assessment_status([row]), [row], findings, inconclusive, []
    )

    assert report["assessment_status"] == "complete"
    assert len(report["findings"]) == 1
    assert (
        report["findings"][0]["title"] == "Unauthenticated access to protected resource"
    )
    assert report["verified"]["unauthenticated_denied"] is False
    assert "response_sample" not in report["findings"][0]


def test_confirmed_finding_does_not_hide_an_inconclusive_check() -> None:
    row, findings, inconclusive = matrix._evaluate_resource(
        "GET", "/api/v1/projects/test-resource", 200, 200, 503
    )

    assert row["verdict"] == "finding"
    assert row["assessment_complete"] is False
    assert matrix._assessment_status([row]) == "partial"
    assert findings
    assert inconclusive


def test_all_failed_probes_are_failed_not_clean() -> None:
    row, findings, inconclusive = matrix._evaluate_resource(
        "GET", "/api/v1/projects/test-resource", -1, -1, -1
    )
    report = matrix._build_report(
        matrix._assessment_status([row]), [row], findings, inconclusive, []
    )

    assert report["assessment_status"] == "failed"
    assert report["verified"] == {
        "unauthenticated_denied": None,
        "owner_allowed": None,
        "cross_account_denied": None,
    }


@pytest.mark.parametrize(
    "resource",
    ("GET https://attacker.example/path", "GET //[malformed"),
)
def test_invalid_resource_target_is_rejected_without_network(resource: str) -> None:
    resources, invalid = matrix._parse_resources(resource)

    assert resources == []
    assert invalid is True


def test_non_finite_timeout_is_not_assessed_without_network(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("IDOR_TIMEOUT", "nan")
    monkeypatch.setattr(
        matrix,
        "_login",
        lambda *_args, **_kwargs: pytest.fail("invalid timeout must not log in"),
    )

    assert matrix.main() == 1
    report_path = next((tmp_path / "reports").glob("idor_matrix_*.json"))
    report = json.loads(report_path.read_text(encoding="utf-8"))

    assert report["assessment_status"] == "not_assessed"
    assert report["errors"] == ["IDOR_TIMEOUT must be finite and positive"]


def test_missing_configuration_writes_explicit_not_assessed_report(
    tmp_path, monkeypatch
) -> None:
    for name in (
        "IDOR_BASE_URL",
        "DAST_BASE_URL",
        "IDOR_USER_A_EMAIL",
        "IDOR_USER_A_PASSWORD",
        "IDOR_USER_B_EMAIL",
        "IDOR_USER_B_PASSWORD",
        "IDOR_RESOURCES",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        matrix,
        "_login",
        lambda *_args, **_kwargs: pytest.fail("not_assessed preflight must not log in"),
    )

    assert matrix.main() == 1
    report_path = next((tmp_path / "reports").glob("idor_matrix_*.json"))
    report = json.loads(report_path.read_text(encoding="utf-8"))

    assert report["assessment_status"] == "not_assessed"
    assert report["rows"] == []
    assert report["findings"] == []
    assert report["verified"] == {
        "unauthenticated_denied": None,
        "owner_allowed": None,
        "cross_account_denied": None,
    }
    assert "base_url" not in report


def test_main_returns_partial_for_unexpected_response_without_leaking_body(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("IDOR_BASE_URL", "https://staging.example.invalid")
    monkeypatch.setenv("IDOR_USER_A_EMAIL", "test-a@example.invalid")
    monkeypatch.setenv("IDOR_USER_A_PASSWORD", "synthetic-a")
    monkeypatch.setenv("IDOR_USER_B_EMAIL", "test-b@example.invalid")
    monkeypatch.setenv("IDOR_USER_B_PASSWORD", "synthetic-b")
    monkeypatch.setenv("IDOR_RESOURCES", "GET /api/v1/projects/synthetic-id")
    monkeypatch.setattr(matrix, "_login", lambda *_args, **_kwargs: "test-token")
    statuses = iter((401, 200, 503))
    monkeypatch.setattr(
        matrix,
        "_request",
        lambda *_args, **_kwargs: (next(statuses), {"private": "not for report"}),
    )

    assert matrix.main() == 1
    report_path = next((tmp_path / "reports").glob("idor_matrix_*.json"))
    report_text = report_path.read_text(encoding="utf-8")
    report = json.loads(report_text)

    assert report["assessment_status"] == "partial"
    assert report["verified"]["cross_account_denied"] is None
    assert report["findings"] == []
    assert "private" not in report_text
    assert "staging.example.invalid" not in report_text


def test_login_failure_is_failed_without_logging_exception_details(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("IDOR_BASE_URL", "https://staging.example.invalid")
    monkeypatch.setenv("IDOR_USER_A_EMAIL", "test-a@example.invalid")
    monkeypatch.setenv("IDOR_USER_A_PASSWORD", "synthetic-a")
    monkeypatch.setenv("IDOR_USER_B_EMAIL", "test-b@example.invalid")
    monkeypatch.setenv("IDOR_USER_B_PASSWORD", "synthetic-b")
    monkeypatch.setenv("IDOR_RESOURCES", "GET /api/v1/projects/synthetic-id")

    def fail_login(*_args, **_kwargs):
        raise RuntimeError("credential details must not be reported")

    monkeypatch.setattr(matrix, "_login", fail_login)
    monkeypatch.setattr(
        matrix,
        "_request",
        lambda *_args, **_kwargs: pytest.fail("failed login must not probe resources"),
    )

    assert matrix.main() == 1
    report_path = next((tmp_path / "reports").glob("idor_matrix_*.json"))
    report_text = report_path.read_text(encoding="utf-8")
    report = json.loads(report_text)

    assert report["assessment_status"] == "failed"
    assert report["errors"] == ["account authentication failed (RuntimeError)"]
    assert "credential details" not in report_text
    assert "test-a@example.invalid" not in report_text


def test_main_returns_zero_only_for_complete_clean_matrix(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("IDOR_BASE_URL", "https://staging.example.invalid")
    monkeypatch.setenv("IDOR_USER_A_EMAIL", "test-a@example.invalid")
    monkeypatch.setenv("IDOR_USER_A_PASSWORD", "synthetic-a")
    monkeypatch.setenv("IDOR_USER_B_EMAIL", "test-b@example.invalid")
    monkeypatch.setenv("IDOR_USER_B_PASSWORD", "synthetic-b")
    monkeypatch.setenv("IDOR_RESOURCES", "GET /api/v1/projects/synthetic-id")
    monkeypatch.setattr(matrix, "_login", lambda *_args, **_kwargs: "test-token")
    statuses = iter((401, 200, 404))
    monkeypatch.setattr(
        matrix,
        "_request",
        lambda *_args, **_kwargs: (next(statuses), {}),
    )

    assert matrix.main() == 0
    report_path = next((tmp_path / "reports").glob("idor_matrix_*.json"))
    report = json.loads(report_path.read_text(encoding="utf-8"))

    assert report["assessment_status"] == "complete"
    assert report["verified"] == {
        "unauthenticated_denied": True,
        "owner_allowed": True,
        "cross_account_denied": True,
    }
    assert report["findings"] == []


def test_main_returns_two_for_confirmed_idor_without_response_body(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("IDOR_BASE_URL", "https://staging.example.invalid")
    monkeypatch.setenv("IDOR_USER_A_EMAIL", "test-a@example.invalid")
    monkeypatch.setenv("IDOR_USER_A_PASSWORD", "synthetic-a")
    monkeypatch.setenv("IDOR_USER_B_EMAIL", "test-b@example.invalid")
    monkeypatch.setenv("IDOR_USER_B_PASSWORD", "synthetic-b")
    monkeypatch.setenv("IDOR_RESOURCES", "GET /api/v1/projects/synthetic-id")
    monkeypatch.setattr(matrix, "_login", lambda *_args, **_kwargs: "test-token")
    statuses = iter((401, 200, 200))
    monkeypatch.setattr(
        matrix,
        "_request",
        lambda *_args, **_kwargs: (next(statuses), {"private": "not for report"}),
    )

    assert matrix.main() == 2
    report_path = next((tmp_path / "reports").glob("idor_matrix_*.json"))
    report_text = report_path.read_text(encoding="utf-8")
    report = json.loads(report_text)

    assert report["assessment_status"] == "complete"
    assert len(report["findings"]) == 1
    assert report["verified"]["cross_account_denied"] is False
    assert "response_sample" not in report["findings"][0]
    assert "private" not in report_text
    assert "staging.example.invalid" not in report_text
