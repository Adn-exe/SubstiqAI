import asyncio
import sys
from pathlib import Path
import pandas as pd

# Add workspace to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings
from app.db.session import async_session, init_db
from app.services.excel_sync import style_official_workbook
from app.services.timetable_import import import_timetable_excel

SEED_DIR = Path(__file__).resolve().parent
OFFICIAL_XLSX_PATH = SEED_DIR / "official_timetable.xlsx"
SAMPLE_XLSX_PATH = OFFICIAL_XLSX_PATH


def generate_official_workbook() -> bytes:
    """Build the official 5-sheet YIT AIML (III, V, VII Semesters, AY 2026-27) timetable workbook."""
    metadata_rows = [
        {"key": "institution", "value": "Yenepoya Institute of Technology"},
        {"key": "location", "value": "NH-13, Thodar, Moodbidri - 574225"},
        {"key": "department", "value": "Artificial Intelligence and Machine Learning (AIML)"},
        {"key": "classes", "value": "AIML-III (LLH-04); AIML-V (LLH-02); AIML-VII (LLH-01)"},
        {"key": "academic_year", "value": "2026-27"},
        {"key": "term", "value": "Odd Semester"},
        {"key": "effective_from", "value": "2026-08-27 (III/V Sem) | 2026-07-20 (VII Sem)"},
        {"key": "class_advisors", "value": "III: Mrs. Ramya A | V: Mr. Uttam Bhise | VII: Mrs. Safmina P.K"},
        {"key": "tea_break", "value": "10:50-11:10"},
        {"key": "lunch_break", "value": "13:00-13:50"},
    ]

    teachers_data = [
        {"teacher_id": "T01", "name": "Mrs. Safmina P.K", "department": "AIML", "subjects": "Software Engineering & Project Management;Project Management with Git;Data Security & Privacy", "role": "Class Advisor (VII) / Mentor", "max_subs_per_week": 3, "is_active": "true"},
        {"teacher_id": "T02", "name": "Mrs. Ramya A", "department": "AIML", "subjects": "Computer Networks;Digital Design & Computer Organization", "role": "Class Advisor (III) / Mentor", "max_subs_per_week": 3, "is_active": "true"},
        {"teacher_id": "T03", "name": "Mr. Uttam Bhise", "department": "AIML", "subjects": "Theory of Computation;Mentoring", "role": "Class Advisor (V) / Mentor", "max_subs_per_week": 3, "is_active": "true"},
        {"teacher_id": "T04", "name": "Mr. Prasanna Kumar", "department": "AIML", "subjects": "Data Visualization Lab;Research Methodology and IPR;Operating Systems", "role": "Faculty", "max_subs_per_week": 3, "is_active": "true"},
        {"teacher_id": "T05", "name": "Mr. Ede Naveen", "department": "AIML", "subjects": "Computer Vision;Community Project (PBL);Mentoring", "role": "Mentor (V)", "max_subs_per_week": 3, "is_active": "true"},
        {"teacher_id": "T06", "name": "Mr. Augustine Felix Joshy", "department": "AIML", "subjects": "Mini Project;Deep Learning & Reinforcement Learning;Major Project Phase-II", "role": "Mentor (VII)", "max_subs_per_week": 3, "is_active": "true"},
        {"teacher_id": "T07", "name": "Ms. Soundarya S. Shetty", "department": "AIML", "subjects": "Environmental Studies and E-waste Management", "role": "Faculty", "max_subs_per_week": 3, "is_active": "true"},
        {"teacher_id": "T08", "name": "Prof. Srinivas", "department": "AIML", "subjects": "National Service Scheme (NSS)", "role": "Faculty", "max_subs_per_week": 2, "is_active": "true"},
        {"teacher_id": "T09", "name": "Prof. Lokesh", "department": "PE", "subjects": "Physical Education (PE) (Sports and Athletics)", "role": "Faculty", "max_subs_per_week": 2, "is_active": "true"},
        {"teacher_id": "T10", "name": "AIML Dept. Coordinator", "department": "AIML", "subjects": "Placement Training;Library", "role": "Coordinator (Non-Substitutable)", "max_subs_per_week": 0, "is_active": "true"},
        {"teacher_id": "T11", "name": "Mrs. Anjana Pai K", "department": "AIML", "subjects": "Probability, Distributions and Statistics;Mathematics for Lateral Entry Students", "role": "Faculty", "max_subs_per_week": 3, "is_active": "true"},
        {"teacher_id": "T12", "name": "Mrs. Greeshma T.R", "department": "AIML", "subjects": "Object oriented Programming with Java", "role": "Faculty", "max_subs_per_week": 3, "is_active": "true"},
        {"teacher_id": "T13", "name": "Mrs. M.P Nisha", "department": "AIML", "subjects": "Data Structures and Applications;Data Structures Laboratory;Mentoring", "role": "Mentor (III)", "max_subs_per_week": 3, "is_active": "true"},
        {"teacher_id": "T14", "name": "Mr. Shuvam Das", "department": "AIML", "subjects": "Machine Learning -II", "role": "Faculty", "max_subs_per_week": 3, "is_active": "true"},
        {"teacher_id": "T15", "name": "Dr. Pooja K Revankar", "department": "AIML", "subjects": "Big Data Analytics", "role": "Faculty", "max_subs_per_week": 3, "is_active": "true"},
        {"teacher_id": "T16", "name": "Dr. Ganesh K", "department": "AIML", "subjects": "Embedded System Applications", "role": "Faculty", "max_subs_per_week": 3, "is_active": "true"},
    ]

    subjects_data = [
        # III Semester
        {"subject_code": "1BCS301", "subject_name": "Probability, Distributions and Statistics", "department": "AIML", "semester": "III", "slot_type": "Theory", "is_substitutable": "true"},
        {"subject_code": "1BCS302", "subject_name": "Object oriented Programming with Java", "department": "AIML", "semester": "III", "slot_type": "Theory", "is_substitutable": "true"},
        {"subject_code": "1BCS303", "subject_name": "Digital Design & Computer Organization", "department": "AIML", "semester": "III", "slot_type": "Theory", "is_substitutable": "true"},
        {"subject_code": "1BCS304", "subject_name": "Operating Systems", "department": "AIML", "semester": "III", "slot_type": "Theory", "is_substitutable": "true"},
        {"subject_code": "1BCS305", "subject_name": "Data Structures and Applications", "department": "AIML", "semester": "III", "slot_type": "Theory", "is_substitutable": "true"},
        {"subject_code": "1BCSL306", "subject_name": "Data Structures Laboratory", "department": "AIML", "semester": "III", "slot_type": "Lab", "is_substitutable": "true"},
        {"subject_code": "1BCSL307A", "subject_name": "Project Management with Git", "department": "AIML", "semester": "III", "slot_type": "Lab", "is_substitutable": "true"},
        {"subject_code": "1BCP308", "subject_name": "Community Project (PBL)", "department": "AIML", "semester": "III", "slot_type": "Project", "is_substitutable": "true"},
        {"subject_code": "1BNS309", "subject_name": "National Service Scheme (NSS)", "department": "AIML", "semester": "III", "slot_type": "Activity", "is_substitutable": "true"},
        {"subject_code": "1BPE309", "subject_name": "Physical Education (PE) (Sports and Athletics)", "department": "PE", "semester": "III", "slot_type": "Activity", "is_substitutable": "true"},
        {"subject_code": "1BMATDIP310", "subject_name": "Mathematics for Lateral Entry Students", "department": "AIML", "semester": "III", "slot_type": "Theory", "is_substitutable": "true"},
        # V Semester
        {"subject_code": "BCS501", "subject_name": "Software Engineering & Project Management", "department": "AIML", "semester": "V", "slot_type": "Theory", "is_substitutable": "true"},
        {"subject_code": "BCS502", "subject_name": "Computer Networks", "department": "AIML", "semester": "V", "slot_type": "Theory", "is_substitutable": "true"},
        {"subject_code": "BCS503", "subject_name": "Theory of Computation", "department": "AIML", "semester": "V", "slot_type": "Theory", "is_substitutable": "true"},
        {"subject_code": "BAIL504", "subject_name": "Data Visualization Lab", "department": "AIML", "semester": "V", "slot_type": "Lab", "is_substitutable": "true"},
        {"subject_code": "BAI515A", "subject_name": "Computer Vision", "department": "AIML", "semester": "V", "slot_type": "Theory", "is_substitutable": "true"},
        {"subject_code": "BAI586", "subject_name": "Mini Project", "department": "AIML", "semester": "V", "slot_type": "Project", "is_substitutable": "true"},
        {"subject_code": "BRMK557", "subject_name": "Research Methodology and IPR", "department": "AIML", "semester": "V", "slot_type": "Theory", "is_substitutable": "true"},
        {"subject_code": "BCS508", "subject_name": "Environmental Studies and E-waste Management", "department": "AIML", "semester": "V", "slot_type": "Theory", "is_substitutable": "true"},
        {"subject_code": "BNSK559", "subject_name": "National Service Scheme (NSS)", "department": "AIML", "semester": "V", "slot_type": "Activity", "is_substitutable": "true"},
        {"subject_code": "BPEK559", "subject_name": "Physical Education (PE) (Sports and Athletics)", "department": "PE", "semester": "V", "slot_type": "Activity", "is_substitutable": "true"},
        # VII Semester
        {"subject_code": "BAI701", "subject_name": "Deep Learning & Reinforcement Learning", "department": "AIML", "semester": "VII", "slot_type": "Theory", "is_substitutable": "true"},
        {"subject_code": "BAI702", "subject_name": "Machine Learning -II", "department": "AIML", "semester": "VII", "slot_type": "Theory", "is_substitutable": "true"},
        {"subject_code": "BAD703", "subject_name": "Data Security & Privacy", "department": "AIML", "semester": "VII", "slot_type": "Theory", "is_substitutable": "true"},
        {"subject_code": "BCS714D", "subject_name": "Big Data Analytics", "department": "AIML", "semester": "VII", "slot_type": "Theory", "is_substitutable": "true"},
        {"subject_code": "BTE755C", "subject_name": "Embedded System Applications", "department": "AIML", "semester": "VII", "slot_type": "Theory", "is_substitutable": "true"},
        {"subject_code": "BAI786", "subject_name": "Major Project Phase-II", "department": "AIML", "semester": "VII", "slot_type": "Project", "is_substitutable": "true"},
        # Shared / Fixed
        {"subject_code": "PLACE", "subject_name": "Placement Training", "department": "AIML", "semester": "All", "slot_type": "Training", "is_substitutable": "false"},
        {"subject_code": "LIB", "subject_name": "Library", "department": "AIML", "semester": "All", "slot_type": "Library", "is_substitutable": "false"},
        {"subject_code": "MENTOR", "subject_name": "Mentoring", "department": "AIML", "semester": "All", "slot_type": "Mentoring", "is_substitutable": "true"},
    ]

    period_times = {
        1: ("09:00", "09:55"),
        2: ("09:55", "10:50"),
        3: ("11:10", "12:05"),
        4: ("12:05", "13:00"),
        5: ("13:50", "14:40"),
        6: ("14:40", "15:30"),
        7: ("15:30", "16:15"),
    }

    subj_lookup = {s["subject_code"]: s for s in subjects_data}

    def slot(class_name: str, day: str, period: int, teacher_id: str, code: str, room: str) -> dict:
        st, et = period_times[period]
        meta = subj_lookup[code]
        return {
            "teacher_id": teacher_id,
            "day": day,
            "period": period,
            "start_time": st,
            "end_time": et,
            "class_name": class_name,
            "subject": meta["subject_name"],
            "subject_code": code,
            "room": room,
            "slot_type": meta["slot_type"],
            "is_substitutable": meta["is_substitutable"],
        }

    timetable_data = [
        # ======================== III SEMESTER (LLH-04) ========================
        # Mon
        slot("AIML-III", "Mon", 1, "T02", "1BCS303", "LLH-04"),
        slot("AIML-III", "Mon", 2, "T13", "1BCS305", "LLH-04"),
        slot("AIML-III", "Mon", 3, "T10", "PLACE", "LLH-04"),
        slot("AIML-III", "Mon", 4, "T10", "PLACE", "LLH-04"),
        slot("AIML-III", "Mon", 5, "T11", "1BCS301", "LLH-04"),
        slot("AIML-III", "Mon", 6, "T12", "1BCS302", "LLH-04"),
        slot("AIML-III", "Mon", 7, "T13", "1BCS305", "LLH-04"),
        # Tue
        slot("AIML-III", "Tue", 1, "T13", "1BCS305", "LLH-04"),
        slot("AIML-III", "Tue", 2, "T12", "1BCS302", "LLH-04"),
        slot("AIML-III", "Tue", 3, "T04", "1BCS304", "LLH-04"),
        slot("AIML-III", "Tue", 4, "T11", "1BCS301", "LLH-04"),
        slot("AIML-III", "Tue", 5, "T13", "1BCSL306", "AIML Lab"),
        slot("AIML-III", "Tue", 6, "T13", "1BCSL306", "AIML Lab"),
        slot("AIML-III", "Tue", 7, "T09", "1BPE309", "Ground"),
        # Wed
        slot("AIML-III", "Wed", 1, "T12", "1BCS302", "LLH-04"),
        slot("AIML-III", "Wed", 2, "T02", "1BCS303", "LLH-04"),
        slot("AIML-III", "Wed", 3, "T10", "PLACE", "LLH-04"),
        slot("AIML-III", "Wed", 4, "T10", "PLACE", "LLH-04"),
        slot("AIML-III", "Wed", 5, "T11", "1BCS301", "LLH-04"),
        slot("AIML-III", "Wed", 6, "T04", "1BCS304", "LLH-04"),
        slot("AIML-III", "Wed", 7, "T08", "1BNS309", "LLH-04"),
        # Thu
        slot("AIML-III", "Thu", 1, "T02", "1BCS303", "LLH-04"),
        slot("AIML-III", "Thu", 2, "T11", "1BCS301", "LLH-04"),
        slot("AIML-III", "Thu", 3, "T01", "1BCSL307A", "AIML Lab"),
        slot("AIML-III", "Thu", 4, "T01", "1BCSL307A", "AIML Lab"),
        slot("AIML-III", "Thu", 5, "T13", "1BCS305", "LLH-04"),
        slot("AIML-III", "Thu", 6, "T12", "1BCS302", "LLH-04"),
        slot("AIML-III", "Thu", 7, "T05", "1BCP308", "LLH-04"),
        # Fri
        slot("AIML-III", "Fri", 1, "T12", "1BCS302", "LLH-04"),
        slot("AIML-III", "Fri", 2, "T04", "1BCS304", "LLH-04"),
        slot("AIML-III", "Fri", 3, "T02", "1BCS303", "LLH-04"),
        slot("AIML-III", "Fri", 4, "T10", "LIB", "Library"),
        slot("AIML-III", "Fri", 5, "T10", "LIB", "Library"),
        slot("AIML-III", "Fri", 6, "T12", "1BCS302", "LLH-04"),
        slot("AIML-III", "Fri", 7, "T12", "1BCS302", "LLH-04"),
        # Sat
        slot("AIML-III", "Sat", 1, "T11", "1BCS301", "LLH-04"),
        slot("AIML-III", "Sat", 2, "T13", "MENTOR", "LLH-04"),
        slot("AIML-III", "Sat", 3, "T04", "1BCS304", "LLH-04"),
        slot("AIML-III", "Sat", 4, "T02", "1BCS303", "LLH-04"),
        slot("AIML-III", "Sat", 5, "T11", "1BMATDIP310", "LLH-04"),
        slot("AIML-III", "Sat", 6, "T05", "1BCP308", "LLH-04"),
        slot("AIML-III", "Sat", 7, "T05", "1BCP308", "LLH-04"),

        # ======================== V SEMESTER (LLH-02) ========================
        # Mon
        slot("AIML-V", "Mon", 1, "T05", "BAI515A", "LLH-02"),
        slot("AIML-V", "Mon", 2, "T04", "BRMK557", "LLH-02"),
        slot("AIML-V", "Mon", 3, "T02", "BCS502", "LLH-02"),
        slot("AIML-V", "Mon", 4, "T03", "BCS503", "LLH-02"),
        slot("AIML-V", "Mon", 5, "T01", "BCS501", "LLH-02"),
        slot("AIML-V", "Mon", 6, "T09", "BPEK559", "Ground"),
        slot("AIML-V", "Mon", 7, "T09", "BPEK559", "Ground"),
        # Tue
        slot("AIML-V", "Tue", 1, "T03", "BCS503", "LLH-02"),
        slot("AIML-V", "Tue", 2, "T05", "BAI515A", "LLH-02"),
        slot("AIML-V", "Tue", 3, "T02", "BCS502", "LLH-02"),
        slot("AIML-V", "Tue", 4, "T02", "BCS502", "LLH-02"),
        slot("AIML-V", "Tue", 5, "T04", "BRMK557", "LLH-02"),
        slot("AIML-V", "Tue", 6, "T02", "BCS502", "LLH-02"),
        slot("AIML-V", "Tue", 7, "T08", "BNSK559", "LLH-02"),
        # Wed
        slot("AIML-V", "Wed", 1, "T05", "BAI515A", "LLH-02"),
        slot("AIML-V", "Wed", 2, "T01", "BCS501", "LLH-02"),
        slot("AIML-V", "Wed", 3, "T10", "PLACE", "LLH-02"),
        slot("AIML-V", "Wed", 4, "T10", "PLACE", "LLH-02"),
        slot("AIML-V", "Wed", 5, "T06", "BAI586", "AIML Lab"),
        slot("AIML-V", "Wed", 6, "T06", "BAI586", "AIML Lab"),
        slot("AIML-V", "Wed", 7, "T10", "LIB", "Library"),
        # Thu
        slot("AIML-V", "Thu", 1, "T01", "BCS501", "LLH-02"),
        slot("AIML-V", "Thu", 2, "T04", "BRMK557", "LLH-02"),
        slot("AIML-V", "Thu", 3, "T02", "BCS502", "LLH-02"),
        slot("AIML-V", "Thu", 4, "T03", "BCS503", "LLH-02"),
        slot("AIML-V", "Thu", 5, "T04", "BAIL504", "AIML Lab"),
        slot("AIML-V", "Thu", 6, "T04", "BAIL504", "AIML Lab"),
        slot("AIML-V", "Thu", 7, "T08", "BNSK559", "LLH-02"),
        # Fri
        slot("AIML-V", "Fri", 1, "T10", "PLACE", "LLH-02"),
        slot("AIML-V", "Fri", 2, "T10", "PLACE", "LLH-02"),
        slot("AIML-V", "Fri", 3, "T03", "BCS503", "LLH-02"),
        slot("AIML-V", "Fri", 4, "T10", "LIB", "Library"),
        slot("AIML-V", "Fri", 5, "T10", "LIB", "Library"),
        slot("AIML-V", "Fri", 6, "T07", "BCS508", "LLH-02"),
        slot("AIML-V", "Fri", 7, "T06", "BAI586", "AIML Lab"),
        # Sat
        slot("AIML-V", "Sat", 1, "T04", "BRMK557", "LLH-02"),
        slot("AIML-V", "Sat", 2, "T02", "BCS502", "LLH-02"),
        slot("AIML-V", "Sat", 3, "T03", "BCS503", "LLH-02"),
        slot("AIML-V", "Sat", 4, "T01", "BCS501", "LLH-02"),
        slot("AIML-V", "Sat", 5, "T05", "BAI515A", "LLH-02"),
        slot("AIML-V", "Sat", 6, "T03", "MENTOR", "LLH-02"),
        slot("AIML-V", "Sat", 7, "T03", "MENTOR", "LLH-02"),

        # ======================== VII SEMESTER (LLH-01) ========================
        # Mon
        slot("AIML-VII", "Mon", 1, "T01", "BAD703", "LLH-01"),
        slot("AIML-VII", "Mon", 2, "T14", "BAI702", "LLH-01"),
        slot("AIML-VII", "Mon", 3, "T15", "BCS714D", "LLH-01"),
        slot("AIML-VII", "Mon", 4, "T16", "BTE755C", "LLH-01"),
        slot("AIML-VII", "Mon", 5, "T06", "BAI701", "LLH-01"),
        slot("AIML-VII", "Mon", 6, "T06", "BAI701", "LLH-01"),
        slot("AIML-VII", "Mon", 7, "T10", "LIB", "Library"),
        # Tue
        slot("AIML-VII", "Tue", 1, "T06", "BAI701", "LLH-01"),
        slot("AIML-VII", "Tue", 2, "T15", "BCS714D", "LLH-01"),
        slot("AIML-VII", "Tue", 3, "T01", "BAD703", "LLH-01"),
        slot("AIML-VII", "Tue", 4, "T14", "BAI702", "LLH-01"),
        slot("AIML-VII", "Tue", 5, "T06", "BAI786", "AIML Lab"),
        slot("AIML-VII", "Tue", 6, "T06", "BAI786", "AIML Lab"),
        slot("AIML-VII", "Tue", 7, "T06", "BAI786", "AIML Lab"),
        # Wed
        slot("AIML-VII", "Wed", 1, "T16", "BTE755C", "LLH-01"),
        slot("AIML-VII", "Wed", 2, "T15", "BCS714D", "LLH-01"),
        slot("AIML-VII", "Wed", 3, "T06", "BAI701", "LLH-01"),
        slot("AIML-VII", "Wed", 4, "T01", "BAD703", "LLH-01"),
        slot("AIML-VII", "Wed", 5, "T14", "BAI702", "LLH-01"),
        slot("AIML-VII", "Wed", 6, "T14", "BAI702", "LLH-01"),
        slot("AIML-VII", "Wed", 7, "T10", "LIB", "Library"),
        # Thu
        slot("AIML-VII", "Thu", 1, "T14", "BAI702", "LLH-01"),
        slot("AIML-VII", "Thu", 2, "T15", "BCS714D", "LLH-01"),
        slot("AIML-VII", "Thu", 3, "T16", "BTE755C", "LLH-01"),
        slot("AIML-VII", "Thu", 4, "T06", "BAI701", "LLH-01"),
        slot("AIML-VII", "Thu", 5, "T06", "BAI786", "AIML Lab"),
        slot("AIML-VII", "Thu", 6, "T06", "BAI786", "AIML Lab"),
        slot("AIML-VII", "Thu", 7, "T06", "BAI786", "AIML Lab"),
        # Fri
        slot("AIML-VII", "Fri", 1, "T06", "BAI701", "LLH-01"),
        slot("AIML-VII", "Fri", 2, "T01", "BAD703", "LLH-01"),
        slot("AIML-VII", "Fri", 3, "T16", "BTE755C", "LLH-01"),
        slot("AIML-VII", "Fri", 4, "T10", "LIB", "Library"),
        slot("AIML-VII", "Fri", 5, "T06", "BAI786", "AIML Lab"),
        slot("AIML-VII", "Fri", 6, "T06", "BAI786", "AIML Lab"),
        slot("AIML-VII", "Fri", 7, "T01", "BAI786", "AIML Lab"),
        # Sat
        slot("AIML-VII", "Sat", 1, "T14", "BAI702", "LLH-01"),
        slot("AIML-VII", "Sat", 2, "T01", "BAD703", "LLH-01"),
        slot("AIML-VII", "Sat", 3, "T10", "PLACE", "LLH-01"),
        slot("AIML-VII", "Sat", 4, "T10", "PLACE", "LLH-01"),
        slot("AIML-VII", "Sat", 5, "T06", "BAI786", "AIML Lab"),
        slot("AIML-VII", "Sat", 6, "T06", "BAI786", "AIML Lab"),
        slot("AIML-VII", "Sat", 7, "T06", "BAI786", "AIML Lab"),
    ]

    breaks_and_holidays = [
        {"type": "Break", "name": "Tea Break", "day_or_date": "Mon-Sat", "start_time": "10:50", "end_time": "11:10", "notes": "Daily morning break"},
        {"type": "Break", "name": "Lunch Break", "day_or_date": "Mon-Sat", "start_time": "13:00", "end_time": "13:50", "notes": "Daily lunch break"},
    ]

    with pd.ExcelWriter(OFFICIAL_XLSX_PATH, engine="openpyxl") as writer:
        pd.DataFrame(metadata_rows).to_excel(writer, sheet_name="Metadata", index=False)
        pd.DataFrame(teachers_data).to_excel(writer, sheet_name="Teachers", index=False)
        pd.DataFrame(subjects_data).to_excel(writer, sheet_name="Subjects", index=False)
        pd.DataFrame(timetable_data).to_excel(writer, sheet_name="Timetable", index=False)
        pd.DataFrame(breaks_and_holidays).to_excel(writer, sheet_name="Breaks_And_Holidays", index=False)

    style_official_workbook(OFFICIAL_XLSX_PATH)

    with open(OFFICIAL_XLSX_PATH, "rb") as f:
        return f.read()


