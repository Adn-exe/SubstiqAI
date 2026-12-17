import logging
import re
from datetime import date, timedelta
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

MAX_RAW_MESSAGE_LEN = 500
MAX_REASON_LEN = 120
MAX_DRAFT_LEN = 600

_intent_llm_cache: dict = {}
_draft_llm_cache: dict = {}


def _get_intent_llm():
    key = (settings.GEMINI_MODEL, settings.GEMINI_API_KEY)
    if key not in _intent_llm_cache:
        llm = ChatGoogleGenerativeAI(
            model=settings.GEMINI_MODEL,
            google_api_key=settings.GEMINI_API_KEY,
            temperature=0.0,
            max_retries=1,
            timeout=10.0,
        )
        _intent_llm_cache[key] = llm.with_structured_output(ParsedIntent)
    return _intent_llm_cache[key]


def _get_draft_llm():
    key = (settings.GEMINI_MODEL, settings.GEMINI_API_KEY)
    if key not in _draft_llm_cache:
        _draft_llm_cache[key] = ChatGoogleGenerativeAI(
            model=settings.GEMINI_MODEL,
            google_api_key=settings.GEMINI_API_KEY,
            temperature=0.3,
            max_retries=1,
            max_output_tokens=220,
            timeout=10.0,
        )
    return _draft_llm_cache[key]


def _clean_inline_text(text: str, max_len: int) -> str:
    cleaned = re.sub(r"[\r\n\t]+", " ", str(text or "")).strip()
    return cleaned[:max_len]


