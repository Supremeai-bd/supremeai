"""Public facade and compatibility adapter for Knowledge capabilities."""

from __future__ import annotations

from typing import Any

from core.knowledge.contract import KnowledgeRequest


class KnowledgeFacade:
    """The only public application entrypoint for tenant-scoped Knowledge Q&A."""

    def __init__(self, service: Any | None = None) -> None:
        # বাংলা মন্তব্য: service import lazy — knowledge domain import করলেই
        # chromadb/LLM stack লোড হবে না; শুধু আসল ব্যবহারে service তৈরি হবে।
        if service is None:
            from core.services.knowledge_qa import KnowledgeQAService

            service = KnowledgeQAService()
        self._service = service

    async def ask(self, request: KnowledgeRequest) -> dict[str, Any]:
        user = {
            "tenant_id": request.tenant_id,
            "sub": request.actor_id,
            "role": request.role,
        }
        return await self._service.answer(request.question, user, request.limit)


async def ask_legacy(
    question: str, user: dict[str, Any], limit: int = 3, facade: KnowledgeFacade | None = None
) -> dict[str, Any]:
    """Anti-corruption adapter preserving the legacy route response contract."""
    from fastapi import HTTPException, status

    from core.knowledge.contract import KnowledgeContractError, request_from_user

    try:
        request = request_from_user(question, user, limit)
    except KnowledgeContractError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc
    return await (facade or KnowledgeFacade()).ask(request)
