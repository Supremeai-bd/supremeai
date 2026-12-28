"""auto_doctor --share redacted diagnostics export.

বাংলা: `doctor --share` প্যাটার্ন — report-এ secret value কখনো থাকে না
(environment inventory = নাম + set-bool মাত্র), credential-shaped substring
final redact sweep-এ mask হয়, আর probe ব্যর্থ হলে null/[]-এ degrade করে
(কখনো crash নয়)।
"""

from __future__ import annotations

import json

import pytest

from ops.ops.auto_doctor import build_share_report, main, redact_text


def test_redact_text_masks_credentials():
    blob = (
        "token=supersecretvalue123 Bearer abcdefghijklmnopqrstuvwxyz "
        "postgres://user:hunter2pass@db.example.com:5432/app "
        "sk-live-1234567890abcd user@example.com "
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signaturepart123"
    )
    out = redact_text(blob)
    for secret in (
        "supersecretvalue123",
        "hunter2pass",
        "sk-live-1234567890abcd",
        "user@example.com",
        "eyJhbGciOiJIUzI1NiJ9",
    ):
        assert secret not in out
    # Host survives the sweep — only the credential is masked.
    assert "db.example.com" in out


def test_share_report_never_contains_env_values(tmp_path):
    report = build_share_report(
        root=tmp_path,
        env={"SUPREMEAI_API_TOKEN": "topsecret-distinctive-value", "FOO": "x"},
    )
    assert "topsecret-distinctive-value" not in json.dumps(report)
    assert report["schema"] == "supremeai-doctor-share/1"
    # No registry/git in tmp_path: probes degrade gracefully, never raise.
    assert report["services"] == []
    assert report["environment_expected"] == {}
    assert report["repo"]["git_head"] is None


def test_share_report_marks_expected_env_presence_and_services(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / "service_registry.yaml").write_text(
        "services:\n"
        "  demo:\n"
        "    render_name: demo-svc\n"
        '    production_url: "https://demo.example.com"\n'
        "    health_path: /health\n"
        "    canonical_url_env: DEMO_URL\n"
        "    canonical_api_key_env: DEMO_KEY\n",
        encoding="utf-8",
    )
    report = build_share_report(root=tmp_path, env={"DEMO_URL": "https://demo.example.com"})
    assert report["environment_expected"]["DEMO_URL"] == {"set": True}
    assert report["environment_expected"]["DEMO_KEY"] == {"set": False}
    assert report["services"] == [
        {
            "id": "demo",
            "render_name": "demo-svc",
            "production_url": "https://demo.example.com",
            "health_path": "/health",
        }
    ]
    assert report["files"]["config/service_registry.yaml"]["present"] is True


def test_main_share_prints_redacted_json(capsys, monkeypatch):
    monkeypatch.setenv("MY_SECRET_TOKEN", "distinctive-secret-999")
    assert main(["--share"]) == 0
    out = capsys.readouterr().out
    payload = json.loads(out)
    assert payload["schema"] == "supremeai-doctor-share/1"
    assert "distinctive-secret-999" not in out
    assert payload["services"], "real registry should yield services"


def test_main_share_out_file(tmp_path, capsys):
    target = tmp_path / "report.json"
    assert main(["--share", "--out", str(target)]) == 0
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["schema"] == "supremeai-doctor-share/1"
    assert capsys.readouterr().out == ""


def test_main_share_conflicts_rejected():
    with pytest.raises(SystemExit):
        main(["--share", "--text", "boom"])
    with pytest.raises(SystemExit):
        main(["--out", "x.json"])
