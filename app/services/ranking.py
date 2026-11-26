from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import List, Tuple
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ScheduleInstance, Substitution, Teacher


@dataclass
class RankedCandidate:
    teacher: Teacher
    score: int
    explanation: str

    @property
    def teacher_id(self) -> int:
        return self.teacher.id

    @property
    def name(self) -> str:
        return self.teacher.name

    @property
    def department(self) -> str:
        return self.teacher.department

    @property
    def chat_id(self) -> int:
        return self.teacher.telegram_chat_id


async def rank_candidates_for_substitution(
    session: AsyncSession,
    candidates: List[Teacher],
    requester: Teacher,
    target_subject: str,
    target_date: date,
) -> List[RankedCandidate]:
    """
    Ranks available faculty deterministically:
    - Subject match: +3
    - Same department: +1
    - Substitutions covered in last 30 days: -1 each
    - Already covering another class on target_date: -2
    Tie-break alphabetically by name.
    """
    if not candidates:
        return []

    ranked: List[RankedCandidate] = []
    thirty_days_ago = datetime.combine(target_date - timedelta(days=30), datetime.min.time(), tzinfo=timezone.utc)

    # Pre-fetch counts for candidates to optimize query count
    candidate_ids = [c.id for c in candidates]

    # Query 30-day covered substitutions
    history_res = await session.execute(
        select(Substitution.substitute_teacher_id, func.count(Substitution.id))
        .where(
            Substitution.substitute_teacher_id.in_(candidate_ids),
            Substitution.status == "accepted",
            Substitution.created_at >= thirty_days_ago,
        )
        .group_by(Substitution.substitute_teacher_id)
    )
    month_counts = dict(history_res.all())

    # Query same-day covered substitutions
    same_day_res = await session.execute(
        select(Substitution.substitute_teacher_id, func.count(Substitution.id))
        .join(ScheduleInstance, Substitution.schedule_instance_id == ScheduleInstance.id)
        .where(
            Substitution.substitute_teacher_id.in_(candidate_ids),
            Substitution.status == "accepted",
            ScheduleInstance.date == target_date,
        )
        .group_by(Substitution.substitute_teacher_id)
    )
    same_day_counts = dict(same_day_res.all())

    target_subj_clean = target_subject.strip().lower()

    for cand in candidates:
        score = 0
        reasons = []

        # 1. Subject match (+3)
        cand_subjs = [s.strip().lower() for s in cand.subjects]
        if any(target_subj_clean == s or target_subj_clean in s for s in cand_subjs):
            score += 3
            reasons.append(f"+3 {target_subject} match")

        # 2. Same department (+1)
        if cand.department == requester.department:
            score += 1
            reasons.append(f"+1 {cand.department} dept")

        # 3. Monthly load (-1 per substitution in last 30 days)
        subs_month = month_counts.get(cand.id, 0)
        if subs_month > 0:
            score -= subs_month
            reasons.append(f"-{subs_month} past subs")

        # 4. Same day load (-2 if already covering earlier that day)
        subs_today = same_day_counts.get(cand.id, 0)
        if subs_today > 0:
            score -= 2
            reasons.append("-2 already covering today")

        reason_str = ", ".join(reasons) if reasons else "neutral load"
        explanation = f"Score {score} ({reason_str})"

        ranked.append(RankedCandidate(
            teacher=cand,
            score=score,
            explanation=explanation,
        ))

    # Deterministic sort: descending by score, ascending by name for tie-break
    ranked.sort(key=lambda rc: (-rc.score, rc.name))
    return ranked
