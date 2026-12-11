from __future__ import annotations
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from sqlalchemy import select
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
    if settings.DEMO_MODE:
        return datetime(2026, 12, 11, 8, 50, 0, tzinfo=settings.timezone)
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
    existing_slot_ids = {inst.master_slot_id for inst in instances}

    slots_res = await session.execute(
        select(MasterSlot)
        .where(MasterSlot.day_of_week == day_name)
        .order_by(MasterSlot.period, MasterSlot.start_time)
    )
    master_slots = slots_res.scalars().all()

    new_instances = []
    for slot in master_slots:
        if slot.id not in existing_slot_ids:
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

    return instances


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
                "subject_code": slot.subject_code,
                "room": slot.room,
                "is_substitutable": slot.is_substitutable,
                "is_covering": is_covering,
                "covering_for_name": covering_for.name if covering_for else None,
                "status": inst.status,
            })

    schedule_items.sort(key=lambda x: (x["period"], x["start_time"]))
    return schedule_items


async def get_teacher_relieved_slots_for_date(
    session: AsyncSession,
    teacher_id: int,
    target_date: date,
) -> List[Dict[str, Any]]:
    """Returns classes originally assigned to teacher_id that are covered by a substitute."""
    instances = await get_or_create_instances_for_date(session, target_date)
    relieved = []
    for inst in instances:
        slot = inst.master_slot
        if slot.teacher_id != teacher_id:
            continue
        eff_teacher, is_covering, _ = await get_effective_teacher_for_instance(session, inst)
        if is_covering and eff_teacher.id != teacher_id:
            relieved.append({
                "instance_id": inst.id,
                "period": slot.period,
                "start_time": slot.start_time,
                "end_time": slot.end_time,
                "class_name": slot.class_name,
                "subject": slot.subject,
                "covered_by_name": eff_teacher.name,
            })
    relieved.sort(key=lambda x: (x["period"], x["start_time"]))
    return relieved


async def get_next_class_for_teacher(
    session: AsyncSession,
    teacher_id: int,
    now: datetime,
) -> Dict[str, Any]:
    """
    Finds the teacher's currently ongoing class (if any) and next upcoming class.
    If no more classes remain today, searches up to 7 days ahead.
    """
    today = now.date()
    now_hhmm = now.strftime("%H:%M")

    today_items = await get_teacher_schedule_for_date(session, teacher_id, today)
    current_class = None
    for item in today_items:
        if item["start_time"] <= now_hhmm < item["end_time"]:
            current_class = item
        elif item["start_time"] > now_hhmm:
            sh, sm = map(int, item["start_time"].split(":"))
            start_dt = datetime(today.year, today.month, today.day, sh, sm, tzinfo=now.tzinfo)
            minutes_until = max(1, int((start_dt - now).total_seconds() // 60))
            return {
                "current_class": current_class,
                "next_class": item,
                "next_date": today,
                "is_today": True,
                "minutes_until": minutes_until,
            }

    # Search upcoming days (up to 7 days ahead)
    for offset in range(1, 8):
        future_date = today + timedelta(days=offset)
        future_items = await get_teacher_schedule_for_date(session, teacher_id, future_date)
        if future_items:
            return {
                "current_class": current_class,
                "next_class": future_items[0],
                "next_date": future_date,
                "is_today": False,
                "minutes_until": None,
            }

    return {
        "current_class": current_class,
        "next_class": None,
        "next_date": None,
        "is_today": False,
        "minutes_until": None,
    }


async def get_free_periods_for_teacher(
    session: AsyncSession,
    teacher_id: int,
    target_date: date,
) -> List[int]:
    """Returns sorted list of free period numbers for the teacher on target_date."""
    day_name = WEEKDAY_MAP.get(target_date.weekday(), "")
    if day_name not in {"Mon", "Tue", "Wed", "Thu", "Fri", "Sat"}:
        return []
    from sqlalchemy import func
    max_p_res = await session.execute(
        select(func.max(MasterSlot.period)).where(MasterSlot.day_of_week == day_name)
    )
    max_period = max_p_res.scalar_one_or_none() or 7
    items = await get_teacher_schedule_for_date(session, teacher_id, target_date)
    busy_periods = {item["period"] for item in items}
    return [p for p in range(1, max_period + 1) if p not in busy_periods]


async def get_upcoming_covers_for_teacher(
    session: AsyncSession,
    teacher_id: int,
    from_date: date,
) -> Dict[str, List[Dict[str, Any]]]:
    """Returns upcoming accepted substitutions where teacher is covering or covered by someone."""
    res = await session.execute(
        select(Substitution)
        .join(ScheduleInstance, Substitution.schedule_instance_id == ScheduleInstance.id)
        .options(
            selectinload(Substitution.instance).selectinload(ScheduleInstance.master_slot),
            selectinload(Substitution.original_teacher),
            selectinload(Substitution.substitute_teacher),
        )
        .where(
            Substitution.status == "accepted",
            ScheduleInstance.date >= from_date,
            (Substitution.original_teacher_id == teacher_id) | (Substitution.substitute_teacher_id == teacher_id),
        )
        .order_by(ScheduleInstance.date.asc())
    )
    covering: List[Dict[str, Any]] = []
    covered_by: List[Dict[str, Any]] = []
    for sub in res.scalars().all():
        inst = sub.instance
        slot = inst.master_slot
        entry = {
            "date": inst.date,
            "period": slot.period,
            "start_time": slot.start_time,
            "end_time": slot.end_time,
            "class_name": slot.class_name,
            "subject": slot.subject,
            "original_name": sub.original_teacher.name if sub.original_teacher else "Faculty",
            "substitute_name": sub.substitute_teacher.name if sub.substitute_teacher else "Faculty",
        }
        if sub.substitute_teacher_id == teacher_id:
            covering.append(entry)
        elif sub.original_teacher_id == teacher_id:
            covered_by.append(entry)
    return {"covering": covering, "covered_by": covered_by}
