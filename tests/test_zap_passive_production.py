import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.ops import zap_passive_production as scan
sys.path.insert(0, str(Path(__file__).resolve().parent / "ci"))  # nightly_ops_support
from nightly_ops_support import nightly_workflow  # noqa: E402 — split nightly workflow loader


@pytest.mark.parametrize("bad", ["", "http://example.com", "https://example.com/path", "https://example.com/?a=1", "https://user:pass@example.com", "https://127.0.0.1", "https://localhost", "https://example.com:bad", "https://example.com,https://other.com"])
def test_reject_invalid_or_unsafe_target(bad):
    with pytest.raises(ValueError):
        scan.validate_origin(bad)


def test_https_origin_normalized():
    assert scan.validate_origin("https://EXAMPLE.COM:443/") == "https://example.com:443/"


def test_only_proxy_get_without_redirects_or_credentials():
    class Result:
        stdout = "HTTP/1.1 200 Connection established\r\n\r\nHTTP/2 200\r\nCache-Control: public, max-age=60\r\nAccess-Control-Allow-Origin: https://zap-test.invalid\r\n\r\n\nZAP_HTTP_STATUS:200"
    with patch.object(scan.subprocess, "run", return_value=Result()) as run:
        status, headers = scan.request("https://example.com/", True)
    assert status == 200
    assert scan.header_summary(headers)["cors_allow_origin"] == "reflects-test-origin"
    assert scan.header_summary(headers)["cache_directives"] == ["public", "max-age=60"]
    args = run.call_args.args[0]
    assert args[-1] == "https://example.com/"
    assert "--proxy" in args and "--noproxy" in args
    assert "Origin: https://zap-test.invalid" in args
    assert "--location" not in args and "--data" not in args and "--user" not in args


def test_workflow_is_manual_passive_and_full_scan_staging_only():
    jobs = nightly_workflow()['jobs']
    assert jobs['dast']['if'] is False
    assert jobs['dast']['env']['ZAP_TARGET'] == '${{ vars.STAGING_BASE_URL }}'
    job = jobs['production-passive-baseline']
    cond = job['if']
    assert "github.event_name == 'workflow_dispatch'" in cond and 'inputs.run_dast == true' in cond
    assert "github.ref != 'refs/heads/main'" in cond and 'inputs.run_all != true' in cond
    assert all('zaproxy/action-full-scan' not in s.get('uses', '') and 'zaproxy/action-api-scan' not in s.get('uses', '') for s in job['steps'])


def test_header_summary_reports_only_safe_coverage():
    values = scan.header_summary({"access-control-allow-origin": "*", "access-control-allow-credentials": "true", "cache-control": "private, no-store", "content-security-policy": "default-src 'self'", "set-cookie": "secret"})
    assert values == {"cors_allow_origin": "wildcard", "cors_credentials": True, "cache_directives": ["private", "no-store"], "security_headers_present": ["content-security-policy"]}
    assert "secret" not in str(values)
