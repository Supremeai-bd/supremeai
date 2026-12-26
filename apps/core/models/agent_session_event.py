"""Agent session event model — append-only event log-এর DB রূপ।

agent_session.py-এর (AgentSession) পাশের নতুন table: state row-এর বদলে নয়,
তার নিচে event ইতিহাস। UNIQUE(session_id, seq) append-only অখণ্ডতা নিশ্চিত করে;
session_id ইচ্ছে করে FK করা হয়নি — fork-এর slug session (parent::child) রাখতে
এবং event log-কে session row-এর lifecycle থেকে আলাদা রাখতে এই সিদ্ধান্ত
(migration review-এ যাচাই করা দরকার এমন একটা সিদ্ধান্ত হিসেবে PR-এ উল্লেখ থাকবে)।

Migration: infra/migrations-templates/ অনুযায়ী টাইমস্ট্যাম্প নামে Supabase migration বানান।
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

try:
    from core.models.base import Base
except ImportError:  # real repo-র bare-import dao (agent_session.py-তেও একই pattern)
    from models.base import Base


class AgentSessionEvent(Base):
    __tablename__ = "agent_session_events"
    __table_args__ = (
        UniqueConstraint("session_id", "seq", name="uq_agent_session_events_session_seq"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    type: Mapped[str] = mapped_column(String(100), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    parent_turn_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
