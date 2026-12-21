#!/usr/bin/env bash
# Shared PR battery shard entrypoint for both the full CI lane and priority retry.
# Keep this whole job-level check in one place so a retry cannot omit coverage.
set -euo pipefail
# বাংলা (fidelity): রিয়েল Tier-2 battery step-এর env হুবুহু।
export CORE_API_URL=""
export SUPREMEAI_AGENT_TOOLS=""

STATUS_JSON=/tmp/pr-battery-status.json
COVERAGE_JSON=/tmp/pr-coverage.json
JUNIT_XML=/tmp/pr-battery.xml
COVERAGE_LOG=/tmp/pr-coverage-gate.txt
rm -f "$STATUS_JSON" "$COVERAGE_JSON" "$JUNIT_XML" "$COVERAGE_LOG"

battery_rc=0
for attempt in 1 2; do
  set +e
  python ops/ci/run_pytest_budgeted.py \
    --budget-seconds 240 --stall-seconds 90 \
    --status-json "$STATUS_JSON" \
    --coverage-json "$COVERAGE_JSON" -- \
    "@config/ci/pr-battery.args" -n auto --dist worksteal \
    --junitxml="$JUNIT_XML" \
    --cov=apps/core --cov-config=apps/core/.coveragerc --cov-report= --cov-report=json:"$COVERAGE_JSON"
  rc=$?
  set -e
  if [ "$rc" -eq 0 ]; then
    break
  fi
  if [ "$attempt" -eq 1 ]; then
    RETRY=$(python - <<'PY'
import json
from pathlib import Path
try:
    outcome = json.loads(Path("/tmp/pr-battery-status.json").read_text(encoding="utf-8")).get("outcome", "")
except Exception:
    outcome = ""
print(outcome if outcome in ("stall-abort", "deadline-abort", "hard-kill") else "")
PY
    )
    if [ -n "$RETRY" ]; then
      echo "::warning::PR battery hit $RETRY on attempt 1; retrying once cleanly"
      continue
    fi
  fi
  battery_rc=$rc
  break
done

# Preserve the test-level failure details and coverage diagnostics as annotations.
JUNIT_REPORT="$JUNIT_XML" python - <<'PY'
import os
import xml.etree.ElementTree as ET
from pathlib import Path

report = Path(os.environ["JUNIT_REPORT"])
try:
    root = ET.parse(report).getroot()
except (OSError, ET.ParseError):
    print("::warning::PR battery produced no readable JUnit report")
    raise SystemExit(0)

failures = []
for case in root.iter("testcase"):
    if case.find("failure") is None and case.find("error") is None:
        continue
    name = "::".join(part for part in (case.get("classname"), case.get("name")) if part)
    failures.append(name or "unnamed pytest case")
for name in failures[:25]:
    print(f"::error title=PR battery test failure::{name}")
if failures:
    print(f"::error::PR battery reported {len(failures)} failing/error test case(s)")
PY

coverage_rc=0
if [ ! -f "$COVERAGE_JSON" ]; then
  python ops/ci/battery_status_summary.py "$STATUS_JSON" || true
  python - <<'PY'
import json
from pathlib import Path

path = Path("/tmp/pr-battery-status.json")
try:
    status = json.loads(path.read_text(encoding="utf-8"))
except (OSError, json.JSONDecodeError):
    status = {}
outcome = status.get("outcome")
where = str(status.get("where") or "unknown test/location")
where = where.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
if outcome in {"stall-abort", "deadline-abort", "hard-kill"}:
    print(f"::error title=PR battery {outcome}::{where}")
else:
    print("::error::no /tmp/pr-coverage.json — battery produced no coverage; see status above")
PY
  coverage_rc=1
else
  set +e
  python ops/ci/coverage_quality_gate.py "$COVERAGE_JSON" ops/ci/coverage_policy.yaml \
    --profile pr-lane --tiers overall,critical,important 2>&1 | tee "$COVERAGE_LOG"
  coverage_rc=${PIPESTATUS[0]}
  set -e
  {
    echo "### Coverage quality gate (PR lane)"
    echo '```'
    grep -E "Coverage|coverage|tier|Gate|Profile" "$COVERAGE_LOG" \
      | sed -E 's/\x1b\[[0-9;]*m//g' | head -n 30 || true
    echo '```'
  } >> "$GITHUB_STEP_SUMMARY"
fi

if [ "$battery_rc" -ne 0 ] || [ "$coverage_rc" -ne 0 ]; then
  exit 1
fi
