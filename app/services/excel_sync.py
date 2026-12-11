from pathlib import Path
from typing import Dict
import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
import pandas as pd
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import MasterSlot, Teacher

DAY_ORDER = {"Mon": 1, "Tue": 2, "Wed": 3, "Thu": 4, "Fri": 5, "Sat": 6}

# Styling palette
_HEADER_FILL = PatternFill("solid", fgColor="312E81")  # Indigo-900
_HEADER_FONT = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
_BODY_FONT = Font(name="Calibri", size=10, color="1E293B")
_BOLD_FONT = Font(name="Calibri", size=10, bold=True, color="0F172A")
_ZEBRA_FILL = PatternFill("solid", fgColor="F8FAFC")
_WHITE_FILL = PatternFill("solid", fgColor="FFFFFF")
_LOCKED_ROW_FILL = PatternFill("solid", fgColor="FFFBEB")  # Amber-50

_CLASS_STYLES: Dict[str, tuple[PatternFill, Font]] = {
    "AIML-III": (PatternFill("solid", fgColor="E0F2FE"), Font(name="Calibri", size=10, bold=True, color="0369A1")),
    "AIML-V": (PatternFill("solid", fgColor="E0E7FF"), Font(name="Calibri", size=10, bold=True, color="4338CA")),
    "AIML-VII": (PatternFill("solid", fgColor="F3E8FF"), Font(name="Calibri", size=10, bold=True, color="7E22CE")),
}
_SUB_TRUE_FILL = PatternFill("solid", fgColor="ECFDF5")
_SUB_TRUE_FONT = Font(name="Calibri", size=10, bold=True, color="047857")
_SUB_FALSE_FILL = PatternFill("solid", fgColor="FEF3C7")
_SUB_FALSE_FONT = Font(name="Calibri", size=10, bold=True, color="92400E")

_THIN_SIDE = Side(style="thin", color="CBD5E1")
_CELL_BORDER = Border(left=_THIN_SIDE, right=_THIN_SIDE, top=_THIN_SIDE, bottom=_THIN_SIDE)

_CENTER_COLS = {
    "teacher_id", "day", "period", "start_time", "end_time",
    "class_name", "subject_code", "room", "slot_type", "is_substitutable",
    "max_subs_per_week", "is_active", "semester", "type", "day_or_date",
}


def style_official_workbook(xlsx_path: Path) -> None:
    """Apply executive styling, color-coded badges, frozen headers, and auto-widths to an .xlsx workbook."""
    wb = openpyxl.load_workbook(xlsx_path)

    for ws in wb.worksheets:
        if ws.max_row < 1 or ws.max_column < 1:
            continue

        headers = [str(ws.cell(1, c).value or "").strip() for c in range(1, ws.max_column + 1)]
        col_idx = {h: i + 1 for i, h in enumerate(headers)}

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        ws.row_dimensions[1].height = 24
        ws.views.sheetView[0].showGridLines = True

        # Header row
        for c in range(1, ws.max_column + 1):
            cell = ws.cell(1, c)
            cell.fill = _HEADER_FILL
            cell.font = _HEADER_FONT
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = _CELL_BORDER

        # Data rows
        is_sub_col = col_idx.get("is_substitutable")
        class_col = col_idx.get("class_name")
        code_col = col_idx.get("subject_code") or col_idx.get("teacher_id")

        for r in range(2, ws.max_row + 1):
            ws.row_dimensions[r].height = 20
            is_locked = False
            if is_sub_col:
                val = str(ws.cell(r, is_sub_col).value or "").strip().lower()
                is_locked = val in ("false", "0", "no")

            base_fill = _LOCKED_ROW_FILL if is_locked else (_ZEBRA_FILL if r % 2 == 0 else _WHITE_FILL)

            for c in range(1, ws.max_column + 1):
                cell = ws.cell(r, c)
                h_name = headers[c - 1]
                cell.fill = base_fill
                cell.font = _BOLD_FONT if c == code_col else _BODY_FONT
                cell.border = _CELL_BORDER
                cell.alignment = Alignment(
                    horizontal="center" if h_name in _CENTER_COLS else "left",
                    vertical="center",
                    wrap_text=False,
                )

            if class_col:
                c_cell = ws.cell(r, class_col)
                c_val = str(c_cell.value or "").strip()
                if c_val in _CLASS_STYLES:
                    c_cell.fill, c_cell.font = _CLASS_STYLES[c_val]

            if is_sub_col:
                s_cell = ws.cell(r, is_sub_col)
                if is_locked:
                    s_cell.fill = _SUB_FALSE_FILL
                    s_cell.font = _SUB_FALSE_FONT
                else:
                    s_cell.fill = _SUB_TRUE_FILL
                    s_cell.font = _SUB_TRUE_FONT

        # Auto-fit column widths
        for c in range(1, ws.max_column + 1):
            max_len = 0
            for r in range(1, ws.max_row + 1):
                val = str(ws.cell(r, c).value or "")
                max_len = max(max_len, len(val))
            ws.column_dimensions[get_column_letter(c)].width = min(max(max_len + 5, 12), 48)

    wb.save(xlsx_path)


