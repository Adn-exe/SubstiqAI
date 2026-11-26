from datetime import date
from typing import Any, Dict, List, Optional
from app.db.models import Teacher


def format_welcome_message(teacher: Teacher) -> str:
    return (
        f"👋 Welcome, *{teacher.name}*!\n\n"
        f"✅ You are now registered with *SubstiqAI* for the *{teacher.department}* department.\n"
        f"📚 Subjects: {', '.join(teacher.subjects)}\n\n"
        f"You will automatically receive reminders before your upcoming periods.\n\n"
        f"Useful commands:\n"
        f"• /today — View your schedule today\n"
        f"• /tomorrow — View your schedule tomorrow\n"
        f"• /sub — Step-by-step guided substitute request\n"
        f"• /mystatus — View pending substitution requests\n"
        f"• Or just message me in plain English! (e.g., _\"I'm sick tomorrow, can someone cover my period 2?\"_)"
    )


def format_schedule_message(teacher_name: str, target_date: date, schedule_items: List[Dict[str, Any]]) -> str:
    date_str = target_date.strftime("%A, %d %b %Y")
    if not schedule_items:
        return f"📅 *Schedule for {date_str}*\n\n🎉 No classes scheduled for {teacher_name}."

    lines = [f"📅 *Schedule for {date_str}* for *{teacher_name}*:\n"]
    for item in schedule_items:
        p = item["period"]
        st = item["start_time"]
        et = item["end_time"]
        cls = item["class_name"]
        subj = item["subject"]
        if item.get("is_covering"):
            cov = item.get("covering_for_name", "faculty")
            lines.append(f"• *Period {p}* ({st} - {et}): {cls} — {subj} 🔄 *(covering for {cov})*")
        else:
            lines.append(f"• *Period {p}* ({st} - {et}): {cls} — {subj}")

    return "\n".join(lines)


def format_help_message() -> str:
    return (
        "🤖 *SubstiqAI Assistant Commands*\n\n"
        "• /start — Connect your Telegram account with your faculty registration code\n"
        "• /today — View your timetable for today (including covered classes)\n"
        "• /tomorrow — View your timetable for tomorrow\n"
        "• /sub — Guided substitution request prompt\n"
        "• /mystatus — Check the status of your active requests\n"
        "• /help — Show this help message\n\n"
        "💬 *Smart Substitution Coordination:*\n"
        "You can type your request directly, for example:\n"
        "_\"I have a dentist appointment tomorrow, can someone cover my 10am class?\"_\n"
        "_\"Unwell on Friday period 3, please find cover for CSE-3A Maths.\"_"
    )
