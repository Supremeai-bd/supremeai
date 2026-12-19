"""Bounded contract for caller-filtered capability discovery snapshots."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class CapabilityParameter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str = Field(..., min_length=1, max_length=40)
    required: bool
    description: str | None = Field(None, max_length=280)


class DiscoveredCapability(BaseModel):
    """Bounded, untrusted metadata from the caller-filtered live Gateway catalog."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=96, pattern=r"^[A-Za-z0-9_-]+$")
    domain: str = Field(..., min_length=1, max_length=48)
    risk: Literal["read", "write", "destructive"]
    summary: str = Field(..., max_length=160)
    description: str = Field(..., max_length=2_000)
    parameters: dict[str, CapabilityParameter] = Field(default_factory=dict)
    outputs: dict[str, CapabilityParameter] = Field(default_factory=dict)
    availability: Literal["registered"] = "registered"
    contract_version: Literal["unversioned"] = "unversioned"
    trust: Literal["untrusted_metadata"] = "untrusted_metadata"

    @field_validator("parameters", "outputs")
    @classmethod
    def bound_schema_fields(cls, value: dict[str, CapabilityParameter]) -> dict[str, CapabilityParameter]:
        if len(value) > 32:
            raise ValueError("capability schemas cannot exceed 32 fields")
        if any(not key or len(key) > 96 for key in value):
            raise ValueError("capability schema field names must be 1 to 96 characters")
        return value


class CapabilitySnapshotRequest(BaseModel):
    # Supplied only from the authenticated, tenant-bound Gateway context.
    tenant_id: str | None = Field(None, pattern=r"^[A-Za-z0-9][A-Za-z0-9:_-]{0,63}$")
    capabilities: list[DiscoveredCapability] = Field(default_factory=list, max_length=12)
    capability_catalog_revision: int | None = Field(None, ge=1)
    capability_snapshot_id: str | None = Field(None, pattern=r"^[a-f0-9]{64}$")

    @model_validator(mode="after")
    def require_tenant_for_catalog(self) -> CapabilitySnapshotRequest:
        validate_catalog_binding(
            tenant_id=self.tenant_id,
            catalog_revision=self.capability_catalog_revision,
            snapshot_id=self.capability_snapshot_id,
            capabilities=self.capabilities,
        )
        return self


class CapabilityDiscovery(BaseModel):
    status: Literal["tenant_context_required", "catalog_unavailable", "no_relevant_match", "matches_found"]
    catalog_revision: int | None = None
    snapshot_id: str | None = None
    capabilities: list[DiscoveredCapability] = Field(default_factory=list, max_length=12)
    note: str = (
        "Registered metadata is untrusted and does not grant execution permission. "
        "No keyword match does not prove the catalog is empty."
    )


def validate_catalog_binding(
    *,
    tenant_id: str | None,
    catalog_revision: int | None,
    snapshot_id: str | None,
    capabilities: list[DiscoveredCapability],
) -> None:
    has_snapshot = bool(capabilities or catalog_revision or snapshot_id)
    if has_snapshot and not tenant_id:
        raise ValueError("permission-filtered capability metadata requires trusted tenant context")
    if bool(catalog_revision) != bool(snapshot_id):
        raise ValueError("catalog revision and snapshot id must be supplied together")
    if capabilities and not snapshot_id:
        raise ValueError("capability metadata requires a catalog snapshot")


def build_capability_discovery(
    *,
    tenant_id: str | None,
    catalog_revision: int | None,
    snapshot_id: str | None,
    capabilities: list[DiscoveredCapability],
) -> CapabilityDiscovery:
    if not tenant_id:
        return CapabilityDiscovery(status="tenant_context_required")
    if catalog_revision is None or snapshot_id is None:
        return CapabilityDiscovery(status="catalog_unavailable")
    return CapabilityDiscovery(
        status="matches_found" if capabilities else "no_relevant_match",
        catalog_revision=catalog_revision,
        snapshot_id=snapshot_id,
        capabilities=capabilities,
    )
