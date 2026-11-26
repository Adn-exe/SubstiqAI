import logging
import re
from datetime import date, datetime, timedelta
from typing import List, Optional
from langchain_core.messages import SystemMessage, HumanMessage
from langchain_google_genai import ChatGoogleGenerativeAI

from app.config import settings
from app.agent.prompts import (
    DRAFT_MESSAGE_SYSTEM_PROMPT,
    INTENT_PARSER_SYSTEM_PROMPT,
    ParsedIntent,
)

logger = logging.getLogger("substiq.agent.llm")

# Day mapping for deterministic fallback
DAYS_LOWER = {
    "monday": 0, "mon": 0,
    "tuesday": 1, "tue": 1,
    "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3,
    "friday": 4, "fri": 4,
    "saturday": 5, "sat": 5,
    "sunday": 6, "sun": 6,
}


def deterministic_intent_fallback(raw_text: str, current_dt: date) -> ParsedIntent:
    """Robust regex/rule fallback when LLM is unavailable or unconfigured."""
    text = raw_text.lower()

    # 1. Date resolution
    target_date: Optional[date] = None
    if "day after tomorrow" in text or "day after" in text:
        target_date = current_dt + timedelta(days=2)
    elif "tomorrow" in text:
        target_date = current_dt + timedelta(days=1)
    elif "today" in text:
        target_date = current_dt
    else:
        # Check day names (e.g. 'on friday')
        for day_name, target_weekday in DAYS_LOWER.items():
            pattern = rf"\b{day_name}\b"
            if re.search(pattern, text):
                days_ahead = (target_weekday - current_dt.weekday()) % 7
                if days_ahead == 0:
                    days_ahead = 7
                target_date = current_dt + timedelta(days=days_ahead)
                break

    # 2. Period extraction
    periods: List[int] = []

    # Range pattern: period 1 to 3
    range_match = re.search(r"period[s]?\s*([1-6])\s*(?:to|-)\s*([1-6])", text)
    if range_match:
        p_start, p_end = int(range_match.group(1)), int(range_match.group(2))
        if p_start <= p_end:
            periods.extend(list(range(p_start, p_end + 1)))

    # Compound pattern: period 1 and 2, period 4 and 5
    compound_match = re.search(r"period[s]?\s*([1-6])\s*(?:and|&|,)\s*([1-6])", text)
    if compound_match:
        periods.extend([int(compound_match.group(1)), int(compound_match.group(2))])

    # Single periods: period 1, p2
    period_matches = re.findall(r"(?:period|p)\s*([1-6])", text)
    if period_matches:
        periods.extend([int(p) for p in period_matches])

    # Ordinals: 1st period, 2nd period
    ordinal_matches = re.findall(r"([1-6])(?:st|nd|rd|th)\s+period", text)
    if ordinal_matches:
        periods.extend([int(p) for p in ordinal_matches])

    periods = sorted(list(set(periods)))

    # 3. Check for time mentions like 10am, 2pm, 10:00
    time_hint = None
    time_match = re.search(r"\b(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\b", text)
    if time_match and not periods:
        time_hint = time_match.group(1).strip()

    # 4. Reason extraction
    reason = "Personal unavailability"
    reason_patterns = [
        (r"\b(flu)\b", "Flu"),
        (r"\b(fever)\b", "Fever"),
        (r"\b(unwell)\b", "Unwell"),
        (r"\b(sick|migraine|throat)\b", "Sick"),
        (r"\b(emergency|hospital|breakdown)\b", "Emergency"),
        (r"\b(dentist|doctor|appointment|clinic)\b", "Appointment"),
        (r"\b(conference|workshop)\b", "Conference"),
        (r"\b(meeting)\b", "Meeting"),
        (r"\b(travel|out of town|out of station)\b", "Travel"),
        (r"\b(personal|leave|absent)\b", "Personal"),
    ]
    for pattern, canonical in reason_patterns:
        if re.search(pattern, text):
            reason = canonical
            break

    needs_clarification = False
    clarification_question = None

    if not target_date:
        needs_clarification = True
        clarification_question = "Could you please specify which date or day you need substitution for (e.g., today, tomorrow, Friday)?"
    elif not periods and not time_hint:
        needs_clarification = True
        clarification_question = f"Which period(s) would you like covered on {target_date.strftime('%A, %d %b')}?"

    return ParsedIntent(
        target_date=target_date.isoformat() if target_date else None,
        periods=periods,
        start_time_hint=time_hint,
        reason=reason,
        confidence=0.85 if not needs_clarification else 0.5,
        needs_clarification=needs_clarification,
        clarification_question=clarification_question,
    )


async def parse_intent_with_llm(
    raw_message: str,
    current_date: date,
    current_weekday: str,
) -> ParsedIntent:
    """Parses natural language request into structured entities."""
    if not settings.GEMINI_API_KEY:
        logger.info("Using deterministic fallback parser (GEMINI_API_KEY not set).")
        return deterministic_intent_fallback(raw_message, current_date)

    tomorrow_date = current_date + timedelta(days=1)
    system_text = INTENT_PARSER_SYSTEM_PROMPT.format(
        current_date=current_date.isoformat(),
        current_weekday=current_weekday,
        tomorrow_date=tomorrow_date.isoformat(),
    )

    try:
        llm = ChatGoogleGenerativeAI(
            model=settings.GEMINI_MODEL,
            google_api_key=settings.GEMINI_API_KEY,
            temperature=0.0,
            max_retries=2,
        )
        structured_llm = llm.with_structured_output(ParsedIntent)
        result = await structured_llm.ainvoke([
            SystemMessage(content=system_text),
            HumanMessage(content=raw_message),
        ])
        if isinstance(result, ParsedIntent):
            return result
        return ParsedIntent(**result)
    except Exception as e:
        logger.warning(f"Gemini intent parsing failed ({e}). Falling back to deterministic parser.")
        return deterministic_intent_fallback(raw_message, current_date)


async def draft_message_with_llm(
    requester_name: str,
    date_str: str,
    period: int,
    start_time: str,
    end_time: str,
    class_name: str,
    subject: str,
    reason: str,
) -> str:
    """Drafts a polite substitution request message."""
    fallback_text = (
        f"Dear Colleague,\n"
        f"{requester_name} has requested substitution coverage for {class_name} ({subject}) "
        f"on {date_str} during Period {period} ({start_time} - {end_time}) due to {reason}.\n"
        f"Could you please assist by covering this class?"
    )

    if not settings.GEMINI_API_KEY:
        return fallback_text

    system_text = DRAFT_MESSAGE_SYSTEM_PROMPT.format(
        requester_name=requester_name,
        date_str=date_str,
        period=period,
        start_time=start_time,
        end_time=end_time,
        class_name=class_name,
        subject=subject,
        reason=reason,
    )

    try:
        llm = ChatGoogleGenerativeAI(
            model=settings.GEMINI_MODEL,
            google_api_key=settings.GEMINI_API_KEY,
            temperature=0.3,
            max_retries=2,
        )
        response = await llm.ainvoke([
            SystemMessage(content=system_text),
            HumanMessage(content="Please draft the substitution request message."),
        ])
        content = response.content.strip()
        return content if content else fallback_text
    except Exception as e:
        logger.warning(f"Gemini drafting failed ({e}). Using standard draft.")
        return fallback_text
