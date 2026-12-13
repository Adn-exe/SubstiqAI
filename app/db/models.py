import json
from datetime import date, datetime, timezone
from typing import List, Optional
from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


class Teacher(Base):
    __tablename__ = "teachers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    teacher_code: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    department: Mapped[str] = mapped_column(String(64), nullable=False)
    subjects_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    telegram_chat_id: Mapped[Optional[int]] = mapped_column(BigInteger, unique=True, nullable=True, index=True)
    registration_code: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    recovery_password_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    registered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    role: Mapped[str] = mapped_column(String(64), default="Faculty", nullable=False)
    can_substitute: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    master_slots: Mapped[List["MasterSlot"]] = relationship("MasterSlot", back_populates="teacher", cascade="all, delete-orphan")
    requests: Mapped[List["SubRequest"]] = relationship("SubRequest", back_populates="requester")

    @property
    def subjects(self) -> List[str]:
        try:
            return json.loads(self.subjects_json)
        except Exception:
            return []

    @subjects.setter
    def subjects(self, value: List[str]) -> None:
        self.subjects_json = json.dumps(value)

    @property
    def is_registered(self) -> bool:
        return self.telegram_chat_id is not None


class MasterSlot(Base):
    __tablename__ = "master_slots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    teacher_id: Mapped[int] = mapped_column(Integer, ForeignKey("teachers.id", ondelete="CASCADE"), index=True, nullable=False)
    day_of_week: Mapped[str] = mapped_column(String(10), nullable=False, index=True)  # Mon..Sat
    period: Mapped[int] = mapped_column(Integer, nullable=False)
    start_time: Mapped[str] = mapped_column(String(5), nullable=False)  # HH:MM
    end_time: Mapped[str] = mapped_column(String(5), nullable=False)    # HH:MM
    class_name: Mapped[str] = mapped_column(String(64), nullable=False)
    subject: Mapped[str] = mapped_column(String(64), nullable=False)
    subject_code: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    room: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    slot_type: Mapped[str] = mapped_column(String(32), default="Theory", nullable=False)
    is_substitutable: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    teacher: Mapped["Teacher"] = relationship("Teacher", back_populates="master_slots")
    instances: Mapped[List["ScheduleInstance"]] = relationship("ScheduleInstance", back_populates="master_slot", cascade="all, delete-orphan")


class ScheduleInstance(Base):
    __tablename__ = "schedule_instances"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    master_slot_id: Mapped[int] = mapped_column(Integer, ForeignKey("master_slots.id", ondelete="CASCADE"), index=True, nullable=False)
    date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(32), default="scheduled", nullable=False)  # scheduled / substituted / cancelled

    master_slot: Mapped["MasterSlot"] = relationship("MasterSlot", back_populates="instances")
    substitutions: Mapped[List["Substitution"]] = relationship("Substitution", back_populates="instance", cascade="all, delete-orphan")
    reminder_logs: Mapped[List["ReminderLog"]] = relationship("ReminderLog", back_populates="instance", cascade="all, delete-orphan")


class Substitution(Base):
    __tablename__ = "substitutions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    schedule_instance_id: Mapped[int] = mapped_column(Integer, ForeignKey("schedule_instances.id", ondelete="CASCADE"), index=True, nullable=False)
    original_teacher_id: Mapped[int] = mapped_column(Integer, ForeignKey("teachers.id"), nullable=False)
    substitute_teacher_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("teachers.id"), nullable=True)
    status: Mapped[str] = mapped_column(
        String(32),
        default="pending_approval",
        nullable=False,
        index=True,
    )  # pending_approval / awaiting_candidate / accepted / declined / cancelled / completed / expired
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    instance: Mapped["ScheduleInstance"] = relationship("ScheduleInstance", back_populates="substitutions")
    original_teacher: Mapped["Teacher"] = relationship("Teacher", foreign_keys=[original_teacher_id])
    substitute_teacher: Mapped[Optional["Teacher"]] = relationship("Teacher", foreign_keys=[substitute_teacher_id])


class SubRequest(Base):
    __tablename__ = "sub_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    requester_teacher_id: Mapped[int] = mapped_column(Integer, ForeignKey("teachers.id"), nullable=False)
    raw_message: Mapped[str] = mapped_column(Text, nullable=False)
    parsed_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    thread_id: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    state: Mapped[str] = mapped_column(String(32), default="active", nullable=False)  # active / awaiting_clarification / completed / failed / cancelled / superseded
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    requester: Mapped["Teacher"] = relationship("Teacher", back_populates="requests")


class ReminderLog(Base):
    __tablename__ = "reminder_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    schedule_instance_id: Mapped[int] = mapped_column(Integer, ForeignKey("schedule_instances.id", ondelete="CASCADE"), index=True, nullable=False)
    teacher_id: Mapped[int] = mapped_column(Integer, ForeignKey("teachers.id"), index=True, nullable=False)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    acknowledged: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    follow_up_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    instance: Mapped["ScheduleInstance"] = relationship("ScheduleInstance", back_populates="reminder_logs")
    teacher: Mapped["Teacher"] = relationship("Teacher")
