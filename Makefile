# SupremeAI — developer entry points (make help)
#
# Why a Makefile and NOT a root pyproject.toml:
#   * `pytest.ini` and `ruff.toml` are the single sources of config (creed:
#     "the same job always follows the same code path"). A root `pyproject.toml`
#     would be a *second* config surface for the same two tools.
#   * `ops/ci/bump_candidate_probe.py` / `py_dep_cve_guard.py` treat any
#     tracked `pyproject.toml` as a dependency manifest and start asserting
#     Poetry/PEP-621 shape + lock coverage against it. We have per-package
#     `requirements.lock` files; a stub pyproject would create false drift.
#   * Nothing in CI does `pip install -e .` — the images copy requirements
#     locks (see `gateway/Dockerfile`). So there is nothing to package.
#
# Everything below is a thin wrapper over the canonical command, so
# `make <target>` and the raw command can never diverge.

# PY= selects the interpreter. Most targets need PyYAML; `make venv` builds one.
PY ?= python3
ARGS ?=

.DEFAULT_GOAL := help
.PHONY: help venv gates test test-shard test-all lint guards index doctor clean decision-catalog pipeline-timing

help: ## Show the available targets
	@grep -E '^[a-z-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-10s\033[0m %s\n", $$1, $$2}'

# বাংলা: raw metadata ignored cache-এ; এই target শুধু offline baseline report দেয়।
pipeline-timing: ## Offline timing report (TIMING_INPUT=path/to/input.json make pipeline-timing)
	$(PY) ops/ci/analyze_pipeline_timing.py --input "$${TIMING_INPUT:?Set TIMING_INPUT to the offline Actions dataset}"

decision-catalog: ## Print the AI decision-record reasoning-pattern catalog
	$(PY) ops/ci/decision_records.py --catalog

venv: ## Create .venv with the lock deps + dev tools (use: make gates PY=.venv/bin/python)
	@$(PY) -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11, 5) else 1)' || { \
		echo "The locks pin packages that require Python >= 3.11.5 (found $$($(PY) -V 2>&1))."; \
		echo "Pick a newer interpreter, e.g. make venv PY=python3.12"; exit 1; }
	$(PY) -m venv .venv
	.venv/bin/python -m pip install -q --upgrade pip
	.venv/bin/python -m pip install -q -r apps/core/requirements.lock -r apps/gateway/requirements.lock
	.venv/bin/python -m pip install -q pyyaml ruff pytest pytest-asyncio pytest-mock
	@echo "ready: make gates PY=.venv/bin/python"

gates: ## Fast fail-closed gates (same set the local guard roster runs first)
	@$(PY) -c "import yaml" 2>/dev/null || { echo "PyYAML missing in '$(PY)' — run 'make venv' then 'make gates PY=.venv/bin/python', or: $(PY) -m pip install pyyaml"; exit 1; }
	$(PY) ops/ci/generate_agents_md.py --check
	$(PY) ops/ops/generate_script_index.py --check-committed
	$(PY) ops/ci/validate_config_registry.py
	$(PY) ops/ci/check_config_contract.py
	$(PY) ops/ci/ghost_host_guard.py --self-test
	$(PY) ops/ci/ghost_host_guard.py --check
	$(PY) ops/ci/sarif_permission_guard.py --self-test
	$(PY) ops/ci/sarif_permission_guard.py --check
	$(PY) ops/ci/deploy_preflight_guard.py --step1-syntax

test: ## Run the PR battery (@config/ci/pr-battery.args — path-sharded: core/gateway/browser/tests/infra)
	$(PY) -m pytest @"config/ci/pr-battery.args"

# Prefix-map: core -> apps/core, gateway -> apps/gateway, browser -> apps/browser,
# tests -> tests/, infra -> infra/. Empty SHARD runs the full battery.
test-shard: ## Run one battery shard (SHARD=core|gateway|browser|tests|infra)
	@if [ -z "$(SHARD)" ]; then \
		echo "SHARD empty — running full battery"; \
		$(PY) -m pytest @"config/ci/pr-battery.args"; \
	elif [ "$(SHARD)" = "tests" ] || [ "$(SHARD)" = "infra" ]; then \
		$(PY) -m pytest $$(grep -E "^$(SHARD)/" config/ci/pr-battery.args); \
	else \
		$(PY) -m pytest $$(grep -E "^apps/$(SHARD)/" config/ci/pr-battery.args); \
	fi

# test-all runs `pytest` → pytest.ini testpaths = tests/ + apps/core/tests/ +
# apps/gateway/tests/. apps/browser/tests/ is deliberately NOT here — it needs
# real Chromium + playwright and runs only in the nightly Tier-3 arm
# (.github/workflows/_nightly-tests.yml) and the PR battery shard.
test-all: ## Run the full configured suite (pytest.ini testpaths: tests/ apps/core/tests/ apps/gateway/tests/)
	$(PY) -m pytest

# Scope decision: lint covers the apps/... trees + ops/ci/ (the CI ruff scope).
# We deliberately do NOT lint the whole ops/ tree — CI's own ruff step is
# `apps/core/ apps/gateway/ ops/ci/ --select E9,F63,F7,F82`, and the Makefile
# documents that so `make lint` never diverges from CI for the same files.
lint: ## ruff check (fatal subset, matches CI) (pass ARGS=<paths> to narrow)
	$(PY) -m ruff check --select E9,F63,F7,F82 $(if $(ARGS),$(ARGS),apps/core/ apps/gateway/ apps/browser/ ops/ci/)

lint-all: ## ruff check (all rules, advisory)
	$(PY) -m ruff check $(if $(ARGS),$(ARGS),apps/core/ apps/gateway/ apps/browser/ ops/ci/)

guards: ## Full guard roster (slower; the same list CI runs in Tier 1/2)
	$(PY) ops/ci/run_all_guards.py

failure-intake: ## Validate the failure-trace intake + retrain readiness (#2373 feedback loop)
	$(PY) infra/tiny-brain-distill/ingest_failure_trace.py

teacher-traces: ## Generate E4-A Gateway teacher traces for Tiny Brain distillation (#2596)
	$(PY) infra/tiny-brain-distill/generate_teacher_traces.py $(ARGS)

index: ## Regenerate ops/ops/_INDEX.md after adding/removing a script
	$(PY) ops/ops/generate_script_index.py

doctor: ## Deployment preflight doctor (reads the live fleet, no writes)
	$(PY) ops/ci/deploy_doctor.py --help >/dev/null 2>&1 && $(PY) ops/ci/deploy_doctor.py || \
		echo "deploy_doctor has no default mode; see 'python ops/ci/deploy_doctor.py --help'"

clean: ## Remove local caches (does not touch the git tree)
	rm -rf .pytest_cache .ruff_cache .mypy_cache __pycache__
	find . -name '__pycache__' -type d -prune -not -path './.git/*' -exec rm -rf {} + 2>/dev/null || true

promote-decision:
	python ops/ci/promote_decision_record.py --help
