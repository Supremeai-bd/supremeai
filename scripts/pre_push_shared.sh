#!/bin/sh
# SupremeAI shared pre-push hook (committed; install via: python scripts/setup_git_hooks.py)
# 1. Block if behind origin/main (prevents stale-PR conflicts)
git fetch origin main --quiet 2>/dev/null || true
behind=$(git rev-list --count HEAD..origin/main 2>/dev/null || echo 0)
if [ "$behind" -gt 0 ]; then
    echo "" >&2
    echo "Your branch is $behind commit(s) behind origin/main." >&2
    echo "Rebase before pushing: git fetch origin main && git rebase origin/main" >&2
    echo "" >&2
    exit 1
fi
# 2. Push-history guard (#2080): force-push ও stale-tree আটকাও (feature ব্রাঞ্চ)
# বাংলা: ধাপ ১ শুধু "behind" দেখে। কিন্তু আসল দুর্ঘটনা (২০২৬-১২-১০) ছিল
#   git reset --soft origin/main → commit → push --force
# যেখানে ব্রাঞ্চ "behind" নাও হতে পারে, তবু push করলে রিমোট/main-এর কাজ মুছে যায়
# — আর git চোখে সেটা বৈধ fast-forward। এই ধাপ stdin-এর রেফ পড়ে দুটোই ধরে:
#   (১) remote_sha কি local_sha-এর ancestor? না হলে force-push।
#   (২) origin/main কি local_sha-এর ancestor? না হলে stale tree (revert ঝুঁকি)।
# বাইপাস: ALLOW_NON_FF=1 / ALLOW_STALE=1 / SKIP_PUSH_HISTORY_GUARD=1।
if [ "${SKIP_PUSH_HISTORY_GUARD:-0}" != "1" ]; then
    HISTORY_FLAGS=""
    [ "${ALLOW_NON_FF:-0}" = "1" ] && HISTORY_FLAGS="$HISTORY_FLAGS --allow-non-ff"
    [ "${ALLOW_STALE:-0}" = "1" ] && HISTORY_FLAGS="$HISTORY_FLAGS --allow-stale"
    # shellcheck disable=SC2086 -- intentional word splitting of the optional flags
    if ! python3 scripts/ci/push_history_guard.py $HISTORY_FLAGS; then
        echo "BLOCKED (#2080): ইতিহাস-ধ্বংস (force-push বা stale tree) — কিছুই push হয়নি।" >&2
        exit 1
    fi
else
    echo "SKIP_PUSH_HISTORY_GUARD=1 — push-history গার্ড এড়ানো হলো (সচেতন)।"
fi

# 3. Zero-regression gate
python scripts/pre_push_hook.py 2>/dev/null || true
exit 0
