"""Slice 9 tests: tiered sandbox runner + TS repo map + workspace context (real repo)।"""
import sys
import tempfile
import unittest
from pathlib import Path

from core.evaluation.ts_repo_map import (
    build_ts_graph,
    find_definitions,
    render_ts_repo_map,
)
from core.knowledge.workspace_context import WorkspaceContextAssembler
from core.policy.capability_seam import SandboxTier
from core.sandbox.runner import LocalSandboxRunner, SandboxViolation


class TestSandboxRunner(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.ws = Path(self._td.name) / "ws"
        self.ws.mkdir()
        self.runner = LocalSandboxRunner(self.ws)

    def tearDown(self):
        self._td.cleanup()

    def test_readonly_allows_read_blocks_write_command(self):
        (self.ws / "note.txt").write_text("hello", encoding="utf-8")
        r = self.runner.run([sys.executable, "-c", "print(open('note.txt').read())"],
                            tier=SandboxTier.READ_ONLY)
        self.assertEqual(r.returncode, 0)
        self.assertIn("hello", r.stdout)
        with self.assertRaises(SandboxViolation):
            self.runner.run(["touch", "evil.txt"], tier=SandboxTier.READ_ONLY)
        self.assertFalse((self.ws / "evil.txt").exists())

    def test_readonly_blocks_python_write(self):
        with self.assertRaises(SandboxViolation):
            self.runner.run([sys.executable, "-c", "open('x.txt','w').write('y')"],
                            tier=SandboxTier.READ_ONLY)
        self.assertFalse((self.ws / "x.txt").exists())

    def test_workspace_write_inside_ok_outside_blocked(self):
        r = self.runner.run([sys.executable, "-c", "open('made.txt','w').write('ok')"],
                            tier=SandboxTier.WORKSPACE_WRITE)
        self.assertEqual(r.returncode, 0)
        self.assertTrue((self.ws / "made.txt").exists())
        with self.assertRaises(SandboxViolation):
            self.runner.run([sys.executable, "-c", "print(1)"], tier=SandboxTier.WORKSPACE_WRITE,
                            cwd=str(Path(self._td.name)))  # workspace-এর বাইরে cwd

    def test_env_is_scrubbed(self):
        r = self.runner.run(
            [sys.executable, "-c", "import os; print(os.environ.get('SANDBOX_ENV_PROBE','<missing>'))"],
            tier=SandboxTier.READ_ONLY)
        # runner env allowlist-এ SANDBOX_ENV_PROBE নেই বলে parent env (যদি থাকে) পৌঁছাবে না
        self.assertIn("<missing>", r.stdout)

    def test_output_truncation(self):
        self.runner.run([sys.executable, "-c", "print('x'*5000)"],
                        tier=SandboxTier.READ_ONLY)
        # runner default cap 20000 — ছোট আউটপুট truncation হবে না; cap ছোট করে নতুন runner
        small = LocalSandboxRunner(self.ws, max_output_chars=100)
        r2 = small.run([sys.executable, "-c", "print('y'*5000)"], tier=SandboxTier.READ_ONLY)
        self.assertTrue(r2.stdout_truncated)
        self.assertLess(len(r2.stdout), 1000)


class TestTSRepoMap(unittest.TestCase):
    def _fixture(self, root: Path):
        (root / "src").mkdir(parents=True)
        (root / "src" / "api.ts").write_text(
            "export async function fetchUser(id: string) { return id; }\n"
            "export interface User { id: string }\n", encoding="utf-8")
        (root / "src" / "App.tsx").write_text(
            "import { fetchUser } from './api';\n"
            "export function App() { return fetchUser('1'); }\n", encoding="utf-8")

    def test_graph_and_definitions(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._fixture(root)
            g = build_ts_graph(root)
            self.assertEqual(g["metadata"]["fileCount"], 2)
            defs = find_definitions(root, "fetchUser")
            self.assertEqual(len(defs), 1)
            self.assertIn("api.ts", defs[0]["path"])
            self.assertEqual(find_definitions(root, "Missing"), [])

    def test_render_map_budget(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._fixture(root)
            text = render_ts_repo_map(root, max_tokens=500)
            self.assertIn("TS Repo Map", text)
            self.assertIn("fetchUser", text)


class TestWorkspaceContext(unittest.TestCase):
    def test_assembles_agents_relevant_section_within_budget(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "AGENTS.md").write_text(
                "# AGENTS\n\n## Setup commands\n- pip install\n\n## Testing rules\n- সব test চালাও\n",
                encoding="utf-8")
            asm = WorkspaceContextAssembler(root)
            out = asm.assemble(stage="discovery", query="testing", references=["ref-1"])
            self.assertIn("সব test চালাও", out)
            self.assertIn("reference", out)
            self.assertIn("সময় প্রসঙ্গ", out)


if __name__ == "__main__":
    unittest.main()
