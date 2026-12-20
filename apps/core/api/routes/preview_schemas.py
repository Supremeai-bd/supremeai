"""Live Preview-এর Pydantic স্কিমা (in/out)।

বাংলা: রাউট-ফাইল হালকা রাখতে ও ভ্যালিডেশন আলাদা টেস্ট করতে স্কিমাগুলো এখানে।
আকার-সীমা (files/bytes) এখানেই — তাই বিল্ড শুরুর আগেই অসম্ভব পেলোড বাদ পড়ে।
"""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator


# ── Schemas ─────────────────────────────────────────────────────────────


class PreviewFileIn(BaseModel):
    path: str = Field(..., max_length=240)
    content: str = Field(default="", max_length=200_000)
    encoding: str = Field(default="utf-8", pattern="^(utf-8|base64)$")


class PreviewBuildIn(BaseModel):
    files: list[PreviewFileIn] = Field(..., min_length=1, max_length=40)
    title: str = Field(default="Live Preview", max_length=120)
    tailwind: bool = True

    @field_validator("files")
    @classmethod
    def _no_duplicate_paths(cls, files: list[PreviewFileIn]) -> list[PreviewFileIn]:
        seen: set[str] = set()
        for f in files:
            key = f.path.strip().lower()
            if key in seen:
                raise ValueError(f"Duplicate file path: {f.path}")
            seen.add(key)
        return files


class ArtifactPreviewIn(BaseModel):
    artifact_id: str = Field(..., min_length=1, max_length=80)
    title: str = Field(default="Artifact Preview", max_length=120)


class PreviewMetaOut(BaseModel):
    preview_id: str
    title: str
    files: list[str]
    external_deps: list[str]
    warnings: list[str]
    bytes: int
    created_at: float
    expires_at: float
    hits: int
    url: str
    studio_url: str
    download_url: str


# ── helpers ─────────────────────────────────────────────────────────────


