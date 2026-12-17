"""Shared loader for the split "🔧 Nightly Ops & Maintenance" workflow.

বাংলা: `ops-maintenance.yml` umbrella + `_nightly-*.yml` অংশ — সাধারণ loader `workflow_split_support`-এর
পাতলা wrapper (একই রানের কার্যকর flattened রূপ; নিয়মগুলো সেখানে লেখা)।
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from workflow_split_support import LOCAL_CALL, ROOT, WORKFLOWS, effective_workflow, job_text, workflow_files, workflow_text
from workflow_split_support import called_files as _called_files

__all__ = ["LOCAL_CALL", "ROOT", "WORKFLOWS", "UMBRELLA", "called_files", "nightly_files", "nightly_text",
           "nightly_workflow", "nightly_jobs", "nightly_job_text"]

UMBRELLA = WORKFLOWS / "ops-maintenance.yml"
_PREFIX = "_nightly-"


def called_files() -> list[Path]:
    return _called_files(UMBRELLA.name, _PREFIX)


def nightly_files() -> list[Path]:
    return workflow_files(UMBRELLA.name, _PREFIX)


def nightly_text() -> str:
    return workflow_text(UMBRELLA.name, _PREFIX)


def nightly_workflow(loader: Any | None = None) -> dict[str, Any]:
    # বাংলা: loader=None হলে effective_workflow→default_loader() নিজেই resolve করে;
    # yaml না থাকলেও nightly_text-পথ (stdlib-only চুক্তি) এই মডিউল লোড করতে পারে।
    return effective_workflow(UMBRELLA.name, _PREFIX, loader)


def nightly_jobs() -> dict[str, Any]:
    return nightly_workflow()["jobs"]


def nightly_job_text(job_id: str) -> str:
    return job_text(UMBRELLA.name, _PREFIX, job_id)
