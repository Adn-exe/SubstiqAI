import io
import json
import re
import secrets
from dataclasses import dataclass, field
from datetime import time
from typing import Dict, List, Optional, Set, Tuple
import pandas as pd
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import MasterSlot, Teacher

VALID_DAYS = {"Mon", "Tue", "Wed", "Thu", "Fri", "Sat"}
TIME_PATTERN = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
MAX_TEACHER_ROWS = 500
MAX_TIMETABLE_ROWS = 5000
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _has_formula_prefix(val: str) -> bool:
    return bool(val) and val[0] in FORMULA_PREFIXES


@dataclass
class ImportErrorDetail:
    sheet: str
    row: int
    message: str

    def __str__(self) -> str:
        return f"Sheet '{self.sheet}', row {self.row}: {self.message}"


@dataclass
class ImportResult:
    success: bool
    errors: List[str] = field(default_factory=list)
    teachers_count: int = 0
    slots_count: int = 0


def parse_time_str(val: str) -> Optional[time]:
    if not isinstance(val, str):
        val = str(val).strip()
    else:
        val = val.strip()

    # Sometimes Excel times read as 'HH:MM:SS' or datetime.time
    if isinstance(val, time):
        return val

    # Match HH:MM
    match = TIME_PATTERN.match(val)
    if match:
        h, m = int(match.group(1)), int(match.group(2))
        return time(h, m)

    # If format is H:MM
    parts = val.split(":")
    if len(parts) >= 2:
        try:
            h = int(parts[0])
            m = int(parts[1])
            if 0 <= h <= 23 and 0 <= m <= 59:
                return time(h, m)
        except ValueError:
            pass
    return None


def format_time_str(t: time) -> str:
    return f"{t.hour:02d}:{t.minute:02d}"


