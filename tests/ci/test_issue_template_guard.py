"""Offline pytest coverage for scripts/ci/issue_template_guard.py (v2, 2026-12).

The guard shipped with a ``--self-test`` but no pytest module, so the
test-parity guard correctly flagged it as uncovered debt.  This suite locks
the full fail-closed contract (#473) beyond the self-test:

  - conventional-title and priority-bracket acceptance paths;
  - placeholder-title rejection (bare, prefixed and bracketed forms);
  - body-length and section-marker enforcement;
  - routine green-sentry telemetry rejection;
  - bot bypass without auto-labeling;
  - fail-closed behaviour on malformed payloads;
  - CLI ``--self-test`` / ``--validate`` exit codes.

Stdlib-only. Offline. No network, no GitHub calls — the guard is data-only
by design and every assertion runs against pure dict plans.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve()
_ROOT = _HERE.parents[2]
_GUARD = _ROOT / "scripts" / "ci" / "issue_template_guard.py"

_spec = importlib.util.spec_from_file_location("issue_template_guard", _GUARD)
itg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(itg)

GOOD_BODY = (
    "## Context\nNeed one-key SSOT across the federation gateway and "
    "downstream apps.\n## Acceptance Criteria\nOpenAPI valid; tests pass."
)


def _good_issue(**overrides) -> dict:
    payload = {
        "number": 42,
        "author": "someone",
        "title": "feat(gateway): [P1] unified shield",
        "body": GOOD_BODY,
    }
    payload.update(overrides)
    return payload


class TestConventionalTitles:
    def test_conventional_title_passes(self):
        v = itg.validate_issue(_good_issue())
        assert v["verdict"] == "pass"
        assert v["labels_to_add"] == ["status:unclaimed"]
        assert v["close"] is None and v["comment"] is None

    def test_conventional_without_scope_passes(self):
        v = itg.validate_issue(_good_issue(title="feat: [P0] shield"))
        assert v["verdict"] == "pass"

    @pytest.mark.parametrize(
        "type_", ["feat", "fix", "plan", "chore", "docs", "ops", "refactor", "test", "ci", "perf"]
    )
    def test_all_conventional_types_accepted(self, type_):
        v = itg.validate_issue(_good_issue(title=f"{type_}: meaningful subject line here"))
        assert v["verdict"] == "pass", v

    def test_priority_bracket_alone_passes(self):
        v = itg.validate_issue(_good_issue(title="[P2] refund flow"))
        assert v["verdict"] == "pass"

    def test_unknown_type_rejected(self):
        v = itg.validate_issue(_good_issue(title="feature: meaningful subject line here"))
        assert v["verdict"] == "reject"
        assert any("neither conventional" in r for r in v["reasons"])


class TestPlaceholders:
    @pytest.mark.parametrize("subject", ["asdf", "test", "t", "x", "bug", "wip", "none"])
    def test_placeholder_subject_rejected(self, subject):
        v = itg.validate_issue(_good_issue(title=f"fix: {subject}"))
        assert v["verdict"] == "reject"
        # single-char subjects fail the conventional-title regex (needs >=2
        # chars) before the placeholder check fires — both reasons are valid
        # fail-closed outcomes; the verdict must be reject either way.
        assert any(
            "placeholder" in r or "neither conventional" in r for r in v["reasons"]
        ), v["reasons"]

    def test_bracketed_placeholder_rejected(self):
        v = itg.validate_issue(_good_issue(title="[P1] asdf"))
        assert v["verdict"] == "reject"

    def test_real_subject_not_flagged(self):
        v = itg.validate_issue(_good_issue(title="fix: none of the above works"))
        # subject is 'none of the above works' — a real sentence, not placeholder
        assert v["verdict"] == "pass"


class TestBodyContract:
    def test_short_body_rejected(self):
        v = itg.validate_issue(_good_issue(body="short"))
        assert v["verdict"] == "reject"
        assert any("too short" in r for r in v["reasons"])

    def test_unstructured_long_body_rejected(self):
        v = itg.validate_issue(_good_issue(body="x" * 60))
        assert v["verdict"] == "reject"
        assert any("lacks" in r for r in v["reasons"])

    def test_section_marker_lowercase_accepted(self):
        v = itg.validate_issue(
            _good_issue(body="task contract: deliver the guard plus offline self-tests.")
        )
        assert v["verdict"] == "pass"

    def test_markdown_header_accepted(self):
        v = itg.validate_issue(_good_issue(body="## Summary\n" + "detail " * 10))
        assert v["verdict"] == "pass"


class TestSentryAndBots:
    def test_routine_green_sentry_rejected(self):
        v = itg.validate_issue(
            _good_issue(title="[P2] guard(platform): sentry pass 12:00Z — 7/8 alive")
        )
        assert v["verdict"] == "reject"
        assert any("routine green sentry" in r for r in v["reasons"])

    def test_bot_bypass_without_labels(self):
        v = itg.validate_issue(_good_issue(title="asdf", author="dependabot[bot]"))
        assert v["verdict"] == "pass"
        assert v["labels_to_add"] == []
        assert v["reasons"] == ["bot_bypass:dependabot[bot]"]

    @pytest.mark.parametrize(
        "bot", ["github-actions[bot]", "renovate[bot]", "copilot-pull-request-reviewer[bot]"]
    )
    def test_all_known_bots_bypass(self, bot):
        v = itg.validate_issue(_good_issue(title="asdf", author=bot))
        assert v["verdict"] == "pass"
        assert v["labels_to_add"] == []


class TestFailClosed:
    @pytest.mark.parametrize(
        "bad", [None, {}, {"number": 1}, {"title": 7, "body": "x"}, "a string", 12]
    )
    def test_malformed_payload_rejected(self, bad):
        v = itg.validate_issue(bad)
        assert v["verdict"] == "reject"

    def test_reject_plan_shape(self):
        v = itg.validate_issue(_good_issue(title="asdf"))
        assert v["close"] == {"state": "closed", "reason": "not_planned"}
        assert v["labels_to_add"] == ["invalid"]
        assert v["comment"] and "REJECTED" in v["comment"]


class TestCli:
    def test_self_test_exit_zero(self):
        proc = subprocess.run(  # nosec B603 B607 - static argv, repo-owned script, hermetic
            [sys.executable, str(_GUARD), "--self-test"],
            capture_output=True, text=True, timeout=60, check=False,
        )
        assert proc.returncode == 0, proc.stderr
        assert "self-test OK" in proc.stdout

    def test_validate_reject_exit_two(self, tmp_path):
        payload = _good_issue(title="asdf")
        f = tmp_path / "issue.json"
        f.write_text(json.dumps(payload), encoding="utf-8")
        proc = subprocess.run(  # nosec B603 B607 - static argv, tmp_path-owned file
            [sys.executable, str(_GUARD), "--validate", str(f)],
            capture_output=True, text=True, timeout=60, check=False,
        )
        assert proc.returncode == 2
        plan = json.loads(proc.stdout)
        assert plan["verdict"] == "reject"

    def test_validate_pass_exit_zero(self, tmp_path):
        f = tmp_path / "issue.json"
        f.write_text(json.dumps(_good_issue()), encoding="utf-8")
        proc = subprocess.run(  # nosec B603 B607 - static argv, tmp_path-owned file
            [sys.executable, str(_GUARD), "--validate", str(f)],
            capture_output=True, text=True, timeout=60, check=False,
        )
        assert proc.returncode == 0
        assert json.loads(proc.stdout)["verdict"] == "pass"


class TestIntakeLabelSsot:
    def test_pass_plan_uses_generated_live_projection_not_bridge(self):
        path = _ROOT / 'infrastructure/mcp-control-plane/sidecars/issue_label_policy.json'
        policy = json.loads(path.read_text(encoding='utf-8'))
        assert itg.LABEL_PASS == policy['issue_intake_pass']
        assert itg.LABEL_PASS == ['status:unclaimed']
        assert 'bridge:queued' not in itg.validate_issue(_good_issue())['labels_to_add']

    def test_loader_follows_projected_name_instead_of_literal(self, tmp_path):
        policy = {
            'issue_intake_pass': ['intake:ready'],
            'lifecycle': {'intake:ready': {'axis': 'claim', 'status': 'live', 'owner': 'ci'}},
        }
        path = tmp_path / 'policy.json'
        path.write_text(json.dumps(policy), encoding='utf-8')
        assert itg.load_intake_labels(path) == ['intake:ready']

    @pytest.mark.parametrize('projection', [None, [], 'status:unclaimed',
                                          ['missing:label'], ['bridge:queued'],
                                          ['status:unclaimed', 'status:unclaimed'], [None]])
    def test_loader_rejects_missing_malformed_or_dead_projection(self, tmp_path, projection):
        path = _ROOT / 'infrastructure/mcp-control-plane/sidecars/issue_label_policy.json'
        policy = json.loads(path.read_text(encoding='utf-8'))
        policy['issue_intake_pass'] = projection
        target = tmp_path / 'policy.json'
        target.write_text(json.dumps(policy), encoding='utf-8')
        with pytest.raises(ValueError):
            itg.load_intake_labels(target)

    @pytest.mark.parametrize('changes', [{'axis': 'queue'}, {'owner': 'human'},
                                         {'status': 'retired'}, {'protected': True}])
    def test_loader_rejects_unsafe_label_metadata(self, tmp_path, changes):
        policy = {
            'issue_intake_pass': ['intake:ready'],
            'lifecycle': {'intake:ready': {'axis': 'claim', 'status': 'live', 'owner': 'ci', **changes}},
        }
        path = tmp_path / 'policy.json'
        path.write_text(json.dumps(policy), encoding='utf-8')
        with pytest.raises(ValueError):
            itg.load_intake_labels(path)

    @pytest.mark.parametrize('raw', ['[', 'null', '[]'])
    def test_loader_parse_errors_never_fall_back_to_literals(self, tmp_path, raw):
        path = tmp_path / 'policy.json'
        path.write_text(raw, encoding='utf-8')
        with pytest.raises(ValueError):
            itg.load_intake_labels(path)

    def test_missing_policy_is_an_error(self, tmp_path):
        with pytest.raises(ValueError):
            itg.load_intake_labels(tmp_path / 'missing.json')

    @pytest.mark.parametrize('kind', ['missing', 'duplicate', 'dead', 'bad_flag'])
    def test_generator_rejects_invalid_intake_marker(self, kind):
        import copy

        import yaml

        spec = importlib.util.spec_from_file_location('intake_generator', _ROOT / 'scripts/ci/generate_label_policy.py')
        generator = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(generator)
        data = yaml.safe_load((_ROOT / 'config/labels.yml').read_text(encoding='utf-8'))
        data = copy.deepcopy(data)
        for row in data['labels']:
            row.pop('issue_intake_pass', None)
        target = next(row for row in data['labels'] if row['name'] == 'status:unclaimed')
        if kind != 'missing':
            target['issue_intake_pass'] = 'yes' if kind == 'bad_flag' else True
        if kind == 'duplicate':
            next(row for row in data['labels'] if row['name'] == 'status:claimed')['issue_intake_pass'] = True
        if kind == 'dead':
            target['lifecycle'] = 'dead'
        with pytest.raises(generator.SsotError):
            generator.validate_ssot(data)
