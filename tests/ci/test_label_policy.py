"""বাংলা: hermetic policy/producer contracts; GitHub/DB-তে কোনো live write নয়।"""
import importlib.util
import json
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SIDECARS = ROOT / 'infrastructure/mcp-control-plane/sidecars'
sys.path.insert(0, str(SIDECARS))
sys.path.insert(0, str(ROOT / 'scripts/agents'))
import issue_label_policy as policy  # noqa: E402 — source-path bootstrap
import gh_label_ensure as ensure  # noqa: E402 — source-path bootstrap


class PolicyTests(unittest.TestCase):
    def test_exact_human_dimensions_and_alias_targets(self):
        self.assertEqual({k: len(v) for k, v in policy.POLICY['human'].items()}, {'priority': 4, 'area': 8, 'type': 5})
        self.assertEqual(len(policy.HUMAN), 17)
        self.assertTrue(set(policy.ALIASES.values()) <= policy.HUMAN)
        self.assertFalse(set(policy.ALIASES) & policy.HUMAN)

    def test_all_aliases_case_whitespace_and_idempotence(self):
        for alias, target in policy.ALIASES.items():
            with self.subTest(alias=alias):
                names = policy.normalize_labels([' ' + alias.upper() + ' ', target, alias])
                self.assertEqual(names, [target])
                self.assertEqual(policy.normalize_labels(names), names)

    def test_ambiguous_priority_risk_area_and_legacy_types_unchanged(self):
        names = ['P1-major', 'medium', 'P2', 'critical', 'risk:major', 'risk:minor',
                 'area:memory', 'area:auth', 'type:security', 'group:step-1', 'seq:2',
                 'queue:rank-99', 'hold:needs-fix', 'approved-by:admin', 'status:claimed']
        self.assertEqual(policy.validate_new_labels(names, set(names)), names)

    def test_unknown_creation_blocked_but_existing_grandfathered(self):
        for name in ['area:typo', 'type:made-up', 'my-new-label', 'typo:security', 'high']:
            with self.subTest(name=name):
                with self.assertRaises(policy.LabelPolicyError):
                    policy.validate_new_labels([name], set())
                self.assertEqual(policy.validate_new_labels([name], {name}), [name])
        for name in ['queue:rank-100', 'group:new-work', 'seq:22', 'status:claimed', 'type:ledger']:
            self.assertEqual(policy.validate_new_labels([name], set()), [name])

    def test_active_claims_and_system_ledgers_are_not_auto_reclassified(self):
        for protected in policy.POLICY['protected_labels']:
            self.assertEqual(policy.normalize_labels(['documentation', protected]), ['documentation', protected])

    def test_no_guess_on_conflicting_types_or_malformed_names(self):
        with self.assertRaises(policy.LabelPolicyError):
            policy.validate_new_labels(['bug', 'enhancement'], set())
        with self.assertRaises(policy.LabelPolicyError):
            policy.normalize_labels([None])


class EnsureTests(unittest.TestCase):
    def test_all_admission_precedes_any_definition_write(self):
        with patch.object(ensure, '_existing_labels', return_value=frozenset()), patch.object(ensure, '_create_label') as create:
            with self.assertRaises(ensure.LabelEnsureError):
                ensure.ensure_labels(['bug', 'area:typo'])
            create.assert_not_called()

    def test_alias_never_recreated_even_if_existing_alias_definition(self):
        with patch.object(ensure, '_existing_labels', return_value=frozenset({'bug'})), patch.object(ensure, '_create_label') as create:
            self.assertEqual(ensure.ensure_labels(['bug', 'type:bug']), ['type:bug'])
            create.assert_called_once_with('type:bug', ensure.DEFAULT_REPO)

    def test_complete_pagination_not_old_300_cap_and_malformed_fails(self):
        with patch.object(ensure.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout='[[{"name":"first"}],[{"name":"last"}]]')) as run:
            self.assertEqual(ensure._existing_labels(ensure.DEFAULT_REPO), {'first', 'last'})
            self.assertIn('--paginate', run.call_args.args[0])
            self.assertIn('--slurp', run.call_args.args[0])
        for text in ['{}', '[]', '[{}]', '[[{}]]', 'null', 'no json']:
            with self.subTest(text=text), patch.object(ensure.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout=text)):
                with self.assertRaises(ensure.LabelEnsureError):
                    ensure._existing_labels(ensure.DEFAULT_REPO)

    def test_422_race_requires_readback_and_failed_lookup_is_not_empty(self):
        exists = SimpleNamespace(returncode=1, stderr='already exists')
        with patch.object(ensure.subprocess, 'run', return_value=exists), patch.object(ensure, '_existing_labels', return_value=frozenset()):
            with self.assertRaises(ensure.LabelEnsureError):
                ensure._create_label('type:bug', ensure.DEFAULT_REPO)
        with patch.object(ensure.subprocess, 'run', return_value=exists), patch.object(ensure, '_existing_labels', return_value=frozenset({'type:bug'})):
            self.assertTrue(ensure._create_label('type:bug', ensure.DEFAULT_REPO))
        with patch.object(ensure.subprocess, 'run', side_effect=subprocess.TimeoutExpired('gh', 30)):
            with self.assertRaises(ensure.LabelEnsureError):
                ensure._existing_labels(ensure.DEFAULT_REPO)

    def test_no_empty_input_network_calls(self):
        with patch.object(ensure, '_existing_labels') as read:
            self.assertEqual(ensure.ensure_labels([]), [])
            read.assert_not_called()


