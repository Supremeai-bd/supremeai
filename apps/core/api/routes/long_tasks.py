"""Long-task HTTP surface (issue #1796 ধাপ ২).

দীর্ঘ (autonomous) টাস্ক চ্যাট-HTTP থেকে সরিয়ে background StateGraph job হিসেবে
চালায় — edge timeout (30–60s) এড়াতে start সাথে সাথেই 202 দেয়; প্রগ্রেস
SSE স্ট্রিমে, ফলাফল status/resume-এ। Auth: sibling-router প্যাটার্ন
(``api.dependencies.get_current_user_token``) — কোনো public write surface নেই।
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from core.api.dependencies import get_current_user_token
from core.runs.graph_job_runner import graph_job_runner

router = APIRouter(prefix="/api/v1/long-tasks", tags=["long-tasks"])


class LongTaskRequest(BaseModel):
    task: str
    task_type: str = "general"


@router.post("", status_code=202)
async def start_long_task(
    body: LongTaskRequest,
    user: dict = Depends(get_current_user_token),
) -> dict:
    """দীর্ঘ টাস্ক background-এ শুরু — সাথে সাথেই run_id (edge-timeout-safe)।"""
    if not body.task.strip():
        raise HTTPException(status_code=422, detail="task must not be empty")
    return await graph_job_runner.start(body.task, body.task_type)


@router.get("/{run_id}")
async def long_task_status(
    run_id: str,
    user: dict = Depends(get_current_user_token),
) -> dict:
    snap = await graph_job_runner.status(run_id)
    if snap.get("status") == "unknown":
        raise HTTPException(status_code=404, detail=f"Unknown long-task run '{run_id}'")
    return snap


@router.get("/{run_id}/events")
async def long_task_events(
    run_id: str,
    user: dict = Depends(get_current_user_token),
) -> StreamingResponse:
    """SSE progress stream (``event: status|result|done``)।"""
    snap = await graph_job_runner.status(run_id)
    if snap.get("status") == "unknown":
        raise HTTPException(status_code=404, detail=f"Unknown long-task run '{run_id}'")
    return StreamingResponse(
        graph_job_runner.stream_events(run_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/{run_id}/resume", status_code=202)
async def resume_long_task(
    run_id: str,
    user: dict = Depends(get_current_user_token),
) -> dict:
    """Durable checkpoint থেকে pending node-এ চালু (restart সহনশীল দীর্ঘ টাস্ক)।"""
    try:
        return await graph_job_runner.resume(run_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
