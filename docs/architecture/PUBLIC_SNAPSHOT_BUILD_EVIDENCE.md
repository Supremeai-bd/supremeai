# Public candidate build evidence (#2296)

This is local, non-production evidence for Core base `3cdfa444ee0b95af378a085a5149c26fb180b11f`, Public source `adc023083eef9995ef53f21179fac28e4bee5bb7`, and partial candidate commit `683c6a23fcdb3083bfcec9c65d45fc5fbefd2b2b`. The candidate preserves seven Core/Public divergences and four Core-only files, so it is not exact integrated Public tree parity or an approved sync seed.

## Web

In `public-mirror/`, `npm ci --ignore-scripts --no-audit --no-fund --prefer-offline` completed, followed by `npm run build:web` (TypeScript typecheck and Vite build), exit 0. Build warnings included large chunks and an `IMPORT_IS_UNDEFINED` warning concerning the FaceMesh export from a dependency. This warning requires follow-up; build success does not establish that feature works. Install and build used Node 20.20.2; packages reported engine requirements for Node 22 or later, while the repository CI specifies Node 24. Thus this is local evidence, not the matching production CI build. Install lifecycle scripts were disabled deliberately; production-equivalent installation is unverified.

## VS Code extension

In `public-mirror/packages/vscode-extension/`, `npm ci --ignore-scripts --no-audit --no-fund`, `npm run compile`, and `npm test` exited 0. The test output included `Failed to fetch runway status: fetch failed`; passing tests therefore do not prove live MCP connectivity. `npm exec --yes --ignore-scripts --package=@vscode/vsce -- vsce package --no-git-tag-version --out /home/user/snapshot-candidate.vsix` exited 0, producing a 54-file VSIX. That invocation fetched an unpinned VSCE package and ran on Node 20, unlike the Node 24 CI; release provenance and installation in VS Code are not verified.

## Generated Studio contracts

In the integrated partial candidate, `node scripts/generate-contracts.mjs --check` failed: `src/generated/studioContracts.ts` and `src/contracts.ts` drift from the Core-retained `packages/contracts/studio-runtime-spec.json`. Running the same check on the pinned, unmodified Public checkout succeeded. This is an actual integration blocker, consistent with the held spec divergence; do not blindly regenerate or overwrite either side before contract/security owners decide the authoritative version and consumers. A successful web bundle does not imply contract parity.

## Android and Windows

Not built. Android SDK and Android environment variables were not available in the workspace; Windows runner/toolchain was unavailable on the Linux host. Rust and Java executables being present do not constitute a native build. Run both approved platform jobs and retain their real evidence later.

## Safety

No Public write, deploy, database migration, outbound sync, or main push was performed by these tests. The generated VSIX and build output are workspace artifacts, not release artifacts. Owner/security review, exact integrated parity, concurrent-writer review, real CI and native client builds remain outstanding. Rollback: remove local build artifacts; no production change was made.
