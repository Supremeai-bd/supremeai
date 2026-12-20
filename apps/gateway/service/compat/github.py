"""GitHub orchestration.

Repository orchestration for the admin console: workflow runs, rerun/cancel/dispatch, open
pull requests, and PR approve/merge. Every route is fail-closed behind require_github_admin
and every GitHub call goes through the facade's _gh.

বাংলা: GitHub অর্কেস্ট্রেশন — সব রুট admin-guard-এ fail-closed, সব কল `_gh` দিয়ে।

7 routes, moved verbatim out of frontend_compat.py (#2079).

Patched globals this module reads, resolved in github.py via the facade at call time:

    _fc._GH_REPO
    _fc._GH_TOKEN
    _fc._gh
    _fc.require_github_admin
"""


from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from .seam import fc as _fc

router = APIRouter()


@router.get("/api/admin/github/runs", dependencies=[Depends(_fc.require_github_admin)])
async def gh_runs():
    status, data = _fc._gh("GET", f"/repos/{_fc._GH_REPO}/actions/runs?per_page=10")
    runs = []
    for r in (data.get("workflow_runs") if isinstance(data, dict) else []) or []:
        runs.append({
            "id": r.get("id"),
            "name": r.get("name"),
            "status": r.get("status"),
            "conclusion": r.get("conclusion"),
            "html_url": r.get("html_url"),
            "created_at": r.get("created_at"),
            "head_branch": r.get("head_branch"),
        })
    return {"runs": runs, "status_code": status, "token_configured": bool(_fc._GH_TOKEN)}


@router.post("/api/admin/github/runs/{run_id}/rerun", dependencies=[Depends(_fc.require_github_admin)])
async def gh_rerun(run_id: str):
    status, data = _fc._gh("POST", f"/repos/{_fc._GH_REPO}/actions/runs/{run_id}/rerun-failed-jobs")
    return {"run_id": run_id, "status_code": status, "result": data}


@router.post("/api/admin/github/runs/{run_id}/cancel", dependencies=[Depends(_fc.require_github_admin)])
async def gh_cancel(run_id: str):
    status, data = _fc._gh("POST", f"/repos/{_fc._GH_REPO}/actions/runs/{run_id}/cancel")
    return {"run_id": run_id, "status_code": status, "result": data}


@router.post("/api/admin/github/workflows/{workflow_id}/dispatch", dependencies=[Depends(_fc.require_github_admin)])
async def gh_dispatch(workflow_id: str, request: Request):
    body = await request.json()
    payload = {"ref": body.get("ref", "main")}
    status, data = _fc._gh("POST", f"/repos/{_fc._GH_REPO}/actions/workflows/{workflow_id}/dispatches", payload)
    return {"workflow_id": workflow_id, "status_code": status, "result": data}


@router.get("/api/admin/github/pulls", dependencies=[Depends(_fc.require_github_admin)])
async def gh_pulls():
    status, data = _fc._gh("GET", f"/repos/{_fc._GH_REPO}/pulls?state=open&per_page=20")
    pulls = []
    if isinstance(data, list):
        for p in data:
            pulls.append({
                "number": p.get("number"),
                "title": p.get("title"),
                "head": p.get("head", {}).get("ref"),
                "base": p.get("base", {}).get("ref"),
                "html_url": p.get("html_url"),
                "user": p.get("user", {}).get("login"),
            })
    return {"pulls": pulls, "status_code": status, "token_configured": bool(_fc._GH_TOKEN)}


@router.post("/api/admin/github/pulls/{pr_number}/approve", dependencies=[Depends(_fc.require_github_admin)])
async def gh_approve(pr_number: str, request: Request):
    body = await request.json() if False else {}
    try:
        body = await request.json()
    except Exception:
        body = {}
    payload = {"event": "APPROVE", "body": body.get("body", "Approved via SupremeAI admin dashboard")}
    status, data = _fc._gh("POST", f"/repos/{_fc._GH_REPO}/pulls/{pr_number}/reviews", payload)
    return {"pr": pr_number, "status_code": status, "result": data}


@router.post("/api/admin/github/pulls/{pr_number}/merge", dependencies=[Depends(_fc.require_github_admin)])
async def gh_merge(pr_number: str, request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    payload = {"merge_method": body.get("merge_method", "squash")}
    status, data = _fc._gh("PUT", f"/repos/{_fc._GH_REPO}/pulls/{pr_number}/merge", payload)
    return {"pr": pr_number, "status_code": status, "result": data}