def validate_workbook(file_bytes: bytes) -> Tuple[Optional[pd.DataFrame], Optional[pd.DataFrame], List[ImportErrorDetail]]:
    errors: List[ImportErrorDetail] = []

    try:
        excel_file = pd.ExcelFile(io.BytesIO(file_bytes))
    except Exception as e:
        errors.append(ImportErrorDetail(sheet="Workbook", row=0, message=f"Invalid or unreadable Excel file: {e}"))
        return None, None, errors

    sheet_names = excel_file.sheet_names
    if "Teachers" not in sheet_names:
        errors.append(ImportErrorDetail(sheet="Workbook", row=0, message="Missing required sheet 'Teachers'"))
    if "Timetable" not in sheet_names:
        errors.append(ImportErrorDetail(sheet="Workbook", row=0, message="Missing required sheet 'Timetable'"))

    if errors:
        return None, None, errors

    # Load sheets as strings to avoid auto-conversion quirks
    df_teachers = excel_file.parse("Teachers", dtype=str).fillna("")
    df_timetable = excel_file.parse("Timetable", dtype=str).fillna("")

    # Clean column names (strip whitespace)
    df_teachers.columns = [str(c).strip() for c in df_teachers.columns]
    df_timetable.columns = [str(c).strip() for c in df_timetable.columns]

    # Required columns in Teachers
    req_teacher_cols = ["teacher_id", "name", "department", "subjects"]
    for col in req_teacher_cols:
        if col not in df_teachers.columns:
            errors.append(ImportErrorDetail(sheet="Teachers", row=1, message=f"Missing column '{col}'"))

    # Required columns in Timetable
    req_timetable_cols = ["teacher_id", "day", "period", "start_time", "end_time", "class_name", "subject"]
    for col in req_timetable_cols:
        if col not in df_timetable.columns:
            errors.append(ImportErrorDetail(sheet="Timetable", row=1, message=f"Missing column '{col}'"))

    if errors:
        return None, None, errors

    if len(df_teachers) == 0:
        errors.append(ImportErrorDetail(sheet="Teachers", row=1, message="Sheet 'Teachers' contains no data rows"))
    elif len(df_teachers) > MAX_TEACHER_ROWS:
        errors.append(ImportErrorDetail(sheet="Teachers", row=1, message=f"Sheet 'Teachers' exceeds max {MAX_TEACHER_ROWS} rows"))
    if len(df_timetable) == 0:
        errors.append(ImportErrorDetail(sheet="Timetable", row=1, message="Sheet 'Timetable' contains no data rows"))
    elif len(df_timetable) > MAX_TIMETABLE_ROWS:
        errors.append(ImportErrorDetail(sheet="Timetable", row=1, message=f"Sheet 'Timetable' exceeds max {MAX_TIMETABLE_ROWS} rows"))

    if errors:
        return None, None, errors

    # Validate Teachers sheet
    teacher_codes: Set[str] = set()
    for idx, row in df_teachers.iterrows():
        excel_row_num = idx + 2
        t_id = str(row["teacher_id"]).strip()
        t_name = str(row["name"]).strip()
        t_dept = str(row["department"]).strip()
        t_subjects = str(row["subjects"]).strip()

        for field_name, field_val in (("teacher_id", t_id), ("name", t_name), ("department", t_dept), ("subjects", t_subjects)):
            if _has_formula_prefix(field_val):
                errors.append(ImportErrorDetail(sheet="Teachers", row=excel_row_num, message=f"'{field_name}' cannot start with a formula character (=, +, -, @)"))

        if not t_id:
            errors.append(ImportErrorDetail(sheet="Teachers", row=excel_row_num, message="'teacher_id' cannot be blank"))
        elif t_id in teacher_codes:
            errors.append(ImportErrorDetail(sheet="Teachers", row=excel_row_num, message=f"Duplicate teacher_id '{t_id}'"))
        else:
            teacher_codes.add(t_id)

        if not t_name:
            errors.append(ImportErrorDetail(sheet="Teachers", row=excel_row_num, message="'name' cannot be blank"))
        if not t_dept:
            errors.append(ImportErrorDetail(sheet="Teachers", row=excel_row_num, message="'department' cannot be blank"))
        if not t_subjects:
            errors.append(ImportErrorDetail(sheet="Teachers", row=excel_row_num, message="'subjects' cannot be blank (semicolon-separated list expected)"))

    # Validate Timetable sheet & check overlaps
    # Track slots by teacher and day: teacher_id -> day -> list of (period, start_time, end_time, row_num)
    teacher_slots: Dict[str, Dict[str, List[Tuple[int, time, time, int]]]] = {}

    for idx, row in df_timetable.iterrows():
        excel_row_num = idx + 2
        t_id = str(row["teacher_id"]).strip()
        day = str(row["day"]).strip()
        period_str = str(row["period"]).strip()
        start_str = str(row["start_time"]).strip()
        end_str = str(row["end_time"]).strip()
        class_name = str(row["class_name"]).strip()
        subject = str(row["subject"]).strip()

        if not t_id:
            errors.append(ImportErrorDetail(sheet="Timetable", row=excel_row_num, message="'teacher_id' cannot be blank"))
        elif t_id not in teacher_codes:
            errors.append(ImportErrorDetail(sheet="Timetable", row=excel_row_num, message=f"teacher_id '{t_id}' does not exist in 'Teachers' sheet"))

        # Day validation
        if day not in VALID_DAYS:
            errors.append(ImportErrorDetail(sheet="Timetable", row=excel_row_num, message=f"Invalid day '{day}'. Must be one of: {', '.join(sorted(VALID_DAYS))}"))

        # Period validation
        period_val = None
        try:
            period_val = int(period_str)
            if period_val <= 0:
                errors.append(ImportErrorDetail(sheet="Timetable", row=excel_row_num, message=f"Period '{period_str}' must be a positive integer"))
                period_val = None
        except ValueError:
            errors.append(ImportErrorDetail(sheet="Timetable", row=excel_row_num, message=f"Invalid period '{period_str}'. Expected integer"))

        # Start and end time validation
        start_t = parse_time_str(start_str)
        end_t = parse_time_str(end_str)

        if not start_t:
            errors.append(ImportErrorDetail(sheet="Timetable", row=excel_row_num, message=f"Invalid start_time '{start_str}'. Expected HH:MM in 24h format"))
        if not end_t:
            errors.append(ImportErrorDetail(sheet="Timetable", row=excel_row_num, message=f"Invalid end_time '{end_str}'. Expected HH:MM in 24h format"))

        if start_t and end_t:
            if end_t <= start_t:
                errors.append(ImportErrorDetail(sheet="Timetable", row=excel_row_num, message=f"end_time ({format_time_str(end_t)}) must be strictly after start_time ({format_time_str(start_t)})"))

        if not class_name:
            errors.append(ImportErrorDetail(sheet="Timetable", row=excel_row_num, message="'class_name' cannot be blank"))
        elif _has_formula_prefix(class_name):
            errors.append(ImportErrorDetail(sheet="Timetable", row=excel_row_num, message="'class_name' cannot start with a formula character (=, +, -, @)"))
        if not subject:
            errors.append(ImportErrorDetail(sheet="Timetable", row=excel_row_num, message="'subject' cannot be blank"))
        elif _has_formula_prefix(subject):
            errors.append(ImportErrorDetail(sheet="Timetable", row=excel_row_num, message="'subject' cannot start with a formula character (=, +, -, @)"))

        # Check for teacher overlap if valid (skip for non-substitutable coordinator/shared blocks)
        is_sub_raw = str(row["is_substitutable"]).strip().lower() if "is_substitutable" in df_timetable.columns else "true"
        slot_is_substitutable = is_sub_raw not in ("false", "0", "no")

        if t_id and day in VALID_DAYS and period_val and start_t and end_t and end_t > start_t and slot_is_substitutable:
            if t_id not in teacher_slots:
                teacher_slots[t_id] = {}
            if day not in teacher_slots[t_id]:
                teacher_slots[t_id][day] = []

            # Check overlap with existing slots for this teacher on this day
            for ex_period, ex_start, ex_end, ex_row in teacher_slots[t_id][day]:
                if ex_period == period_val:
                    errors.append(
                        ImportErrorDetail(
                            sheet="Timetable",
                            row=excel_row_num,
                            message=f"Duplicate period {period_val} for teacher '{t_id}' on {day} (conflicts with row {ex_row})",
                        )
                    )
                # Overlap in time: start < ex_end and ex_start < end
                if start_t < ex_end and ex_start < end_t:
                    errors.append(
                        ImportErrorDetail(
                            sheet="Timetable",
                            row=excel_row_num,
                            message=(
                                f"Overlapping time slot for teacher '{t_id}' on {day} "
                                f"({format_time_str(start_t)}-{format_time_str(end_t)}) "
                                f"conflicts with row {ex_row} ({format_time_str(ex_start)}-{format_time_str(ex_end)})"
                            ),
                        )
                    )

            teacher_slots[t_id][day].append((period_val, start_t, end_t, excel_row_num))

    return df_teachers, df_timetable, errors


