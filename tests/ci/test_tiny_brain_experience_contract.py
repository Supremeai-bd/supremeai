"""Contract parity test: MCP Tower `tiny_brain.experience` schema vs Brain backend `ExperienceRecordRequest`.

# বাংলা মন্তব্য: MCP Tower স্কিমা এবং Brain /v1/brain/experience Pydantic মডেলের মধ্যে
# decision_id required-কন্ট্রাক্ট যাতে কখনো ড্রিফট না করে, তার জন্য স্থায়ী গার্ড।
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOWER_TOOLS = ROOT / "infra/mcp-control-plane/src/tools/tiny_brain.tools.ts"
BRAIN_SCHEMAS = ROOT / "apps/core/services/brain/schemas.py"


def test_tiny_brain_experience_decision_id_is_required_in_tower_and_brain() -> None:
    tower_src = TOWER_TOOLS.read_text(encoding="utf-8")
    brain_src = BRAIN_SCHEMAS.read_text(encoding="utf-8")

    # 1. Tower schema must declare decision_id as required UUID (not .optional())
    m = re.search(r'"tiny_brain\.experience"[\s\S]{0,2500}?decision_id:\s*([^\n]+)', tower_src)
    assert m is not None, "decision_id field missing from tiny_brain.experience tool schema"
    decl = m.group(1)
    assert "z.string().uuid()" in decl, f"unexpected decision_id validator: {decl}"
    assert ".optional()" not in decl, (
        "tiny_brain.experience decision_id must not be .optional() while Brain requires it (HTTP 422)"
    )

    # 2. Brain ExperienceRecordRequest must still declare decision_id as required UUID
    bm = re.search(r"class ExperienceRecordRequest[\s\S]{0,1200}?decision_id:\s*([^\n]+)", brain_src)
    assert bm is not None, "decision_id missing from ExperienceRecordRequest in brain/schemas.py"
    assert "UUID" in bm.group(1), f"unexpected Brain decision_id type: {bm.group(1)}"
