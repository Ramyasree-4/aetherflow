
import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    String,
    DateTime,
    ForeignKey,
    Uuid,
    CheckConstraint
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class ApprovalTask(Base):
    __tablename__ = "approval_tasks"

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected')",
            name="check_approval_status"
        ),
        CheckConstraint(
            "assigned_role IN ('manager', 'administrator')",
            name="check_approval_role"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4
    )

    request_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("requests.id", ondelete="CASCADE"),
        nullable=False,
        index=True
    )

    assigned_role: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="manager"
    )

    status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="pending"
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )
