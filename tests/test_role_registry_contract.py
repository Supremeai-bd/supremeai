#!/usr/bin/env python3
"""RoleRegistry fail-closed contract tests (#497 criterion 1) — S10 registry layer.

সূত্র: আগে tests/test_s10_ecosystem_scout.py-তে ছিল; ecosystem_scout_reference
হার্ড-কাটের (#1915 Delete রায়) সময় registry-কন্ট্রাক্ট অংশটি এখানে সংরক্ষিত
(role_registry + role_trigger_matrix = SSOT, অপরিবর্তিত)।

Pure stdlib. Run: python3 -m unittest test_role_registry_contract -v
"""

import sys
import unittest
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent / "scripts" / "agents"
sys.path.insert(0, str(AGENTS))

import role_registry as reg  # noqa: E402
import role_trigger_matrix as rtm  # noqa: E402


class RoleRegistryContract(unittest.TestCase):
    def test_01_scout_registered(self):
        registry = reg.default_registry()
        self.assertEqual(registry.list_roles(), ("ecosystem-scout",))
        record = registry.get("ecosystem-scout")
        self.assertTrue(record.read_only)

    def test_02_scoped_weapons_superset_of_ssot(self):
        # Issue #497 mandates: read-only URL, AST parser, repo inspector,
        # artifact writer — plus the #489 dispatch weapons.
        self.assertEqual(
            reg.SCOUT_WEAPONS,
            frozenset(
                {
                    "search_web",
                    "read_url_content",
                    "gh_issue_create",
                    "ast_parser",
                    "repo_inspector",
                    "artifact_writer",
                }
            ),
        )
        self.assertTrue(rtm.provision_weapons("ecosystem-scout") <= reg.SCOUT_WEAPONS)

    def test_03_read_only_invariant(self):
        self.assertFalse(reg.SCOUT_WEAPONS & rtm.CODE_WRITE_WEAPONS)
        registry = reg.default_registry()
        self.assertTrue(registry.check_read_only("ecosystem-scout"))

    def test_04_fail_closed_lookups(self):
        registry = reg.default_registry()
        with self.assertRaises(ValueError):
            registry.get("ghost")

    def test_05_fail_closed_registrations(self):
        registry = reg.default_registry()
        bad = [
            reg.RoleRecord(
                role_id="ghost",
                display_name="g",
                operational_weapons=frozenset({"search_web"}),
                read_only=True,
                description="x",
            ),
            reg.RoleRecord(
                role_id="ecosystem-scout",
                display_name="dup",
                operational_weapons=reg.SCOUT_WEAPONS,
                read_only=True,
                description="x",
            ),
            reg.RoleRecord(
                role_id="ecosystem-scout",
                display_name="leak",
                operational_weapons=reg.SCOUT_WEAPONS | {"write_to_file"},
                read_only=True,
                description="x",
            ),
        ]
        for record in bad:
            with self.assertRaises(ValueError):
                registry.register(record)


if __name__ == "__main__":
    unittest.main()
