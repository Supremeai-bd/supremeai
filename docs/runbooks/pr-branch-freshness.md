# PR branch freshness: warning-only pilot

Both supported pre-push hook implementations run a warning-only comparison of the exact branch SHA in Git's pre-push input against a configured base branch. It does not use the checked-out `HEAD` as a substitute, and it never rebases, merges, pushes, resolves conflicts, or blocks a push. Tags, deletion pushes, and protected `main`/`master` refs are excluded from the feature-branch comparison.

## Opt in

The repository has two legacy opt-in hook installers: `python scripts/ops/activate_githooks.py --activate` enables `.githooks/pre-push`, while `python scripts/setup_git_hooks.py` installs `scripts/pre_push_shared.sh` in `.git/hooks`. Both shipped pre-push hooks now invoke the same checker and preserve the four-column ref input. Prefer the `.githooks/` activation command for the shared guard roster; do not install both into competing `core.hooksPath` values. Hooks remain opt-in.

Choose the trusted base remote explicitly for this clone/worktree:

```sh
git config --local supremeai.freshnessBaseRemote upstream
```

The hook reads that local Git config key. `SUPREMEAI_FRESHNESS_BASE_REMOTE` can override it for one process. Set `SUPREMEAI_FRESHNESS_BASE_BRANCH` or `supremeai.freshnessBaseBranch` only when the relevant PR target is not `main`; it defaults explicitly to `main`. Do not infer a fork's PR base from the push remote name. When the base remote is not configured or cannot be verified/fetched, the result is `unknown`, the hook continues, and no freshness claim is made. Fetch has a 12-second bound. Shallow history, missing ancestry, a push containing multiple candidate branches, ambiguous policy, or offline operation are also reported as unknown.

A `behind-or-diverged` warning suggests reviewing `git fetch <base-remote> <base-branch>` and, only if appropriate, `git rebase <base-remote>/<base-branch>`. Save uncommitted work first. Rebase is a deliberate human action. Published branch history may require `--force-with-lease` after review; never use plain `--force`, and stop if the remote changed unexpectedly.

## Boundaries and audit status

- Hooks are local convenience only: they can be skipped and are not invoked for web/API pushes. They do not replace CI or merge protection.
- Pre-commit remains offline-capable; this feature performs no pre-commit network operation.
- The existing non-fast-forward history-loss guard remains blocking. Freshness itself is advisory.
- `unified-pipeline.yml` uses `cancel-in-progress: false`; trusted main push and scheduled runs are not superseded by a cancellation setting. Per-PR cancellation remains in `ci-pr.yml`.
- Admin branch-protection/ruleset audit is still owner-coordination: the repository's API access returned 403. Do not infer that required checks, bypasses, merge methods, or queue settings are correct. No required check names were changed and no native merge queue was enabled.
- Baseline metrics (stale-base frequency, conflicts, PR wait/reruns, runner minutes, throughput) and branch auto-delete behavior need an owner-observed pilot; this code does not claim those values or treat PR #2350 as universal evidence.

## Pilot and rollback

Record warning frequency, unknown/fetch failures, push latency, stale-base/conflict outcomes, CI reruns and runner minutes without personal data or URLs. Review after representative developer/agent workflows. If noisy or slow, unset `SUPREMEAI_FRESHNESS_BASE_REMOTE` (the checker reports unknown and continues) or revert the hook/checker change. Do not switch to blocking mode or enable a merge queue without owner review, protection audit, `merge_group` workflow parity and end-to-end fail-closed validation.
