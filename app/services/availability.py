from datetime import date
from typing import List, Set
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import MasterSlot, ScheduleInstance, Substitution, Teacher
from app.services.schedule import get_or_create_instances_for_date


async def find_available_candidates_for_slot(
    session: AsyncSession,
    target_date: date,
    period: int,
    requester_id: int,
) -> List[Teacher]:
    """
    Finds faculty who:
    1. Are registered on Telegram (telegram_chat_id is not None).
    2. Are not the requester.
    3. Have NO scheduled master class at that period on that weekday.
    4. Are NOT already covering as an accepted substitute for any class during that period on target_date.
    """
    # 1. Fetch all registered teachers except requester
    teachers_res = await session.execute(
        select(Teacher)
        .where(
            Teacher.telegram_chat_id.isnot(None),
            Teacher.id != requester_id,
        )
    )
    candidates = list(teachers_res.scalars().all())
    if not candidates:
        return []

    # 2. Get all instances for this date
    instances = await get_or_create_instances_for_date(session, target_date)

    # 3. Identify teachers who are busy during this period
    busy_teacher_ids: Set[int] = set()

    for inst in instances:
        slot = inst.master_slot
        if slot.period == period:
            # Check if regular slot is assigned to teacher
            # (unless they have an accepted substitution out, but to be conservative, regular slot means scheduled)
            # Check if this slot was substituted by someone else
            sub_res = [s for s in inst.substitutions if s.status == "accepted"]
            if sub_res:
                # The substitute is busy!
                sub = sub_res[0]
                if sub.substitute_teacher_id:
                    busy_teacher_ids.add(sub.substitute_teacher_id)
            else:
                # The original teacher is busy!
                busy_teacher_ids.add(slot.teacher_id)

    # Filter out busy candidates
    available = [t for t in candidates if t.id not in busy_teacher_ids]
    return available