def sanitize_parsed_intent(parsed: ParsedIntent, current_date: date) -> ParsedIntent:
    """Validate and bound LLM/fallback ParsedIntent outputs."""
    valid_periods = sorted({int(p) for p in (parsed.periods or []) if isinstance(p, int) and 1 <= p <= 8})
    confidence = max(0.0, min(1.0, float(parsed.confidence or 0.0)))
    reason = _clean_inline_text(parsed.reason or "Personal unavailability", MAX_REASON_LEN) or "Personal unavailability"
    clarification_q = (
        _clean_inline_text(parsed.clarification_question, 250)
        if parsed.clarification_question
        else None
    )

    target_date_str = parsed.target_date
    needs_clarification = bool(parsed.needs_clarification)

    if target_date_str:
        try:
            parsed_dt = date.fromisoformat(str(target_date_str).strip())
            if parsed_dt < current_date:
                target_date_str = None
                needs_clarification = True
                clarification_q = (
                    f"That date appears to be in the past. Which upcoming date (from {current_date.isoformat()} onward) do you need covered?"
                )
            else:
                target_date_str = parsed_dt.isoformat()
        except ValueError:
            target_date_str = None
            needs_clarification = True
            clarification_q = "Could you please specify which date or day you need substitution for (e.g., today, tomorrow, Friday)?"

    if parsed.intent_type != "substitution_request":
        return ParsedIntent(
            intent_type=parsed.intent_type,
            reply_message=_clean_inline_text(parsed.reply_message, 400) if parsed.reply_message else None,
            target_date=target_date_str,
            periods=valid_periods,
            is_full_day=False,
            start_time_hint=None,
            reason=reason,
            confidence=confidence,
            needs_clarification=False,
            clarification_question=None,
        )

    is_full_day = bool(getattr(parsed, "is_full_day", False)) and not valid_periods

    if not target_date_str and not needs_clarification:
        needs_clarification = True
        clarification_q = clarification_q or "Could you please specify which date or day you need substitution for?"

    if target_date_str and not valid_periods and not parsed.start_time_hint and not is_full_day and not needs_clarification:
        needs_clarification = True
        clarification_q = clarification_q or f"Which period(s) would you like covered on {target_date_str}?"

    return ParsedIntent(
        intent_type="substitution_request",
        reply_message=None,
        target_date=target_date_str,
        periods=valid_periods,
        is_full_day=is_full_day,
        start_time_hint=_clean_inline_text(parsed.start_time_hint, 32) if parsed.start_time_hint else None,
        reason=reason,
        confidence=confidence,
        needs_clarification=needs_clarification,
        clarification_question=clarification_q,
    )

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
    text = raw_text.lower().strip()

    # 0. Conversational / non-substitution intent detection
    greeting_pattern = r"^(hi+|hello+|hey+|hlo|yo|good\s*(morning|afternoon|evening)|thanks?|thank\s*you|ok(ay)?|bye|cool|great)[!.,\s]*$"
    if re.match(greeting_pattern, text):
        return ParsedIntent(
            intent_type="greeting",
            reply_message="Hi! I can show your timetable (/today, /tomorrow) or help arrange a substitute when you're unavailable (e.g., \"I'm sick tomorrow period 2\").",
            confidence=0.95,
            needs_clarification=False,
        )

    if re.search(r"\b(who are you|what can you do|how do you work|help)\b", text) and not re.search(r"\b(cover|sub|substitute|sick|leave|absent)\b", text):
        return ParsedIntent(
            intent_type="help_or_chat",
            reply_message="I'm SubstiqAI, your timetable & substitute coordinator. Send /today or /tomorrow to check classes, or tell me which date and period you need covered.",
            confidence=0.9,
            needs_clarification=False,
        )

    if re.search(r"\b(my\s+status|request\s+status|any\s+update)\b", text):
        return ParsedIntent(
            intent_type="status_query",
            confidence=0.9,
            needs_clarification=False,
        )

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

    word_ordinals = {
        "first": 1, "second": 2, "third": 3, "fourth": 4,
        "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8,
    }
    for word, num in word_ordinals.items():
        if re.search(rf"\b{word}\s+(?:period|class|hour|slot)\b", text):
            periods.append(num)

    # Range pattern: period 1 to 3
    range_match = re.search(r"(?:period|class|hour|slot)[s]?\s*([1-8])\s*(?:to|-)\s*([1-8])", text)
    if range_match:
        p_start, p_end = int(range_match.group(1)), int(range_match.group(2))
        if p_start <= p_end:
            periods.extend(list(range(p_start, p_end + 1)))

    # Compound pattern: period 1 and 2, period 4 and 5
    compound_match = re.search(r"(?:period|class|hour|slot)[s]?\s*([1-8])\s*(?:and|&|,)\s*([1-8])", text)
    if compound_match:
        periods.extend([int(compound_match.group(1)), int(compound_match.group(2))])

    # Single periods: period 1, p2, class 3
    period_matches = re.findall(r"(?:period|class|hour|slot|p)\s*([1-8])", text)
    if period_matches:
        periods.extend([int(p) for p in period_matches])

    # Ordinals (including spaced like "3 rd period" or "3rd class"):
    ordinal_matches = re.findall(r"([1-8])\s*(?:st|nd|rd|th)\s+(?:period|class|hour|slot)", text)
    if ordinal_matches:
        periods.extend([int(p) for p in ordinal_matches])

    # Bare ordinal/number when replying to clarification (e.g. "3rd", "3")
    if not periods and re.fullmatch(r"\s*([1-8])\s*(?:st|nd|rd|th)?\s*", text):
        m_bare = re.fullmatch(r"\s*([1-8])\s*(?:st|nd|rd|th)?\s*", text)
        if m_bare:
            periods.append(int(m_bare.group(1)))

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

    # Schedule query (e.g. "what are my classes today?" without substitution words)
    if re.search(r"\b(schedule|timetable|classes|periods\s+do\s+i\s+have)\b", text) and not re.search(r"\b(cover|sub|substitute|sick|unwell|fever|leave|absent|miss|take\s+my)\b", text):
        return ParsedIntent(
            intent_type="schedule_query",
            target_date=(target_date or current_dt).isoformat(),
            confidence=0.9,
            needs_clarification=False,
        )

    # Check for explicit full-day leave phrases when no specific periods were mentioned
    is_full_day = False
    if not periods and not time_hint:
        if re.search(r"\b(full\s*day|all\s*day|whole\s*day|entire\s*day|on\s+leave|taking\s+leave|not\s+coming|won'?t\s+be\s+coming|all\s+(?:my\s+)?classes)\b", text):
            is_full_day = True

    needs_clarification = False
    clarification_question = None

    if not target_date:
        needs_clarification = True
        clarification_question = "Could you please specify which date or day you need substitution for (e.g., today, tomorrow, Friday)?"
    elif not periods and not time_hint and not is_full_day:
        needs_clarification = True
        clarification_question = f"Which period(s) would you like covered on {target_date.strftime('%A, %d %b')}?"

    return ParsedIntent(
        target_date=target_date.isoformat() if target_date else None,
        periods=periods,
        is_full_day=is_full_day,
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
    bounded_message = _clean_inline_text(raw_message, MAX_RAW_MESSAGE_LEN)
    if not settings.GEMINI_API_KEY:
        logger.info("Using deterministic fallback parser (GEMINI_API_KEY not set).")
        return sanitize_parsed_intent(deterministic_intent_fallback(bounded_message, current_date), current_date)

    tomorrow_date = current_date + timedelta(days=1)
    system_text = INTENT_PARSER_SYSTEM_PROMPT.format(
        current_date=current_date.isoformat(),
        current_weekday=current_weekday,
        tomorrow_date=tomorrow_date.isoformat(),
    )

    try:
        structured_llm = _get_intent_llm()
        result = await structured_llm.ainvoke([
            SystemMessage(content=system_text),
            HumanMessage(content=bounded_message),
        ])
        parsed = result if isinstance(result, ParsedIntent) else ParsedIntent(**result)
        return sanitize_parsed_intent(parsed, current_date)
    except Exception as e:
        logger.warning(f"Gemini intent parsing failed ({e}). Falling back to deterministic parser.")
        return sanitize_parsed_intent(deterministic_intent_fallback(bounded_message, current_date), current_date)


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
    safe_reason = _clean_inline_text(reason, MAX_REASON_LEN) or "Personal unavailability"
    safe_requester = _clean_inline_text(requester_name, 100)
    safe_class = _clean_inline_text(class_name, 64)
    safe_subject = _clean_inline_text(subject, 64)

    fallback_text = (
        f"Dear Colleague,\n"
        f"{safe_requester} has requested substitution coverage for {safe_class} ({safe_subject}) "
        f"on {date_str} during Period {period} ({start_time} - {end_time}) due to {safe_reason}.\n"
        f"Could you please assist by covering this class?"
    )

    if not settings.GEMINI_API_KEY:
        return fallback_text

    human_payload = (
        "Please draft the substitution request message using only these fields:\n"
        "<request_data>\n"
        f"Requester: {safe_requester}\n"
        f"Date: {date_str}\n"
        f"Period: Period {period} ({start_time} - {end_time})\n"
        f"Class: {safe_class}\n"
        f"Subject: {safe_subject}\n"
        f"Stated Reason: {safe_reason}\n"
        "</request_data>"
    )

    try:
        llm = _get_draft_llm()
        response = await llm.ainvoke([
            SystemMessage(content=DRAFT_MESSAGE_SYSTEM_PROMPT),
            HumanMessage(content=human_payload),
        ])
        raw_content = response.content
        if isinstance(raw_content, list):
            parts = [
                p.get("text", "") if isinstance(p, dict) else str(p)
                for p in raw_content
            ]
            content = " ".join(parts).strip()
        else:
            content = str(raw_content or "").strip()
        return content[:MAX_DRAFT_LEN] if content else fallback_text
    except Exception as e:
        logger.warning(f"Gemini drafting failed ({e}). Using standard draft.")
        return fallback_text
