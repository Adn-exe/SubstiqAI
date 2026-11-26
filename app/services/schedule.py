from __future__ import annotations
from datetime import date, datetime, time
from typing import Any, Dict, List, Optional, Tuple
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import settings
from app.db.models import MasterSlot, ScheduleInstance, Substitution, Teacher

WEEKDAY_MAP = {
    0: "Mon",
    1: "Tue",
    2: "Wed",
    3: "Thu",
    4: "Fri",
    5: "Sat",
    6: "Sun",
}


def get_current_time() -> datetime:
    """Return simulated or current time in application timezone."""
    if settings.FAKE_NOW:
        try:
            return datetime.fromisoformat(settings.FAKE_NOW).replace(tzinfo=settings.timezone)
        except Exception:
            pass
    return datetime.now(settings.timezone)


async def get_or_create_instances_for_date(
    session: AsyncSession,
    target_date: date,
) -> List[ScheduleInstance]:
    """Lazily materializes schedule instances for the given date if they do not exist."""
    day_name = WEEKDAY_MAP.get(target_date.weekday(), "")
    if day_name not in {"Mon", "Tue", "Wed", "Thu", "Fri", "Sat"}:
        return []

    existing_res = await session.execute(
        select(ScheduleInstance)
        .options(
            selectinload(ScheduleInstance.master_slot).selectinload(MasterSlot.teacher),
            selectinload(ScheduleInstance.substitutions).selectinload(Substitution.substitute_teacher),
            selectinload(ScheduleInstance.substitutions).selectinload(Substitution.original_teacher),
        )
        .where(ScheduleInstance.date == target_date)
    )
    instances = list(existing_res.scalars().all())
    if instances:
        return instances

    slots_res = await session.execute(
        select(MasterSlot)
        .where(MasterSlot.day_of_week == day_name)
        .order_by(MasterSlot.period, MasterSlot.start_time)
    )
    master_slots = slots_res.scalars().all()

    new_instances = []
    for slot in master_slots:
        instance = ScheduleInstance(
            master_slot_id=slot.id,
            date=target_date,
            status="scheduled",
        )
        session.add(instance)
        new_instances.append(instance)

    if new_instances:
        await session.commit()
        reloaded_res = await session.execute(
            select(ScheduleInstance)
            .options(
                selectinload(ScheduleInstance.master_slot).selectinload(MasterSlot.teacher),
                selectinload(ScheduleInstance.substitutions).selectinload(Substitution.substitute_teacher),
                selectinload(ScheduleInstance.substitutions).selectinload(Substitution.original_teacher),
            )
            .where(ScheduleInstance.date == target_date)
        )
        return list(reloaded_res.scalars().all())

    return []


async def get_effective_teacher_for_instance(
    session: AsyncSession,
    instance: ScheduleInstance,
) -> Tuple[Teacher, bool, Optional[Teacher]]:
    """
    Returns (effective_teacher, is_covering, covering_for_teacher).
    Effective teacher = substitute from an accepted substitution if one exists,
    else the master slot's teacher.
    """
    # Safely get master_slot without triggering implicit async lazy-loading
    if "master_slot" in instance.__dict__ and instance.master_slot:
        master_slot = instance.master_slot
    else:
        ms_res = await session.execute(
            select(MasterSlot).options(selectinload(MasterSlot.teacher)).where(MasterSlot.id == instance.master_slot_id)
        )
        master_slot = ms_res.scalar_one()

    # Safely check accepted substitutions
    accepted_sub = None
    if "substitutions" in instance.__dict__ and instance.substitutions:
        for sub in instance.substitutions:
            if sub.status == "accepted" and sub.substitute_teacher_id:
                accepted_sub = sub
                break

    if not accepted_sub:
        sub_res = await session.execute(
            select(Substitution)
            .options(
                selectinload(Substitution.substitute_teacher),
                selectinload(Substitution.original_teacher),
            )
            .where(
                Substitution.schedule_instance_id == instance.id,
                Substitution.status == "accepted",
            )
        )
        accepted_sub = sub_res.scalars().first()

    if accepted_sub and accepted_sub.substitute_teacher:
        return (
            accepted_sub.substitute_teacher,
            True,
            accepted_sub.original_teacher or master_slot.teacher,
        )

    return (
        master_slot.teacher,
        False,
        None,
    )


async def get_teacher_schedule_for_date(
    session: AsyncSession,
    teacher_id: int,
    target_date: date,
) -> List[Dict[str, Any]]:
    """
    Returns list of classes the teacher is effectively teaching on the given date.
    """
    instances = await get_or_create_instances_for_date(session, target_date)
    schedule_items = []

    for inst in instances:
        slot = inst.master_slot
        eff_teacher, is_covering, covering_for = await get_effective_teacher_for_instance(session, inst)

        if eff_teacher.id == teacher_id:
            schedule_items.append({
                "instance_id": inst.id,
                "period": slot.period,
                "start_time": slot.start_time,
                "end_time": slot.end_time,
                "class_name": slot.class_name,
                "subject": slot.subject,
                "is_covering": is_covering,
                "covering_for_name": covering_for.name if covering_for else None,
                "status": inst.status,
            })

    schedule_items.sort(key=lambda x: (x["period"], x["start_time"]))
    return schedule_items
