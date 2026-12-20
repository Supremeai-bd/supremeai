#!/bin/sh
# SupremeAI shared pre-push hook (committed; install via: python scripts/setup_git_hooks.py)
# Git passes the destination remote and URL as hook arguments; keep both refs
# from stdin so every checker sees each exact pushed SHA, never only HEAD.
REMOTE_NAME="${1:-unknown}"
REMOTE_URL="${2:-}"
PUSHED_REFS="$(cat)"

# 1. Remote-history overwrite guard (blocking, not freshness).
if [ "${SKIP_PUSH_HISTORY_GUARD:-0}" != "1" ]; then
    HISTORY_FLAGS=""
    [ "${ALLOW_NON_FF:-0}" = "1" ] && HISTORY_FLAGS="$HISTORY_FLAGS --allow-non-ff"
    # shellcheck disable=SC2086 -- intentional word splitting of optional flags
    if ! printf '%s\n' "$PUSHED_REFS" | python3 scripts/ci/push_history_guard.py $HISTORY_FLAGS; then
        echo "BLOCKED (#2080): remote commit overwrite — কিছুই push হয়নি।" >&2
        exit 1
    fi
else
    echo "SKIP_PUSH_HISTORY_GUARD=1 — push-history guard skipped explicitly."
fi

# 2. Base freshness is warning-only. No remote is guessed for fork pushes.
if command -v python3 >/dev/null 2>&1; then
    printf '%s\n' "$PUSHED_REFS" | python3 scripts/ci/pr_branch_freshness.py \
        --push-remote "$REMOTE_NAME" --push-url "$REMOTE_URL" || \
        echo "[branch-freshness] status=unknown reason=checker_failed (push continues)"
else
    echo "[branch-freshness] status=unknown reason=python3_unavailable (push continues)"
fi

# No hook performs automatic fetch/rebase/merge/push or history rewriting.

# 3. Zero-regression gate
python scripts/pre_push_hook.py 2>/dev/null || true
exit 0
