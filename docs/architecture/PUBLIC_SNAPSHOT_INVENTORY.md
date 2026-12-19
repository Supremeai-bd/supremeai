# Read-only Public snapshot inventory (#2296)

`scripts/ops/public_snapshot_inventory.py` compares *committed Git trees* from
Core and Public at explicitly supplied revisions. It does not use uncommitted files,
copy a snapshot, modify either repo, resolve collisions or create any PR/deployment.

```sh
python scripts/ops/public_snapshot_inventory.py \
  --core-dir /path/to/supremeai --core-rev <CORE_COMMIT> \
  --public-dir /path/to/supremeai-public --public-rev <PUBLIC_COMMIT> \
  > inventory.json
```

The output pins resolved commit hashes, enumerates Public files and destinations
(`public-mirror/` or `knowledge-inbox/public/`), mode, Git object ID and object size,
identical/divergent/missing comparisons and Core-only projection files. A count of
`public_only` includes both Studio candidate and knowledge files. All dispositions
are `review_required`: this inventory does **not** approve copy or sync. Parent-file
and target-directory conflicts and unsafe Knowledge path/mode/size are flagged.
Invalid Git revisions, unreadable trees and unsupported path encodings fail the run.

**Important limitations:** it does not inspect contents for secrets, validate JSON,
UTF-8 or knowledge schemas, inspect Git LFS payloads, decide owners, verify composed
parity or run builds. Flagged or divergent paths must not be blindly overwritten;
Core-only files must not be silently deleted. A zero exit status means only that the
inventory was generated, not that migration is safe or parity is satisfied.

Run hermetic tests with:

```sh
python -m pytest -q tests/ci/test_public_snapshot_inventory.py
```

The reviewed candidate snapshot, security/knowledge validation, platform builds and
sync/deploy approvals remain separate work under #2296 and #2297.