async def sync_db_to_excel(session: AsyncSession, xlsx_path: Path) -> None:
    """Persist live DB Teachers and Timetable back to the official Excel workbook and re-style it."""
    preserved_sheets: Dict[str, pd.DataFrame] = {}
    if xlsx_path.exists():
        xl = pd.ExcelFile(xlsx_path)
        for name in ("Metadata", "Subjects", "Breaks_And_Holidays"):
            if name in xl.sheet_names:
                preserved_sheets[name] = xl.parse(name, dtype=str).fillna("")

    t_res = await session.execute(select(Teacher).order_by(Teacher.teacher_code))
    teachers = t_res.scalars().all()
    teachers_rows = [
        {
            "teacher_id": t.teacher_code,
            "name": t.name,
            "department": t.department,
            "subjects": ";".join(t.subjects),
            "role": t.role,
            "max_subs_per_week": 0 if not t.can_substitute else 3,
            "is_active": "true",
        }
        for t in teachers
    ]

    s_res = await session.execute(
        select(MasterSlot).options(selectinload(MasterSlot.teacher))
    )
    slots = sorted(
        s_res.scalars().all(),
        key=lambda s: (s.class_name, DAY_ORDER.get(s.day_of_week, 9), s.period, s.start_time),
    )
    timetable_rows = [
        {
            "teacher_id": s.teacher.teacher_code if s.teacher else "",
            "day": s.day_of_week,
            "period": s.period,
            "start_time": s.start_time,
            "end_time": s.end_time,
            "class_name": s.class_name,
            "subject": s.subject,
            "subject_code": s.subject_code or "",
            "room": s.room or "",
            "slot_type": s.slot_type,
            "is_substitutable": "true" if s.is_substitutable else "false",
        }
        for s in slots
    ]

    with pd.ExcelWriter(xlsx_path, engine="openpyxl") as writer:
        if "Metadata" in preserved_sheets:
            preserved_sheets["Metadata"].to_excel(writer, sheet_name="Metadata", index=False)
        pd.DataFrame(teachers_rows).to_excel(writer, sheet_name="Teachers", index=False)
        if "Subjects" in preserved_sheets:
            preserved_sheets["Subjects"].to_excel(writer, sheet_name="Subjects", index=False)
        pd.DataFrame(timetable_rows).to_excel(writer, sheet_name="Timetable", index=False)
        if "Breaks_And_Holidays" in preserved_sheets:
            preserved_sheets["Breaks_And_Holidays"].to_excel(writer, sheet_name="Breaks_And_Holidays", index=False)

    style_official_workbook(xlsx_path)
