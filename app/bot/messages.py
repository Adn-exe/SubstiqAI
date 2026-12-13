from datetime import date
from typing import Any, Dict, List, Optional
from app.db.models import Teacher


def format_commands_overview() -> str:
    return (
        "📌 *Quick Commands*\n\n"
        "• /nextclass — Next class & countdown\n"
        "• /today — Today's timetable\n"
        "• /tomorrow — Tomorrow's timetable\n"
        "• /free — Free periods today\n"
        "• /mycovers — Confirmed substitutions\n"
        "• /mystatus — Recent request statuses\n"
        "• /cancel — Cancel an active request\n"
        "/recovery - Save a password to change Telegram accounts\n"
        "• /help — Commands & examples\n\n"
        "💬 *Or message me in plain English:*\n"
        "• _\"I'm sick tomorrow period 2\"_\n"
        "• _\"Need cover on Friday for period 1\"_\n"
        "• _\"When is my next class?\"_"
    )


def format_welcome_message(teacher: Teacher) -> str:
    return (
        f"👋 Welcome, *{teacher.name}*!\n\n"
        f"✅ Connected to *SubstiqAI* ({teacher.department})\n"
        f"📚 {', '.join(teacher.subjects)}\n\n"
        f"{format_commands_overview()}"
    )


def format_schedule_message(
    teacher_name: str,
    target_date: date,
    schedule_items: List[Dict[str, Any]],
    current_hhmm: Optional[str] = None,
    relieved_items: Optional[List[Dict[str, Any]]] = None,
) -> str:
    date_str = target_date.strftime("%A, %d %b %Y")
    relieved_items = relieved_items or []
    if not schedule_items and not relieved_items:
        return f"📅 *{date_str}*\n👤 *{teacher_name}*\n\n🎉 No classes scheduled."

    count_label = f"{len(schedule_items)} class" if len(schedule_items) == 1 else f"{len(schedule_items)} classes"
    lines = [f"📅 *{date_str}*", f"👤 *{teacher_name}* • {count_label}\n"]

    next_marked = False
    for item in schedule_items:
        p = item["period"]
        st = item["start_time"]
        et = item["end_time"]
        cls = item["class_name"]
        subj = item["subject"]
        code = f" (`{item['subject_code']}`)" if item.get("subject_code") else ""
        room = f" • Room {item['room']}" if item.get("room") else ""

        prefix = "•"
        if current_hhmm:
            if et <= current_hhmm:
                prefix = "✓"
            elif st <= current_hhmm < et:
                prefix = "▶"
                next_marked = True
            elif not next_marked and st > current_hhmm:
                prefix = "▶"
                next_marked = True

        block = [
            f"{prefix} *Period {p}*  `{st} – {et}`",
            f"   *{subj}*{code}",
            f"   {cls}{room}",
        ]
        if item.get("is_covering"):
            cov = item.get("covering_for_name", "faculty")
            block.append(f"   🔄 _Covering for {cov}_")

        lines.append("\n".join(block) + "\n")

    if relieved_items:
        lines.append("↪ *Covered by Substitute*")
        for r in relieved_items:
            lines.append(
                f"• *Period {r['period']}*  `{r['start_time']} – {r['end_time']}`\n"
                f"   {r['subject']} • {r['class_name']}\n"
                f"   _Covered by {r['covered_by_name']}_\n"
            )

    return "\n".join(lines).strip()


def format_next_class_message(teacher_name: str, info: Dict[str, Any]) -> str:
    curr = info.get("current_class")
    nxt = info.get("next_class")
    next_date: Optional[date] = info.get("next_date")
    is_today: bool = bool(info.get("is_today"))
    mins: Optional[int] = info.get("minutes_until")

    lines = ["⏱ *Next Class*", f"👤 *{teacher_name}*"]

    if curr:
        curr_room = f" • Room {curr['room']}" if curr.get("room") else ""
        curr_code = f" (`{curr['subject_code']}`)" if curr.get("subject_code") else ""
        cov = f"\n   🔄 _Covering for {curr['covering_for_name']}_" if curr.get("is_covering") else ""
        lines.append(
            f"\n▶ *In Progress Now*\n"
            f"   *Period {curr['period']}*  `{curr['start_time']} – {curr['end_time']}`\n"
            f"   *{curr['subject']}*{curr_code}\n"
            f"   {curr['class_name']}{curr_room}{cov}"
        )

    if nxt and next_date:
        when_label = f"in *{mins} min*" if (is_today and mins is not None) else f"*{next_date.strftime('%A, %d %b')}*"
        nxt_room = f" • Room {nxt['room']}" if nxt.get("room") else ""
        nxt_code = f" (`{nxt['subject_code']}`)" if nxt.get("subject_code") else ""
        cov = f"\n   🔄 _Covering for {nxt['covering_for_name']}_" if nxt.get("is_covering") else ""
        lines.append(
            f"\n⏭ *Up Next — {when_label}*\n"
            f"   *Period {nxt['period']}*  `{nxt['start_time']} – {nxt['end_time']}`\n"
            f"   *{nxt['subject']}*{nxt_code}\n"
            f"   {nxt['class_name']}{nxt_room}{cov}"
        )
    elif not curr:
        lines.append("\n🎉 No upcoming classes scheduled over the next 7 days.")
    else:
        lines.append("\n✅ No more classes remaining after your current period today.")

    return "\n".join(lines)


def format_free_periods_message(teacher_name: str, target_date: date, free_periods: List[int]) -> str:
    date_str = target_date.strftime("%A, %d %b %Y")
    if not free_periods:
        return f"🗓 *Free Periods — {date_str}*\n👤 *{teacher_name}*\n\nNo free periods today."
    periods_str = "  ".join(f"`P{p}`" for p in free_periods)
    return (
        f"🗓 *Free Periods — {date_str}*\n"
        f"👤 *{teacher_name}*\n\n"
        f"✅ *{len(free_periods)} Free Period(s):* {periods_str}"
    )


def format_mycovers_message(teacher_name: str, covers: Dict[str, List[Dict[str, Any]]]) -> str:
    covering = covers.get("covering", [])
    covered_by = covers.get("covered_by", [])
    if not covering and not covered_by:
        return f"🔄 *Upcoming Substitutions*\n👤 *{teacher_name}*\n\nℹ️ No upcoming confirmed substitutions."

    lines = ["🔄 *Upcoming Substitutions*", f"👤 *{teacher_name}*"]
    if covering:
        lines.append("\n*You Are Covering*")
        for c in covering:
            d = c["date"].strftime("%a, %d %b")
            lines.append(
                f"• *{d}* • Period {c['period']}  `{c['start_time']} – {c['end_time']}`\n"
                f"   {c['subject']} ({c['class_name']}) — _for {c['original_name']}_\n"
            )
    if covered_by:
        lines.append("\n*Covered For You*")
        for c in covered_by:
            d = c["date"].strftime("%a, %d %b")
            lines.append(
                f"• *{d}* • Period {c['period']}  `{c['start_time']} – {c['end_time']}`\n"
                f"   {c['subject']} ({c['class_name']}) — _by {c['substitute_name']}_\n"
            )
    return "\n".join(lines).strip()


def format_help_message() -> str:
    return f"🤖 *SubstiqAI Assistant*\n\n{format_commands_overview()}"
