"""Read-only HTTP API router for Git-versioned Prompt registry and provenance lookup (ADR-0006)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict

from wings.agent_workflow import PromptRegistry, PromptTemplate


class PromptProvenanceDetail(BaseModel):
    """Immutable read-only view of a Git-versioned PromptTemplate with SHA-256 fingerprint."""

    model_config = ConfigDict(extra="forbid")

    key: str
    name: str
    version: str
    prompt_version: str
    content_sha256: str
    description: str
    source_file: str
    system_prompt: str
    read_only: Literal[True] = True


class PromptListResponse(BaseModel):
    """Read-only listing of all registered Git-versioned PromptTemplates."""

    model_config = ConfigDict(extra="forbid")

    total: int
    read_only: Literal[True] = True
    prompts: list[PromptProvenanceDetail]


def _to_detail(tpl: PromptTemplate) -> PromptProvenanceDetail:
    return PromptProvenanceDetail(
        key=tpl.key,
        name=tpl.name,
        version=tpl.version,
        prompt_version=tpl.prompt_version,
        content_sha256=tpl.content_sha256,
        description=tpl.description,
        source_file=tpl.source_file,
        system_prompt=tpl.system_prompt,
    )


def build_prompts_router(
    *,
    prompt_registry: PromptRegistry,
    verify_token: Callable[[Request], Awaitable[None]],
) -> APIRouter:
    """Create the strictly read-only Prompt provenance router (zero write/hot-reload endpoints)."""
    router = APIRouter(
        prefix="/api/v1/prompts",
        tags=["prompts"],
        dependencies=[Depends(verify_token)],
    )

    @router.get(
        "",
        response_model=PromptListResponse,
        operation_id="listPrompts",
        summary="List all Git-versioned Prompt templates (read-only)",
    )
    async def list_prompts() -> PromptListResponse:
        templates = prompt_registry.list_prompts()
        items = [_to_detail(tpl) for tpl in templates]
        return PromptListResponse(total=len(items), prompts=items)

    @router.get(
        "/{prompt_version}",
        response_model=PromptProvenanceDetail,
        operation_id="getPromptProvenance",
        summary=(
            "Lookup exact Git-versioned Prompt text & fingerprint by prompt_version (read-only)"
        ),
    )
    async def get_prompt_provenance(prompt_version: str) -> PromptProvenanceDetail:
        tpl = prompt_registry.get_by_version(prompt_version)
        if tpl is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Prompt version '{prompt_version}' not found in Git registry",
            )
        return _to_detail(tpl)

    return router