class ProducerBehaviorTests(unittest.TestCase):
    def test_discovery_and_blocker_policy_errors_never_dispatch_create(self):
        import create_issue as creator
        with patch.object(creator, 'ensure_labels', side_effect=ensure.LabelEnsureError('policy denied')), patch.object(creator.subprocess, 'run') as run:
            discovery = creator.create_discovery_issue(1387, 'offline fixture', 'offline')
            blocker = creator.create_blocker_issue(1387, 'offline fixture', 'offline', allow_duplicate=True)
            self.assertFalse(discovery.success)
            self.assertFalse(blocker.success)
            run.assert_not_called()

    def test_late_api_label_failure_does_not_drop_requested_metadata(self):
        import create_issue as creator
        failure = subprocess.CalledProcessError(1, 'gh', stderr='could not add label')
        with patch.object(creator, 'ensure_labels', side_effect=lambda labels: labels), patch.object(creator.subprocess, 'run', side_effect=failure) as run:
            result = creator.create_discovery_issue(1387, 'offline fixture', 'offline', extra_labels=['type:security'])
            self.assertFalse(result.success)
            self.assertEqual(run.call_count, 1)
            self.assertIn('type:security', run.call_args.args[0])

    def test_rules_breaker_policy_errors_do_not_fall_through(self):
        import rules_breaker as scanner
        # বাংলা: scanner-এর package import একই helper-কে resolve করে।
        with patch.object(ensure, 'ensure_labels', side_effect=ensure.LabelEnsureError('policy denied')), patch.object(scanner, 'run') as run:
            scanner.gh_issue_create('offline fixture', 'offline', ['bug'])
            run.assert_not_called()


class WiringTests(unittest.TestCase):
    def test_forms_router_and_tower_use_canonical_policy(self):
        self.assertIn('labels: ["type:bug"', (ROOT / '.github/ISSUE_TEMPLATE/bug_report.yml').read_text())
        self.assertIn('labels: ["type:feature"', (ROOT / '.github/ISSUE_TEMPLATE/feature_request.yml').read_text())
        self.assertIn('"type:bug": ["bug"', (ROOT / 'scripts/ci/issue_router.py').read_text())
        for name in ['src/adapters/github/index.ts', 'src/tools/integrations.tools.ts']:
            self.assertIn('prepareIssueLabels', (ROOT / 'infrastructure/mcp-control-plane' / name).read_text())
        docker = (ROOT / 'infrastructure/mcp-control-plane/Dockerfile').read_text()
        self.assertIn('COPY sidecars ./sidecars', docker)

    def test_producers_do_not_bypass_policy_failure(self):
        discovery = (ROOT / 'scripts/agents/create_issue.py').read_text()
        self.assertNotIn('label-ensure] skipped:', discovery)
        self.assertEqual(discovery.count('labels = ensure_labels(labels)'), 2)
        rules = (ROOT / 'scripts/agents/rules_breaker.py').read_text()
        self.assertIn('labels = ensure_labels(labels, repo=REPO)', rules)
        self.assertIn('blocked issue creation: {exc}")\n        return', rules)

    def test_policy_json_and_loader_are_plain_importable(self):
        self.assertEqual(json.loads((SIDECARS / 'issue_label_policy.json').read_text())['version'], 1)
        spec = importlib.util.spec_from_file_location('label_policy_import_smoke', SIDECARS / 'issue_label_policy.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.normalize_labels(['documentation']), ['type:docs'])


if __name__ == '__main__':
    unittest.main()
