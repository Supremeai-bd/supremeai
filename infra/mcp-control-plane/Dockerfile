# SupremeAI MCP Control Tower — multi-stage Docker build
# Build context: infra/mcp-control-plane/ (this folder — the public repo
# has no root docker-compose.yml; build with:
#   docker build -f infra/mcp-control-plane/Dockerfile infra/mcp-control-plane)
# Runtime: node dist/index.js — Streamable-HTTP MCP server.
# Port: MCP_PORT (default 3771). Health: GET /health -> 200 JSON (see src/index.ts).
# All runtime imports (src/lib/**, src/tools/**, src/policy/**, src/events/**,
# src/remediation/**) compile into dist/ via tsc (tsconfig: rootDir=src, outDir=dist),
# so the runtime image needs only dist/ + production dependencies.
# Test scripts (test_*.ts) live at package root and are excluded by tsconfig — see .dockerignore.
#
# Task 4 fix (2026-09-19): Added Python 3 + uv to the runtime stage so the
# MemorySubAdapter can spawn the Python memory sidecar (backend/memory/mcp_server.py)
# via StdioClientTransport. Without these runtimes the Tower returned ENOENT on every
# memory.* tool call. The backend/ code is BAKED into the image at /app/backend
# (R-05 fix, issue #538 — see the COPY --from=backend stage below) and
# SUPREMEAI_BACKEND_DIR points the adapter at that path.

# ── Stage 1: builder (Node/TypeScript) ────────────────────────────────────────
# INF-16 fix (issue #562): both stages must run the SAME Node major as the
# verification gate — pipeline.yml (unified, #155) `mcp-tower` job pins Node 24.
# (The original monorepo-referenced note pointed at paths that do not exist in
# this repository — corrected with #86.) Testing the build on Node 24
# while shipping node:20-alpine meant Node 22+/24-only APIs (node:sqlite,
# webcrypto additions, RegExp.escape) passed CI but broke at runtime.
FROM node:24-alpine AS builder
WORKDIR /app

# Install the exact dependency tree first (typescript is a devDependency, used here)
COPY package.json package-lock.json ./
RUN npm ci

# Compile TypeScript -> dist/
COPY tsconfig.json ./
COPY src/ ./src/
RUN npm run build

# ── Stage 2: runtime ──────────────────────────────────────────────────────────
FROM node:24-alpine
WORKDIR /app
ENV NODE_ENV=production

# Render injects RENDER_GIT_COMMIT as a build arg for Docker services.
# Bake it into the runtime env so /release can report the running commit SHA.
ARG RENDER_GIT_COMMIT=""
ENV RENDER_GIT_COMMIT=${RENDER_GIT_COMMIT} GIT_COMMIT=${RENDER_GIT_COMMIT}

# ── Python 3 + uv (needed for memory sidecar: backend/memory/mcp_server.py) ──
# python3, pip3, and curl for uv installer. Keep the layer small with --no-cache.
# #2525: pin uv version (was unpinned 'install.sh | sh' — supply-chain risk).
# বাংলা মন্তব্য (#2760): আগে "ভারী Chromium বাদ দিয়ে হালকা Obscura" নীতিতে একমাত্র
# রানার ছিল obscura — কিন্তু লাইভ-প্রমাণ (issue #2760, exit 127) অনুযায়ী obscura এই
# alpine/gcompat পরিবেশে এক্সিকিউট-ই ব্যর্থ হয়, ফলে devtools_* টুলপরিবার সম্পূর্ণ
# অকার্যকর ছিল। runbook-অনুমোদিত রুট-ফিক্স: CDP-capable headless chromium ইমেজে
# বেক করা (alpine প্যাকেজ — নিরাপদ, checksum-যাচাই পাকা রিপো থেকে), এবং
# /usr/local/bin/cdp-chrome symlink বানিয়ে DEVTOOLS_CHROME_PATH সত্য-নির্দেশ।
# obscura বাইনারি এখনো রাখা হলো — cdp.ts candidate-chain-এ fallback হিসেবে
# serve-mode আর্গে চেষ্টা হয়; ভবিষ্যতে obscura CDP-সামঞ্জস্য প্রমাণিত হলে
# এটি আবার primary হতে পারবে।
ARG OBSCURA_VERSION=v0.2.9
# বাংলা মন্তব্য: supply-chain রক্ষা (#2756) — release artifact-এর প্রকৃত sha256 (v0.2.9, 2026-12-26 গণনাকৃত, 75,880,732 bytes);
# #2525 uv pin-এর মতোই artifact-স্তরের integrity নিশ্চিত। ভার্সন বাম্প করলে hash নতুন করে গণনা করে হালনাগাদ করতে হবে —
# ভুল hash হলে নিচের যাচাই fail-closed পথে build থামবে। alpine busybox: CONFIG_SHA256SUM=y + FEATURE_MD5_SHA1_SUM_CHECK=y (v3.21)।
ARG OBSCURA_SHA256=4404ed0ca6f96152a1f57aae2dc3dd41e138da16ac5182d03cdec97a2de28d2f
RUN apk add --no-cache python3 py3-pip curl gcompat chromium \
    && curl -LsSf https://astral.sh/uv/install.sh | env UV_VERSION=0.8.15 sh \
    && ln -sf /root/.local/bin/uv /usr/local/bin/uv \
    && ln -sf /root/.local/bin/uvx /usr/local/bin/uvx \
    && curl -LsSf "https://github.com/h4ckf0r0day/obscura/releases/download/${OBSCURA_VERSION}/obscura-x86_64-linux-stealth.tar.gz" -o /tmp/obscura.tar.gz \
    && echo "${OBSCURA_SHA256}  /tmp/obscura.tar.gz" | sha256sum -c - \
    && tar -xzf /tmp/obscura.tar.gz -C /tmp \
    && mv /tmp/obscura /usr/local/bin/obscura \
    && chmod +x /usr/local/bin/obscura \
    && rm -f /tmp/obscura.tar.gz \
    && ln -sf "$(command -v chromium-browser || command -v chromium)" /usr/local/bin/cdp-chrome \
    && /usr/local/bin/cdp-chrome --version

