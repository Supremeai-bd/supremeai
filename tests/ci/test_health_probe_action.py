"""Composite health action-এর shell-এ input ও curl argv চুক্তি।"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def probe(tmp_path):
    action = yaml.safe_load((ROOT / ".github/actions/health-probe/action.yml").read_text())
    step = action["runs"]["steps"][0]
    assert all("${{" not in line for line in step["run"].splitlines())
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    curl = bin_dir / "curl"
    curl.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "with open(os.environ['CAPTURE'], 'a') as f: f.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "print(os.environ.get('FAKE_STATUS', '200'), end='')\n"
        "sys.exit(int(os.environ.get('FAKE_EXIT', '0')))\n"
    )
    curl.chmod(0o755)
    capture = tmp_path / "args.jsonl"

    def run(**override):
        env = {
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "PROBE_BASE": "https://example.invalid/",
            "PROBE_PATHS": "/health,/api/v1/live",
            "PROBE_TIMEOUT": "15",
            "PROBE_AUTH_TOKEN": "",
            "CAPTURE": str(capture),
            **override,
        }
        result = subprocess.run(["bash", "-c", step["run"]], env=env, cwd=tmp_path, text=True, capture_output=True)
        calls = [json.loads(line) for line in capture.read_text().splitlines()] if capture.exists() else []
        return result, calls

    return run


def test_header_is_one_argument_and_two_paths_use_one_url_each(probe):
    token = 'demo token;$(touch NEVER_RUN)"'
    result, calls = probe(PROBE_AUTH_TOKEN=token)
    assert result.returncode == 0
    assert len(calls) == 2
    for args in calls:
        assert args[args.index("-H") + 1] == f"Authorization: Bearer {token}"
        assert args.count("-H") == 1
        assert args[-1].startswith("https://example.invalid/")
        assert sum(arg.startswith("https://") for arg in args) == 1
    assert token not in result.stdout + result.stderr


def test_absent_token_and_optional_leading_slash(probe):
    result, calls = probe(PROBE_PATHS=" health, /live ")
    assert result.returncode == 0
    assert [args[-1] for args in calls] == ["https://example.invalid/health", "https://example.invalid/live"]
    assert all("-H" not in args for args in calls)


@pytest.mark.parametrize("override", [
    {"PROBE_BASE": "https://user:secret@example.invalid"},
    {"PROBE_BASE": "file:///tmp/file"},
    {"PROBE_TIMEOUT": '1; echo BAD'},
    {"PROBE_PATHS": ", ,"},
    {"PROBE_PATHS": "/health\n/other"},
    {"PROBE_AUTH_TOKEN": "token\r\nInjected: bad"},
])
def test_invalid_input_fails_before_curl(probe, override):
    result, calls = probe(**override)
    assert result.returncode != 0
    assert calls == []


def test_unhealthy_and_curl_failure_fail_closed(probe):
    result, calls = probe(FAKE_STATUS="503")
    assert result.returncode != 0 and len(calls) == 1
    result, _ = probe(FAKE_STATUS="000", FAKE_EXIT="28")
    assert result.returncode != 0 and "HTTP 000" in result.stdout