def generate_sample_workbook() -> bytes:
    """Alias retained for web template downloads and tests."""
    return generate_official_workbook()


async def seed_database():
    print(f"Generating official YIT AIML (III, V, VII) timetable at {OFFICIAL_XLSX_PATH}...")
    file_bytes = generate_official_workbook()
    print("Initializing database tables...")
    await init_db()

    print("Importing official timetable into database...")
    async with async_session() as session:
        result = await import_timetable_excel(session, file_bytes)
        if not result.success:
            print("Import failed with errors:")
            for err in result.errors:
                print(f"  - {err}")
            return

        print(f"Import successful! {result.teachers_count} teachers, {result.slots_count} slots created.")

    from sqlalchemy import select
    from app.db.models import Teacher

    bot_user = settings.TELEGRAM_BOT_USERNAME
    print("\n--- Teacher Registration Links ---")
    async with async_session() as session:
        t_res = await session.execute(select(Teacher).order_by(Teacher.id))
        teachers = t_res.scalars().all()
        for t in teachers:
            link = f"https://t.me/{bot_user}?start={t.registration_code}"
            print(f"[{t.teacher_code}] {t.name:<26} ({t.department:<4}): {link}")
    print("----------------------------------\n")


if __name__ == "__main__":
    asyncio.run(seed_database())
