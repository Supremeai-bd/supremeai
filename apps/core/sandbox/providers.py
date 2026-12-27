"""Sandbox providers: Local (policy-level) + Bwrap (OS-level, bubblewrap)।

একই seam-এ তিন স্তরের provider-এর জায়গা:
  - LocalSandboxProvider : argv/cwd/env/timeout policy enforcement (সব জায়গায় চলে)
  - BwrapProvider        : bubblewrap থাকলে প্রকৃত OS confinement
                           (--unshare-all, শুধু workspace bind)।
                           Binary না থাকলে **চুপচাপ fallback নয়** —
                           SandboxEnforcementUnavailable তুলবে, যাতে operator জানতে পারে
                           যে OS-level সুরক্ষা নেই (নীরব অবনতি Forbidden)।
  - LandlockProvider     : Linux-এ Landlock seccomp পরবর্তী ধাপ হিসেবে এখানেই বসবে।

Bাস্তব wire: LocalSandboxRunner-এর tier check-এর পরেই provider ডাকা হয়,
তাই policy ও enforcement দুটো স্তরই থাকে।
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Protocol

from core.policy.capability_seam import SandboxTier
from core.sandbox.runner import LocalSandboxRunner, SandboxResult


class SandboxEnforcementUnavailable(RuntimeError):
    pass


class TieredRunProvider(Protocol):
    name: str

    def run(self, argv: list[str], tier: SandboxTier, cwd: str | Path,
            timeout_s: float = 10.0) -> SandboxResult:
        ...


class LocalSandboxProvider:
    name = "local-policy"

    def __init__(self, workspace: str | Path):
        self._runner = LocalSandboxRunner(workspace)

    def run(self, argv, tier, cwd, timeout_s=10.0):
        return self._runner.run(argv, tier=tier, cwd=cwd, timeout_s=timeout_s)


class BwrapProvider:
    name = "bwrap"

    def __init__(self, workspace: str | Path):
        self.workspace = Path(workspace).resolve()

    def available(self) -> bool:
        return shutil.which("bwrap") is not None

    def run(self, argv, tier, cwd, timeout_s=10.0):
        if not self.available():
            raise SandboxEnforcementUnavailable(
                "bubblewrap (bwrap) পাওয়া যায়নি — OS-level confinement নেই। "
                "Production-এ bwrap install করুন অথবা Landlock provider ব্যবহার করুন; "
                "চুপচাপ local policy-তে নেমে যাওয়া হবে না।")
        workdir = Path(cwd).resolve()
        full = [
            "bwrap",
            "--ro-bind", "/", "/",
            "--bind", str(self.workspace), str(self.workspace),
            "--dev", "/dev", "--proc", "/proc",
            "--unshare-all", "--die-with-parent",
            "--chdir", str(workdir),
            "--",
            *argv,
        ]
        proc = subprocess.run(full, capture_output=True, text=True, timeout=timeout_s)
        return SandboxResult(returncode=proc.returncode, stdout=proc.stdout or "",
                             stderr=proc.stderr or "", tier=tier.value)
