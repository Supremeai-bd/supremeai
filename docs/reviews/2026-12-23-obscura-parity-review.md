# Obscura SSRF parity review (2026-12-23)

**Scope:** code-level parity audit of our `url_policy.py` SSRF deny-set against
[`h4ckf0r0day/obscura`](https://github.com/h4ckf0r0day/obscura) `crates/obscura-ssrf/src/lib.rs`
(Apache-2.0, headless browser engine we are evaluating as a Chromium alternative).
Run by the arena agent session after the owner asked to "test first" before any
MCP-tower / frontend integration.

**What could NOT run in this sandbox:** the obscura release binary
(`release-assets.githubusercontent.com` is outside the sandbox egress allowlist)
— fetch/CDP eval is handed to the owner as a kit (below). Everything else in
this review was executed locally.

## Findings — gaps in OUR policy (fixed in this change)

Proof: with the pre-audit table every one of these returned **allowed**:

| Disguised target | Why it matters | Status |
| --- | --- | --- |
| `64:ff9b::a9fe:a9fe` (NAT64 → 169.254.169.254) | DNS64/NAT64 networks synthesize this form; metadata in disguise | **fixed** — embedded IPv4 re-checked |
| `64:ff9b::a00:1` (NAT64 → 10.0.0.1) | same, RFC1918 in disguise | **fixed** |
| `2002:a00:1::` (6to4 → 10.0.0.1) | 6to4 embeds IPv4 in bits 16..48 | **fixed** (`addr.sixtofour`) |
| Teredo w/ embedded halves | server **and** client IPv4 both routable | **fixed** (both halves checked) |
| `::10.0.0.1` (IPv4-compatible) | deprecated but still parsed by stacks | **fixed** |
| `192.88.99.1` (6to4 relay anycast, RFC 7526) | special-purpose range | **fixed** — added to V4 table |
| `3fff::1` (documentation, RFC 9637) | obscura blocks it; we did not | **fixed** — added to V6 table |
| `64:ff9b:1::/48` (local-use NAT64, RFC 8215) | obscura blocks outright; we did not | **fixed** — added to V6 table |

Controls that must (and do) stay green: `::ffff:10.0.0.1` blocked, `8.8.8.8`
allowed, **`64:ff9b::808:808` (NAT64 → public 8.8.8.8) allowed** and
`2002:808:808::` (6to4 → public) allowed — the unwrap must not over-block
DNS64 routes to genuinely public targets.

## Where OUR policy is stricter than obscura's (kept)

- Scheme allowlist (http/https only) + blocked scheme list (`file`, `javascript`, …)
- Internal-TLD hostname suffixes (`.local`, `.internal`, `.lan`, `.corp`, …)
- Explicit metadata hostname blocklist (`metadata.google.internal`, …)
- Credentials-in-URL rejection (`http://user:pass@host`)
- Full `192.0.0.0/24` block (obscura carves out `.9`/`.10` PCP anycast)

## Already at parity (verified, no change needed)

- DNS-resolution-time screening: our `browser/security.py::is_safe_url_resolved`
  resolves and screens every A/AAAA record — same class as obscura's
  `SsrfGuardResolver` (rebinding-safe at check time; both still have the
  check→connect TOCTOU window, closed on their side by guarding the transport
  resolver — noted as future work for our transport layer).
- CGNAT `100.64/10`, benchmarking `198.18/15`, metadata `169.254/169.254`,
  multicast, broadcast, documentation v4 — already present.

## Stale-path rot found while testing (also fixed)

1. `tests/test_url_policy_single_source.py` still pointed at pre-#2567 paths
   (`core/url_policy.py`, `browser/Dockerfile`, literal `dockerContext: browser`)
   → the two mirror tests failed on clean main, and the CALL_SITES scans
   (`if not path.is_file(): continue`) had become **vacuous** — they scanned
   nothing. Now `apps/…` paths: the scans actually run again (and found zero
   offenders).
2. `ops/ops/sync_url_policy_mirror.py` `ROOT` still resolved repo-root
   `core/`+`browser/` → the CLI failed on the real layout ("not a regular
   file"); only the tmp-layout unit test exercised `sync()`. Now resolves
   `apps/core`+`apps/browser`; CLI reports `in-sync`.

## Verification (all executed, `.venv` python)

- `tests/test_url_policy_single_source.py` → **36 passed** (was 23 passed +
  2 failed on clean main; +11 new parity/unwrap tests)
- `tests/ops/test_sync_url_policy_mirror.py` → **4 passed**
- `python ops/ops/sync_url_policy_mirror.py` → `in-sync` (rc 0)
- cross-surface SSRF suites (scraper/browser/integration-discovery) →
  **96 passed**
- mirrors byte-identical (`cmp` clean)

## Owner test kit (needs normal internet — binary fetch is blocked in-agent)

```bash
# 1) download + smoke (JS render, no Chromium)
curl -LO https://github.com/h4ckf0r0day/obscura/releases/latest/download/obscura-x86_64-linux.tar.gz
tar xzf obscura-x86_64-linux.tar.gz && ./obscura fetch https://example.com --eval "document.title"

# 2) JS-only page (quotes rendered client-side) — our fetch-proxy fails here
./obscura fetch https://quotes.toscrape.com/js/ --dump text
./obscura fetch https://quotes.toscrape.com/js/ --screenshot /tmp/obscura-js.png

# 3) CDP drop-in spike (does OUR agent speak to it?)
export OBSCURA_CDP_TOKEN="$(openssl rand -hex 32)"
./obscura serve --port 9222 &
npx -y puppeteer-core@23 -e '' 2>/dev/null || npm i puppeteer-core@23
node -e "const p=require('puppeteer-core');(async()=>{const b=await p.connect({browserWSEndpoint:'ws://127.0.0.1:9222/devtools/browser',headers:{Authorization:'Bearer '+process.env.OBSCURA_CDP_TOKEN}});const pg=await b.newPage();await pg.goto('https://news.ycombinator.com');console.log('title:',await pg.title());await b.disconnect();})()"

# 4) SSRF fail-closed check (must refuse without the opt-in)
./obscura fetch http://169.254.169.254/latest/meta-data/ ; echo "rc=$? (expect non-zero)"

# 5) our own policy, post-fix (must print BLOCKED for every disguised form)
python3 - <<'EOF'
import sys; sys.path.insert(0, 'apps')
from core.url_policy import ip_is_blocked
for ip in ["64:ff9b::a9fe:a9fe", "2002:a00:1::", "::10.0.0.1", "192.88.99.1", "3fff::1"]:
    assert ip_is_blocked(ip), ip
print("SSRF unwrap: all disguised forms BLOCKED")
EOF
```

Pass criteria for the next step (MCP-tower/frontend integration): steps 1–4
behave as marked AND step 5 passes in-repo. If step 3 title matches Chromium's
output for the same URL, the CDP drop-in spike moves to P1 (see
`docs/architecture/FREE_TIER_INTELLIGENCE_STACK.md` roadmap).
