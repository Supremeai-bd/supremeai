"""Sandbox execution runner: tiered policy enforcement (process-local)।

Codex/dsh sandbox tier-এর ধারণা — তবে সৎ সীমাবদ্ধতা সহ:
  এই prototype policy-level enforcement করে (command argv, cwd জেল, env scrub,
  timeout, output cap)। আসল OS-level confinement (Landlock/Seatbelt/bwrap)
  production provider হিসেবে একই seam-এর পেছনে বসবে — interface এখানে দেখানো হয়েছে।

Tier নিয়ম:
  - read-only        : লেখার command (touch/rm/mv/cp/mkdir/tee/dd ইত্যাদি) argv-0 ভিত্তিক block;
                       workspace-এর বাইরে cwd বদলানো যাবে না
  - workspace-write  : workspace-এর ভেতরে লিখতে পারে; `..` দিয়ে বাইরে যাওয়া block
  - danger-full      : tier-এর বাইরে অনুমতি নেই এমন কিছুই ছাড় দেয় না — তবু env scrub ও timeout থাকে
সব tier-এই: env শুধু allowlist (+সর্বনিম্ন প্রয়োজনীয়), timeout, output সাইজ cap।
"""

from __future__ import annotations

# --- SupremeAI feature-flag pattern (agent_tool_policy-এর মতো: surface-এ flag চেক, default OFF) ---
import os as _os

FEATURE_FLAG = "SUPREMEAI_SANDBOX_RUNNER_ENABLED"


def _feature_enabled() -> bool:
    return _os.environ.get(FEATURE_FLAG, "").lower() in ("1", "true", "yes")

import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from core.policy.capability_seam import SandboxTier


class SandboxViolation(PermissionError):
    pass


WRITE_COMMANDS = {
    "touch", "rm", "rmdir", "mv", "cp", "mkdir", "tee", "dd", "install",
    "chmod", "chown", "truncate", "shred", "mkfifo",
}
# python -c / shell redirection জাতীয় লুকোনো-লেখা ধরা: এই token গুলো থাকলে লেখা হিসেবে গণ্য
WRITE_TOKENS = {">", ">>"}


@dataclass
class SandboxResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""
    tier: str = ""
    stdout_truncated: bool = False


class SecurityAnalyzer:
    """Command/args-এর সাধারণ ঝুঁকি বিশ্লেষণ (OpenHands security analyzer-এর হালকা রূপ)।"""

    DANGEROUS = {"rm -rf", "sudo", "chmod 777", "mkfs", "dd if=", "curl | sh", "wget -O - | sh"}

    def analyze(self, argv: list[str]) -> list[str]:
        joined = " ".join(argv)
        findings = []
        for pat in self.DANGEROUS:
            if pat in joined:
                findings.append(f"dangerous-pattern: {pat}")
        if any("..%2f" in a.lower() or a == ".." for a in argv):
            findings.append("path-traversal token '..' উপস্থিত")
        return findings


class LocalSandboxRunner:
    """Process-local provider — OS confinement seam-এর local বাস্তবায়ন।"""

    def __init__(self, workspace: str | Path, env_allowlist: set[str] | None = None,
                 max_output_chars: int = 20_000):
        self.workspace = Path(workspace).resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.env_allowlist = env_allowlist or {"PATH", "LANG", "LC_ALL", "TZ"}
        self.max_output_chars = max_output_chars
        self.analyzer = SecurityAnalyzer()

    # ---------------------------------------------------------------- internal checks
    def _check_tier(self, argv: list[str], tier: SandboxTier, cwd: Path) -> None:
        if not argv:
            raise SandboxViolation("খালি command নয়")
        prog = Path(argv[0]).name.lower()
        is_write = prog in WRITE_COMMANDS or any(t in WRITE_TOKENS for t in argv)
        # python -c দিয়ে ফাইল লেখা (open(...,'w')) read-only-তে block — argv টেক্সট স্ক্যান
        joined = " ".join(argv)
        if prog.startswith("python") and ("'w'" in joined or '"w"' in joined) and "open(" in joined:
            is_write = True
        if tier == SandboxTier.READ_ONLY and is_write:
            raise SandboxViolation(f"read-only tier: লেখার command '{prog}' অনুমোদিত নয়")
        # cwd জেল: workspace-এর বাইরে যাওয়া যাবে না (symlink resolve সহ)
        resolved_cwd = cwd.resolve()
        if self.workspace not in resolved_cwd.parents and resolved_cwd != self.workspace:
            raise SandboxViolation(f"cwd workspace-এর বাইরে: {resolved_cwd}")
        # danger tier ছাড়া path traversal token block
        if tier != SandboxTier.DANGER_FULL_ACCESS:
            trav = self.analyzer.analyze(argv)
            trav = [f for f in trav if f.startswith("path-traversal")]
            if trav:
                raise SandboxViolation("; ".join(trav))

    def _clean_env(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k in self.env_allowlist}
        env.setdefault("PATH", os.environ.get("PATH", ""))
        return env

    # ---------------------------------------------------------------- run
    def run(self, argv: list[str], tier: SandboxTier = SandboxTier.READ_ONLY,
            cwd: str | Path | None = None, timeout_s: float = 10.0) -> SandboxResult:
        workdir = Path(cwd).resolve() if cwd else self.workspace
        self._check_tier(argv, tier, workdir)
        # danger-tier ছাড়া analyzer-এর dangerous pattern থাকলে সতর্কতা হিসেবে block
        findings = [f for f in self.analyzer.analyze(argv) if f.startswith("dangerous-pattern")]
        if findings and tier != SandboxTier.DANGER_FULL_ACCESS:
            raise SandboxViolation("; ".join(findings))
        proc = subprocess.run(
            argv, cwd=str(workdir), env=self._clean_env(),
            capture_output=True, text=True, timeout=timeout_s,
        )
        out = proc.stdout or ""
        truncated = len(out) > self.max_output_chars
        if truncated:
            out = out[: self.max_output_chars] + "\n[... output truncated by sandbox ...]"
        return SandboxResult(returncode=proc.returncode, stdout=out, stderr=proc.stderr or "",
                             tier=tier.value, stdout_truncated=truncated)
