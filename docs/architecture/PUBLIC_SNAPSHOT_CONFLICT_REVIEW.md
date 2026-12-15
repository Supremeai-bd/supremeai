# Public snapshot: pinned conflict triage (#2296)

Status: **HELD / candidate review**, not owner or security approval. Core `3cdfa444ee0b95af378a085a5149c26fb180b11f`; Public `adc023083eef9995ef53f21179fac28e4bee5bb7`. Comparison is Core `public-mirror/<path>` versus Public `<path>`; refresh it if either revision changes. A Public-only isolated snapshot is an archive, not a decision to replace the existing Core mirror or to sync back to Public.

## Seven divergences

| Path | Observed difference | Proposed disposition / outstanding decision |
|---|---|---|
| `.github/workflows/post-merge-watch.yml` | Public adds reusable release-preflight, credential inputs and alters watch execution, permissions and concurrency. | Keep repo-specific workflow behavior; CI/release owner must evaluate both. Do not wholesale overwrite. |
| `.github/workflows/pr-claim-gate.yml` | Public adds scheduled/manual generated upkeep which can write contents and pull requests. | Treat as privileged repo-specific automation; CI/security owners must review writer races, allowlist and permissions. No auto-enablement. |
| `.github/workflows/unified-pipeline.yml` | Public adds release-preflight and dependencies/conditions for build and release jobs. | CI/release owners must reconcile with Core gates and #2293/#2294; do not copy in a way that weakens gates. |
| `functions/_lib/edge/auth.ts` | Pinned diff changes Bengali comment spelling only. | Candidate for byte-level reconciliation after edge owner confirms; do not infer approval from comment-only diff. |
| `functions/_lib/edge/cors.ts` | Core uses `network-policy.json` and applies preflight security headers; Public has inline policy and lacks that preflight block. | Preserve Core protections pending edge/security review and origin/header parity tests; no blind Public overwrite. |
| `functions/_lib/edge/mcp.ts` | Core removes hardcoded agent-key fallback; Public supplies `federated_bridge_agent`. | Preserve Core behavior pending MCP/security owner review; test routing and authorization before any merge. |
| `packages/contracts/studio-runtime-spec.json` | Core schema version 3.0.0 vs Public 2.5.0; Public contains default agent key; some formatting also differs. | Contract owners must identify canonical source, compatibility and generated consumers; do not choose by version number alone. |

## Four Core-only files

| Path | Proposed disposition / question |
|---|---|
| `public-mirror/functions/_lib/edge/networkPolicyParity.test.ts` | Retain pending edge owner decision; test covers network-policy parity and must not be silently removed. |
| `public-mirror/packages/contracts/network-policy.json` | Retain pending contract/security review; Core mirror CORS imports it. Determine authoritative generator/source and sync direction. |
| `public-mirror/packages/contracts/agent-capability-receipts.json` | Retain pending contract/agent owner review of provenance and consumers. |
| `public-mirror/packages/contracts/pii-policy.json` | Retain pending privacy/security owner review of provenance and consumers. |

These are preliminary path-level observations, not completed full semantic reviews, production parity proof or authorization to delete. Named owners and final decisions remain TBD.

## Isolated snapshot evidence

A local, unexecuted candidate at `/home/user/snapshot-candidate-2296/` contained 1,330 non-knowledge files in `S` and 100 knowledge files in `K`. Re-hashing every extracted file and reconstructing the Git tree after mapping `K` back to `knowledge-share/` yielded `7023f41a4525997570e488c04c53ebb4373586e2`, identical to the pinned Public root tree. This does not prove parity for the existing Core mirror or a future integrated candidate.

All 100 knowledge JSON files passed the Public repository `node scripts/ci/check-knowledge-share.mjs` check on the pinned checkout. This check is limited and does not establish full hygiene, security approval or promotion eligibility. No LFS pointer was detected in the extracted blobs. Four client builds, complete secret/provenance review, conflict resolution, owners and current concurrent-writer review remain outstanding. Do not close #2296 based on this document.

Rollback: revert this documentation; the isolated candidate can be removed without changing either repository. No production configuration, deployment or sync lane is changed here.
