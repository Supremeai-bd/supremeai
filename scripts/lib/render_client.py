"""Shared Render API client — DRY Phase 2-C1.

কেন: audit-এ ১৫টি আলাদা hand-rolled Render API client পাওয়া গেছে
(scripts/deploy/*, scripts/ci/*, backend/services) — প্রতিটায় আলাদাভাবে
token lookup + auth header + pagination লেখা; API বদলালে ১৫ জায়গায় ধরতে
হয়। এই module-টাই এখন একক সত্যের উৎস (SSOT):

    from render_client import RenderClient   # scripts/lib on sys.path
    client = RenderClient()
    client.list_deploys(limit=5)             # primary service
    client.trigger_deploy(clear_cache="do_not_clear")
    client.get_service()                     # primary service details

নতুন Render script লেখার আগে এখানে method যোগ করুন — অন্য script কপি
করে auth boilerplate লেখা নিষিদ্ধ (dry-gate philosophy)।

stdlib-only (urllib) — কোনো requests dependency নেই, তাই CI runner-এও
নির্ভরতাহীন। ধাপে ধাপে বাকি script-গুলো এখানে migrate হবে; প্রথম slice-এ
check_render.py, check_render_svc.py, trigger_render_deploy.py করা হয়েছে।
Phase 2-C3 slice: update_render_image, update_render_env2, list_render_services,
create_render_service, check_render_auto_deploy, render_trigger_deploy,
render_build_budget_guard, render_deploy_preflight, deploy_all_services,
verify_render_env — এখন সবাই এই client ব্যবহার করে (backend services পরে)।
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any, Dict, Iterator, List, Optional

RENDER_API_BASE = "https://api.render.com/v1"

# ঐতিহাসিক primary service — সব script এখন এই SSOT ব্যবহার করে (#632)।
# Override: RENDER_SERVICE_ID env var।
DEFAULT_PRIMARY_SERVICE_ID = "srv-dau7c9ek1f9s73almn0g"  # #632: canonical primary (public_endpoints.json / primary-node-5xso)


class RenderApiError(RuntimeError):
    """Render API কল ব্যর্থ (non-2xx) বা credentials অনুপস্থিত।"""

    def __init__(self, message: str, status: int = 0, body: str = ""):
        super().__init__(message)
        self.status = status
        self.body = body


class RenderClient:
    """Single-sourced Render REST client (stdlib-only, fail-fast)."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        service_id: Optional[str] = None,
        api_base: str = RENDER_API_BASE,
    ):
        self.api_key = api_key or os.environ.get("RENDER_API_KEY", "")
        if not self.api_key:
            raise RenderApiError(
                "RENDER_API_KEY is not set (export it or pass api_key=...)"
            )
        self.default_service_id = service_id or os.environ.get(
            "RENDER_SERVICE_ID", DEFAULT_PRIMARY_SERVICE_ID
        )
        self.api_base = api_base.rstrip("/")

    # ── core transport ────────────────────────────────────────────────
    def _request(
        self,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]] = None,
        query: Optional[Dict[str, Any]] = None,
    ) -> Any:
        url = f"{self.api_base}{path}"
        if query:
            from urllib.parse import urlencode

            url += "?" + urlencode({k: v for k, v in query.items() if v is not None})
        req = urllib.request.Request(
            url,
            method=method,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Accept": "application/json",
                **({"Content-Type": "application/json"} if body is not None else {}),
            },
            data=json.dumps(body).encode() if body is not None else None,
        )
        try:
            # A timeout is not optional here: without one, a hung Render API
            # stalls the deploy job until the workflow-level timeout with no
            # indication of which request stalled. Dropped in e24921b92d36
            # alongside the typing rewrite; restored.
            with urllib.request.urlopen(req, timeout=20) as response:  # nosec B310 - urlopen with env/config-owned https URL from repo SSOT (fixed scheme)
                payload = response.read().decode()
            return json.loads(payload) if payload else None
        except urllib.error.HTTPError as exc:  # non-2xx
            detail = exc.read().decode(errors="replace") if exc.fp else ""
            raise RenderApiError(
                f"Render API {method} {path} failed: HTTP {exc.code}",
                status=exc.code,
                body=detail,
            ) from exc
        except urllib.error.URLError as exc:
            raise RenderApiError(f"Render API {method} {path} unreachable: {exc.reason}") from exc

    # ── pagination helper (এক জায়গায় — আগে প্রতিটা script নিজে করত) ──
    def paginate(self, path: str, page_size: int = 20, max_pages: int = 10) -> Iterator[List[Dict[str, Any]]]:
        """Yield per-page lists; Render uses cursor pagination via the last item id."""
        after_id: Optional[str] = None
        for _ in range(max_pages):
            query = {"limit": page_size}
            if after_id:
                query["after"] = after_id
            items = self._request("GET", path, query=query) or []
            yield items
            if len(items) < page_size:
                break
            after_id = (items[-1] or {}).get("id") or (items[-1] or {}).get("deploy", {}).get("id")
            if not after_id:
                break

    # ── domain operations (সবগুলো script এগুলোই করত) ──────────────────
    def list_services(self, name: Optional[str] = None, limit: int = 20) -> List[Dict[str, Any]]:
        return self._request("GET", "/services", query={"name": name, "limit": limit}) or []

    def get_service(self, service_id: Optional[str] = None) -> Dict[str, Any]:
        return self._request("GET", f"/services/{service_id or self.default_service_id}")

    def get_deploy(self, deploy_id: str, service_id: Optional[str] = None) -> Dict[str, Any]:
        """GET /v1/services/{id}/deploys/{deploy_id} — poll a single deploy's state.

        Added for epic #1850 Phase C / issue #1855: the render-deploy-status path
        polls a triggered deploy to a terminal state instead of fire-and-forget.
        """
        return self._request(
            "GET",
            f"/services/{service_id or self.default_service_id}/deploys/{deploy_id}",
        )

    def list_deploys(self, service_id: Optional[str] = None, limit: int = 5) -> List[Dict[str, Any]]:
        return self._request(
            "GET",
            f"/services/{service_id or self.default_service_id}/deploys",
            query={"limit": limit},
        ) or []

    def get_latest_deploy(self, service_id: Optional[str] = None) -> Dict[str, Any]:
        """GET /v1/services/{id}/deploys?limit=1 — most recent deployment record.

        Added for deployment attestation (#4246): the SHA-verification path
        needs the latest deploy's terminal status and commit identity, not a
        fire-and-forget trigger. An empty/missing deploy list is a failure
        signal, not a silent pass — the attestation script refuses
        health-only green.
        """
        deploys = self._request(
            "GET",
            f"/services/{service_id or self.default_service_id}/deploys",
            query={"limit": 1},
        ) or []
        if not deploys:
            raise RenderApiError(
                f"no deploy history for service {service_id or self.default_service_id}",
                status=0,
            )
        return deploys[0]

    def trigger_deploy(
        self,
        service_id: Optional[str] = None,
        clear_cache: str = "do_not_clear",
        commit_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Trigger a deploy, optionally pinned to one exact commit.

        `commit_id` is NOT optional for CI correctness. render_trigger_deploy.py
        runs with REQUIRE_EXPECTED_SHA=1 and calls
        `trigger_deploy(svc_id, commit_id=commit_id)`; the attest step afterwards
        asserts the live deploy's commit equals the run's SHA. Dropping the
        parameter silently broke every deploy:

          commit e24921b92d36 (2026-11-20 12:43) removed it while refactoring
          typing here. The caller then raised TypeError, which the caller's
          `except (OSError, ValueError)` did not catch, so the loop retried 5x
          and returned 1. Every Render deploy job from 12:43 onward failed in
          ~10s with "Process completed with exit code 1" — 12 of 12, on main,
          across five services. It read as flaky infrastructure.

        Rendering the body explicitly keeps the "no pinned commit means deploy
        branch HEAD" behaviour that the old code got from omitting the key.
        """
        body: Dict[str, Any] = {"clearCache": clear_cache}
        if commit_id:
            body["commitId"] = commit_id
        return self._request(
            "POST",
            f"/services/{service_id or self.default_service_id}/deploys",
            body=body,
        )

    # ── Phase 2-C3 operations (remaining scripts migrate onto these) ──
    def request(
        self,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]] = None,
        query: Optional[Dict[str, Any]] = None,
    ) -> Any:
        """Public escape hatch — arbitrary Render API call through the single
        transport. নতুন endpoint-এর জন্য আগে domain method যোগ করার চেষ্টা করুন;
        শুধু তখনই এটা ব্যবহার করুন যখন সেটা এক script-এর একবারের প্রয়োজন।"""
        return self._request(method, path, body=body, query=query)

    def list_owners(self) -> List[Dict[str, Any]]:
        return self._request("GET", "/owners") or []

    def create_service(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self._request("POST", "/services", body=payload)

    def delete_service(self, service_id: str) -> None:
        self._request("DELETE", f"/services/{service_id}")

    def update_service(self, service_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        return self._request("PATCH", f"/services/{service_id}", body=body)

    def get_env_vars(self, service_id: str, limit: int = 100) -> List[Dict[str, Any]]:
        return self._request(
            "GET", f"/services/{service_id}/env-vars", query={"limit": limit}
        ) or []

    def update_env_vars(
        self, service_id: str, env_vars: List[Dict[str, str]]
    ) -> List[Dict[str, Any]]:
        return self._request(
            "PUT", f"/services/{service_id}/env-vars", body=env_vars
        ) or []
