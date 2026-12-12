# #2079 — D2 split of `gateway/service/frontend_compat.py`, decision record

**Scope:** 1,336 lines / **102 runtime routes** → eleven domain routers behind a thin facade.
**Acceptance (issue):** the **ordered** `router.routes` snapshot (paths / methods / dependencies /
endpoint identity) must be identical — *not* a hardcoded 99 — and the existing guard tests must be
extended, never weakened.

> Measured first, and the inherited number was wrong again: the file carries **99 `@router`
> decorators + 3 imperative registrations** (`/api/tts/edge`, `/api/tts`, `/api/transcribe` at
> L736-738, all pointing at `frontend_compat_speech` functions). The table is **102**, not 99.
> The acceptance artifact is `/tmp/routes_before.json` (a dump of the pre-split `router.routes`):
> 102 rows of `path / methods / name / endpoint / dependencies / response_model / status_code`.

## Why "one router per domain, registered in domain order" was rejected

The file's domains are **not contiguous**. Measured switches: **17** — admin appears in **three**
separate blocks (L748-834, L988-1074 plus the control-plane block), "misc" in **two**
(L511-742, L1182-1255). Registering one router per domain in domain order therefore **reorders**
the table, which the acceptance forbids. Contiguous-block splitting was rejected too: it yields
18 fragments and forces the facade to know which fragment dominates each registration.

The honest split is **contiguous route runs** (11 of them) — identical to the boundaries the
file already had, which is also why the division is defensible to a reviewer:

| domain module | routes | block(s) in the original |
|---|---:|---|
| `compat/hitl.py` | 6 | L164-173 (bridge helpers) + L186-391 |
| `compat/platform.py` | 4 | L392-414 |
| `compat/chat.py` | 2 | L423-435 |
| `compat/customers.py` | 8 | L439-503 |
| `compat/workspace.py` | 31 | L418-420 + L511-744 |
| `compat/admin_console.py` | 15 | L748-838 |
| `compat/mcp_gateway.py` | 6 | L842-985 |
| `compat/admin_platform.py` | 10 | L988-1081 |
| `compat/control_plane.py` | 5 | L1084-1104 + L1107-1179 |
| `compat/account.py` | 5 | L1182-1233 + L1235-1259 |
| `compat/github.py` | 7 | L1262-1336 |
| `frontend_compat_speech.py` (pre-existing, #1919) | 3 | registration kept at L736-738 |

## The two hard constraints that shaped the design

### 1. FastAPI 0.167 no longer flattens `include_router`

```python
self.routes.append(_IncludedRouter(original_router=router, include_context=…))
```

`include_router()` now appends a **marker object**. The facade would then expose 11 markers, not
102 `APIRoute`s — the ordered table would change and every `router.routes`-based guard would break.
So the facade transplants the route objects directly:

```python
for _domain in (hitl, platform, chat, customers, workspace, admin_console,
                mcp_gateway, admin_platform, control_plane, account, github):
    router.routes.extend(_domain.router.routes)
```

Same objects, same order, no marker layer. `fc.router`, `app.include_router(fc.router)` and
`app.dependency_overrides[fc.require_github_admin]` are untouched for the 8 importers.

### 2. The tests rebind module globals on the facade

Measured monkeypatch surface — `fc._gh` (8×), `fc._verify_admin_token` (5×),
`fc._SUPERADMIN_KEY` (5×), `fc._pending_hitl` (2×), `fc._require_uid`, `fc._get_safety_mode`,
plus reads of `fc._hitl_subscribers`, `fc.router`, `fc.require_github_admin`, `fc.HTTPException`.

Moving code out from under those globals would silently **disarm** the patches (a from-import
freezes the object). Two things keep them live:

* the **facade keeps the spine** — `_SUPERADMIN_KEY`, `_verify_admin_token`, `_extract_bearer`,
  `require_github_admin`, `_gh`, `_GH_TOKEN`/`_GH_REPO`, `_pending_hitl`, `_hitl_subscribers`,
  `_hitl_sse_tickets`, `storage`, `resolve_user_id`, `_user_store_call`, `_require_uid`, `_ok`, `_now`.
  (The B310 `urlopen` therefore stays in the facade, with `_gh`.)
* moved code reads them **at call time** through `compat/seam.py`:

```python
# compat/seam.py — no module-scope import of the facade (no cycle)
_FACADE = __name__.rsplit(".compat", 1)[0] + ".frontend_compat"   # own copy, not a sibling's
class _FacadeProxy:
    def __getattr__(self, name):
        return getattr(sys.modules[_FACADE], name)
fc = _FacadeProxy()
```

`_fc._gh` is exactly the module-global lookup the old code did — the same idiom as
`gateway/service/route_seam.py` and `chat_completion._seam`. `seam.py` resolves **its own** package's
facade, so the `service.*` / `gateway.service.*` dual-tree cannot leak state across copies
(verified: each copy's proxy reads its own facade's dicts). A domain that *defines* a name keeps its
local binding (cohesion): `control_plane` owns `_get_safety_mode`/`_set_safety_mode`; `workspace`
owns `_not_on_this_service`.

**A trap worth recording:** the facade path must be *derived*, never written as a literal.
`_FACADE = "gateway.service.frontend_compat"` is a module-path-shaped string, so
`architecture_gap_guardian` correctly classifies it as a `string` (dynamic-import) edge —
`seam → facade`, which together with the real `facade → seam-less domains` edge produced a
**12-member import-cycle component** (cycle count 15 instead of the intended 14). Deriving it from
`__name__` removes the literal, the string edge, and the cycle: **14 components, none containing a
`compat/*` module** — matching what upstream #2175 just ratcheted the baseline to. CI's PR gate
fails if a touched file sits inside a cycle, so this would have blocked the merge.

## Verification (all measured, not asserted)

| gate | result |
|---|---|
| ordered route table vs pre-split snapshot | **102/102 identical** — order, path, methods, name, dependencies, response_model, status_code, and endpoint **qualname** |
| `endpoint.__module__` | the **only** differing field (99 rows) — the functions genuinely moved; documented, and now what the split guard pins |
| target suite (6 guard files + 4 related) | 162 passed |
| `gateway/tests` + `tests/unit` + 5 root guard files | **2127 passed**, 56 failed / 38 errors — **byte-identical failure set to the pre-change baseline**, zero new |
| guard tests | `test_frontend_compat_split.py` **4 → 13** (golden ordered table, count, homes, name re-exports, no-cycle, seam reads, 2 live-patch proofs) |
| import cycles | 15 → **14 components**, none containing a `compat/*` module (see the literal-path trap below) |
| guards | `run_all_guards.py` **152/152**, incl. `line_budget` (1336 → **361** ratchet), `new_code_budget` (13 files, ≤450L), `import_namespace` (513 files, 1124, unchanged), `architecture_gap_guardian` OK, `bandit_sast` **ratchet clean by relocation classification** (0 ambiguous), `import_contract` 4/4 contracts |
| ruff | CI gate `--select E9,F63,F7,F82` clean; new files carry **no** findings beyond the 12 the original already had |

Guards were proven to **bite**, not just pass: injecting an unproxied `_require_uid` read fails
`test_domains_that_touch_the_surface_import_the_seam_proxy`; swapping two domain registrations
fails `test_ordered_route_table_is_byte_identical_to_the_pre_split_snapshot`.

## Two neighbouring guards had to follow the code (extended, not weakened)

1. `scripts/ci/line_budget_guard.py` — the shrink-only ratchet **requires** the ceiling to follow
   the file down: `1336 → 361`.
2. `tests/test_release_info_ssot.py::test_fake_sha_fallback_eradicated_from_source` — read
   `resolve_commit()` out of the facade; the code now lives in `compat/control_plane.py`. It now
   checks **both** files and asserts the domain module still delegates to the SSOT — a strictly
   stronger assertion than before (the old one would have gone blind after the move).

## Deliberately not done

* No `include_router()` in the facade (see constraint 1) — transplanting keeps object identity.
* The function bodies are **byte-identical** to the original apart from the seam prefix; the
  migration was done by slicing the file, not by retyping it.
* No route, path, status code or response changed; no importer changed.
* `compat/workspace.py` is the one module a reviewer should look at first: 31 routes, 260 lines,
  and it reads five patched globals.