# বাংলা মন্তব্য (#2760): devtools রানার এখন আসল CDP-capable chromium-কে নির্দেশ করে —
# আগের মান (/usr/local/bin/obscura) ভাঙা ওয়্যারিং ছিল (exit 127 লাইভ-প্রমাণিত)।
ENV DEVTOOLS_CHROME_PATH=/usr/local/bin/cdp-chrome

# Verify Python + uv are accessible
RUN python3 --version && uv --version

COPY --from=builder /app/dist ./dist
COPY sidecars ./sidecars
# Bake the architecture baseline into the image (2026-12-27 audit): the
# Render build context is this directory only, so a copy is committed here
# (freshness enforced by ops/ci/graph_refresh.py --check) and lands at the
# absolute lookup path /app/ops/ops/architecture_gap_baseline.json.
# NOTE: graph.json is NOT baked — the native Render path generates it at
# build time from the full checkout (render.yaml buildCommand →
# ops/ci/graph_refresh.py); a committed copy would go stale between
# deploys and exceeds the agent push-lane object cap. Docker-context
# builds therefore run without codebase_graph_query (pre-existing limit).
COPY architecture_gap_baseline.json ./ops/ops/architecture_gap_baseline.json
COPY package.json package-lock.json ./
RUN npm ci --omit=dev && npm cache clean --force

# ── Bake the backend/ Python source into the image (R-05 fix, issue #538) ────
# The memory sidecar (MemorySubAdapter → StdioClientTransport) spawns
#   uv run --directory /app/backend python memory/mcp_server.py
# and previously relied on a host bind-mount (`./backend:/app/backend:ro` in
# docker-compose.yml), which is empty/missing on any hostless container-only
# deploy (Render, plain `docker run` from a registry pull). Instead, backend/
# now ships INSIDE the image via the named build context `backend`:
#
#   docker compose build mcp                 → wired automatically (compose
#     additional_contexts: backend: ./backend; Compose v2.17+ / BuildKit)
#   docker build --build-context backend=<repo>/backend <ctx>   → plain docker
#
# The whole backend tree (~15 MB source) is copied so imports resolve without
# whack-a-mole; the backend/.dockerignore (colocated with the named context)
# keeps .venv/__pycache__/tests/uploads/data out of the bake. Python deps are
# resolved by uv on first sidecar start (identical to the previous mount-based
# flow), so no dependency tree is duplicated here. Must stay BEFORE the
# `chown -R node:node /app` below: the tower runs as `node` and uv needs to
# create /app/backend/.venv inside this directory.
#
# Issue #759/#798 fix: On Render's plain `docker build` (Docker-based service
# with dockerContext='.' relative to rootDir=infra/mcp-control-plane/),
# the named build context `backend` is NOT available → `COPY --from=backend`
# fails → build_failed in ~18s on every push.
#
# Fix: removed `COPY --from=backend . ./backend/` entirely. The memory sidecar
# (backend/memory/mcp_server.py) is NOT baked into the image — memory.* tools
# will gracefully return "not available" when SUPREMEAI_BACKEND_DIR doesn't
# resolve. The MCP server itself still boots and serves all other 23 tool
# domains (render, github, supabase, infisical, cloudflare, ai, redis, etc.).
#
# docker-compose users: add `COPY --from=backend . ./backend/` back via a
# docker-compose.override.yml if you need memory tools locally. The named
# context `backend` is still declared in docker-compose.yml additional_contexts.
#
# To restore full memory support on Render: apply render.yaml as a blueprint
# (switches env: docker → env: node, which has full repo checkout access).

# For Render native (env: node) this bake is unnecessary but harmless: Render
# checks out the full repo, uv is installed via `pip install uv` in
# buildCommand (render.yaml), and SUPREMEAI_BACKEND_DIR (render.yaml) points
# the adapter at the repo-relative backend path instead.

RUN chown -R node:node /app

USER node

EXPOSE 3771

# busybox wget ships with alpine; /health returns HTTP 200 (src/index.ts)
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD wget -qO- http://127.0.0.1:3771/health || exit 1

CMD ["node", "dist/index.js"]