async def import_timetable_excel(session: AsyncSession, file_bytes: bytes) -> ImportResult:
    df_teachers, df_timetable, errors = validate_workbook(file_bytes)
    if errors:
        return ImportResult(
            success=False,
            errors=[str(err) for err in errors],
        )

    assert df_teachers is not None
    assert df_timetable is not None

    # Step 1: Query existing teachers to retain their registration codes and telegram links
    existing_result = await session.execute(select(Teacher))
    existing_teachers = {t.teacher_code: t for t in existing_result.scalars().all()}

    # Step 2: Upsert teachers (retaining registration codes and telegram links)
    code_to_teacher_obj: Dict[str, Teacher] = {}
    for _, row in df_teachers.iterrows():
        t_id = str(row["teacher_id"]).strip()
        name = str(row["name"]).strip()
        dept = str(row["department"]).strip()
        subjects_list = [s.strip() for s in str(row["subjects"]).split(";") if s.strip()]
        role = str(row["role"]).strip() if "role" in df_teachers.columns and str(row["role"]).strip() else "Faculty"
        max_subs_raw = str(row["max_subs_per_week"]).strip() if "max_subs_per_week" in df_teachers.columns else ""
        can_substitute = max_subs_raw != "0"

        if t_id in existing_teachers:
            t = existing_teachers[t_id]
            t.name = name
            t.department = dept
            t.subjects = subjects_list
            t.role = role
            t.can_substitute = can_substitute
            code_to_teacher_obj[t_id] = t
        else:
            reg_code = secrets.token_hex(4).upper()
            t = Teacher(
                teacher_code=t_id,
                name=name,
                department=dept,
                subjects_json=json.dumps(subjects_list),
                registration_code=reg_code,
                role=role,
                can_substitute=can_substitute,
            )
            session.add(t)
            code_to_teacher_obj[t_id] = t

    await session.flush()

    # Step 3: Upsert master slots while preserving historical ScheduleInstances/Substitutions
    from app.db.models import ScheduleInstance

    existing_slots_res = await session.execute(select(MasterSlot))
    existing_slots_map: Dict[Tuple[int, str, int, str], MasterSlot] = {
        (s.teacher_id, s.day_of_week, s.period, s.class_name): s
        for s in existing_slots_res.scalars().all()
    }
    seen_slot_keys: Set[Tuple[int, str, int, str]] = set()

    slots_count = 0
    for _, row in df_timetable.iterrows():
        t_id = str(row["teacher_id"]).strip()
        day = str(row["day"]).strip()
        period = int(str(row["period"]).strip())
        start_t = parse_time_str(str(row["start_time"]).strip())
        end_t = parse_time_str(str(row["end_time"]).strip())
        class_name = str(row["class_name"]).strip()
        subject = str(row["subject"]).strip()
        subject_code = str(row["subject_code"]).strip() if "subject_code" in df_timetable.columns and str(row["subject_code"]).strip() else None
        room = str(row["room"]).strip() if "room" in df_timetable.columns and str(row["room"]).strip() else None
        slot_type = str(row["slot_type"]).strip() if "slot_type" in df_timetable.columns and str(row["slot_type"]).strip() else "Theory"
        is_sub_raw = str(row["is_substitutable"]).strip().lower() if "is_substitutable" in df_timetable.columns else "true"
        is_substitutable = is_sub_raw not in ("false", "0", "no")

        teacher = code_to_teacher_obj[t_id]
        key = (teacher.id, day, period, class_name)
        seen_slot_keys.add(key)

        if key in existing_slots_map:
            slot = existing_slots_map[key]
            slot.start_time = format_time_str(start_t)
            slot.end_time = format_time_str(end_t)
            slot.subject = subject
            slot.subject_code = subject_code
            slot.room = room
            slot.slot_type = slot_type
            slot.is_substitutable = is_substitutable
        else:
            slot = MasterSlot(
                teacher_id=teacher.id,
                day_of_week=day,
                period=period,
                start_time=format_time_str(start_t),
                end_time=format_time_str(end_t),
                class_name=class_name,
                subject=subject,
                subject_code=subject_code,
                room=room,
                slot_type=slot_type,
                is_substitutable=is_substitutable,
            )
            session.add(slot)
        slots_count += 1

    # Remove obsolete slots ONLY if they have no historical schedule instances
    inst_slot_ids_res = await session.execute(select(ScheduleInstance.master_slot_id).distinct())
    referenced_slot_ids = set(inst_slot_ids_res.scalars().all())
    for key, old_slot in existing_slots_map.items():
        if key not in seen_slot_keys and old_slot.id not in referenced_slot_ids:
            await session.delete(old_slot)

    await session.commit()

    return ImportResult(
        success=True,
        teachers_count=len(code_to_teacher_obj),
        slots_count=slots_count,
    )
