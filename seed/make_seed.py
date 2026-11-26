import asyncio
import os
import sys
from pathlib import Path
import pandas as pd

# Add workspace to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings
from app.db.session import async_session, init_db
from app.services.timetable_import import import_timetable_excel

SEED_DIR = Path(__file__).resolve().parent
SAMPLE_XLSX_PATH = SEED_DIR / "sample_timetable.xlsx"


def generate_sample_workbook() -> bytes:
    teachers_data = [
        {"teacher_id": "T01", "name": "Dr. Anita Rao", "department": "CSE", "subjects": "Maths;DSA;Python"},
        {"teacher_id": "T02", "name": "Prof. Rajesh Kumar", "department": "CSE", "subjects": "Python;DBMS;Computer Networks"},
        {"teacher_id": "T03", "name": "Dr. Priya Sharma", "department": "CSE", "subjects": "Maths;Algorithms;Operating Systems"},
        {"teacher_id": "T04", "name": "Prof. Vikram Patel", "department": "CSE", "subjects": "DSA;DBMS;Operating Systems"},
        {"teacher_id": "T05", "name": "Dr. Suresh Menon", "department": "ECE", "subjects": "Maths;Signals & Systems;Digital Electronics"},
        {"teacher_id": "T06", "name": "Prof. Neha Gupta", "department": "ECE", "subjects": "Digital Electronics;VLSI;Microprocessors"},
        {"teacher_id": "T07", "name": "Dr. Amit Verma", "department": "ECE", "subjects": "Signals & Systems;Python;Microprocessors"},
        {"teacher_id": "T08", "name": "Prof. Sunita Nair", "department": "ECE", "subjects": "Maths;VLSI;Digital Electronics"},
    ]

    # Standard period timings (Mon - Fri)
    periods_meta = {
        1: ("09:00", "09:55"),
        2: ("10:00", "10:55"),
        3: ("11:15", "12:10"),
        4: ("12:15", "13:10"),
        5: ("14:00", "14:55"),
        6: ("15:00", "15:55"),
    }

    days = ["Mon", "Tue", "Wed", "Thu", "Fri"]

    # Timetable slots designed so each teacher has 2-4 slots per day
    # and at any period there are multiple free teachers across departments
    timetable_data = [
        # Monday
        {"teacher_id": "T01", "day": "Mon", "period": 1, "start_time": "09:00", "end_time": "09:55", "class_name": "CSE-3A", "subject": "Maths"},
        {"teacher_id": "T02", "day": "Mon", "period": 1, "start_time": "09:00", "end_time": "09:55", "class_name": "CSE-5B", "subject": "DBMS"},
        {"teacher_id": "T06", "day": "Mon", "period": 1, "start_time": "09:00", "end_time": "09:55", "class_name": "ECE-3A", "subject": "Digital Electronics"},

        {"teacher_id": "T01", "day": "Mon", "period": 2, "start_time": "10:00", "end_time": "10:55", "class_name": "CSE-3B", "subject": "DSA"},
        {"teacher_id": "T03", "day": "Mon", "period": 2, "start_time": "10:00", "end_time": "10:55", "class_name": "CSE-5A", "subject": "Algorithms"},
        {"teacher_id": "T05", "day": "Mon", "period": 2, "start_time": "10:00", "end_time": "10:55", "class_name": "ECE-5A", "subject": "Signals & Systems"},

        {"teacher_id": "T02", "day": "Mon", "period": 3, "start_time": "11:15", "end_time": "12:10", "class_name": "CSE-3A", "subject": "Python"},
        {"teacher_id": "T04", "day": "Mon", "period": 3, "start_time": "11:15", "end_time": "12:10", "class_name": "CSE-5A", "subject": "Operating Systems"},
        {"teacher_id": "T07", "day": "Mon", "period": 3, "start_time": "11:15", "end_time": "12:10", "class_name": "ECE-3B", "subject": "Signals & Systems"},

        {"teacher_id": "T03", "day": "Mon", "period": 4, "start_time": "12:15", "end_time": "13:10", "class_name": "CSE-3A", "subject": "Maths"},
        {"teacher_id": "T05", "day": "Mon", "period": 4, "start_time": "12:15", "end_time": "13:10", "class_name": "ECE-3A", "subject": "Maths"},
        {"teacher_id": "T08", "day": "Mon", "period": 4, "start_time": "12:15", "end_time": "13:10", "class_name": "ECE-5B", "subject": "VLSI"},

        {"teacher_id": "T01", "day": "Mon", "period": 5, "start_time": "14:00", "end_time": "14:55", "class_name": "CSE-3B", "subject": "Python"},
        {"teacher_id": "T06", "day": "Mon", "period": 5, "start_time": "14:00", "end_time": "14:55", "class_name": "ECE-5A", "subject": "Microprocessors"},
        {"teacher_id": "T07", "day": "Mon", "period": 5, "start_time": "14:00", "end_time": "14:55", "class_name": "ECE-3A", "subject": "Python"},

        {"teacher_id": "T04", "day": "Mon", "period": 6, "start_time": "15:00", "end_time": "15:55", "class_name": "CSE-3A", "subject": "DSA"},
        {"teacher_id": "T08", "day": "Mon", "period": 6, "start_time": "15:00", "end_time": "15:55", "class_name": "ECE-3B", "subject": "Digital Electronics"},

        # Tuesday
        {"teacher_id": "T03", "day": "Tue", "period": 1, "start_time": "09:00", "end_time": "09:55", "class_name": "CSE-3A", "subject": "Maths"},
        {"teacher_id": "T05", "day": "Tue", "period": 1, "start_time": "09:00", "end_time": "09:55", "class_name": "ECE-3A", "subject": "Maths"},
        {"teacher_id": "T07", "day": "Tue", "period": 1, "start_time": "09:00", "end_time": "09:55", "class_name": "ECE-5A", "subject": "Python"},

        {"teacher_id": "T02", "day": "Tue", "period": 2, "start_time": "10:00", "end_time": "10:55", "class_name": "CSE-5A", "subject": "Computer Networks"},
        {"teacher_id": "T04", "day": "Tue", "period": 2, "start_time": "10:00", "end_time": "10:55", "class_name": "CSE-3B", "subject": "DBMS"},
        {"teacher_id": "T08", "day": "Tue", "period": 2, "start_time": "10:00", "end_time": "10:55", "class_name": "ECE-5B", "subject": "Maths"},

        {"teacher_id": "T01", "day": "Tue", "period": 3, "start_time": "11:15", "end_time": "12:10", "class_name": "CSE-3A", "subject": "Maths"},
        {"teacher_id": "T06", "day": "Tue", "period": 3, "start_time": "11:15", "end_time": "12:10", "class_name": "ECE-3A", "subject": "Digital Electronics"},

        {"teacher_id": "T03", "day": "Tue", "period": 4, "start_time": "12:15", "end_time": "13:10", "class_name": "CSE-5B", "subject": "Operating Systems"},
        {"teacher_id": "T05", "day": "Tue", "period": 4, "start_time": "12:15", "end_time": "13:10", "class_name": "ECE-5A", "subject": "Digital Electronics"},

        {"teacher_id": "T04", "day": "Tue", "period": 5, "start_time": "14:00", "end_time": "14:55", "class_name": "CSE-3A", "subject": "DSA"},
        {"teacher_id": "T07", "day": "Tue", "period": 5, "start_time": "14:00", "end_time": "14:55", "class_name": "ECE-3B", "subject": "Microprocessors"},

        {"teacher_id": "T02", "day": "Tue", "period": 6, "start_time": "15:00", "end_time": "15:55", "class_name": "CSE-3B", "subject": "Python"},
        {"teacher_id": "T08", "day": "Tue", "period": 6, "start_time": "15:00", "end_time": "15:55", "class_name": "ECE-5B", "subject": "VLSI"},

        # Wednesday
        {"teacher_id": "T01", "day": "Wed", "period": 1, "start_time": "09:00", "end_time": "09:55", "class_name": "CSE-3A", "subject": "DSA"},
        {"teacher_id": "T05", "day": "Wed", "period": 1, "start_time": "09:00", "end_time": "09:55", "class_name": "ECE-3A", "subject": "Signals & Systems"},
        {"teacher_id": "T06", "day": "Wed", "period": 1, "start_time": "09:00", "end_time": "09:55", "class_name": "ECE-5B", "subject": "VLSI"},

        {"teacher_id": "T03", "day": "Wed", "period": 2, "start_time": "10:00", "end_time": "10:55", "class_name": "CSE-5A", "subject": "Algorithms"},
        {"teacher_id": "T04", "day": "Wed", "period": 2, "start_time": "10:00", "end_time": "10:55", "class_name": "CSE-3B", "subject": "Operating Systems"},
        {"teacher_id": "T07", "day": "Wed", "period": 2, "start_time": "10:00", "end_time": "10:55", "class_name": "ECE-3A", "subject": "Python"},

        {"teacher_id": "T02", "day": "Wed", "period": 3, "start_time": "11:15", "end_time": "12:10", "class_name": "CSE-5A", "subject": "DBMS"},
        {"teacher_id": "T08", "day": "Wed", "period": 3, "start_time": "11:15", "end_time": "12:10", "class_name": "ECE-3B", "subject": "Digital Electronics"},

        {"teacher_id": "T01", "day": "Wed", "period": 4, "start_time": "12:15", "end_time": "13:10", "class_name": "CSE-3B", "subject": "Maths"},
        {"teacher_id": "T05", "day": "Wed", "period": 4, "start_time": "12:15", "end_time": "13:10", "class_name": "ECE-5A", "subject": "Maths"},

        {"teacher_id": "T04", "day": "Wed", "period": 5, "start_time": "14:00", "end_time": "14:55", "class_name": "CSE-3A", "subject": "DBMS"},
        {"teacher_id": "T06", "day": "Wed", "period": 5, "start_time": "14:00", "end_time": "14:55", "class_name": "ECE-3A", "subject": "Microprocessors"},

        {"teacher_id": "T02", "day": "Wed", "period": 6, "start_time": "15:00", "end_time": "15:55", "class_name": "CSE-5B", "subject": "Computer Networks"},
        {"teacher_id": "T07", "day": "Wed", "period": 6, "start_time": "15:00", "end_time": "15:55", "class_name": "ECE-5A", "subject": "Signals & Systems"},

        # Thursday
        {"teacher_id": "T02", "day": "Thu", "period": 1, "start_time": "09:00", "end_time": "09:55", "class_name": "CSE-3B", "subject": "Python"},
        {"teacher_id": "T04", "day": "Thu", "period": 1, "start_time": "09:00", "end_time": "09:55", "class_name": "CSE-5A", "subject": "Operating Systems"},
        {"teacher_id": "T08", "day": "Thu", "period": 1, "start_time": "09:00", "end_time": "09:55", "class_name": "ECE-3A", "subject": "Maths"},

        {"teacher_id": "T01", "day": "Thu", "period": 2, "start_time": "10:00", "end_time": "10:55", "class_name": "CSE-3A", "subject": "Maths"},
        {"teacher_id": "T06", "day": "Thu", "period": 2, "start_time": "10:00", "end_time": "10:55", "class_name": "ECE-5B", "subject": "VLSI"},

        {"teacher_id": "T03", "day": "Thu", "period": 3, "start_time": "11:15", "end_time": "12:10", "class_name": "CSE-5B", "subject": "Algorithms"},
        {"teacher_id": "T05", "day": "Thu", "period": 3, "start_time": "11:15", "end_time": "12:10", "class_name": "ECE-3B", "subject": "Digital Electronics"},

        {"teacher_id": "T02", "day": "Thu", "period": 4, "start_time": "12:15", "end_time": "13:10", "class_name": "CSE-3A", "subject": "DBMS"},
        {"teacher_id": "T07", "day": "Thu", "period": 4, "start_time": "12:15", "end_time": "13:10", "class_name": "ECE-5A", "subject": "Microprocessors"},

        {"teacher_id": "T01", "day": "Thu", "period": 5, "start_time": "14:00", "end_time": "14:55", "class_name": "CSE-3B", "subject": "DSA"},
        {"teacher_id": "T08", "day": "Thu", "period": 5, "start_time": "14:00", "end_time": "14:55", "class_name": "ECE-5B", "subject": "Digital Electronics"},

        {"teacher_id": "T03", "day": "Thu", "period": 6, "start_time": "15:00", "end_time": "15:55", "class_name": "CSE-3A", "subject": "Maths"},
        {"teacher_id": "T06", "day": "Thu", "period": 6, "start_time": "15:00", "end_time": "15:55", "class_name": "ECE-3A", "subject": "Microprocessors"},

        # Friday
        {"teacher_id": "T01", "day": "Fri", "period": 1, "start_time": "09:00", "end_time": "09:55", "class_name": "CSE-3A", "subject": "Python"},
        {"teacher_id": "T03", "day": "Fri", "period": 1, "start_time": "09:00", "end_time": "09:55", "class_name": "CSE-5A", "subject": "Maths"},
        {"teacher_id": "T05", "day": "Fri", "period": 1, "start_time": "09:00", "end_time": "09:55", "class_name": "ECE-3A", "subject": "Signals & Systems"},

        {"teacher_id": "T02", "day": "Fri", "period": 2, "start_time": "10:00", "end_time": "10:55", "class_name": "CSE-3B", "subject": "DBMS"},
        {"teacher_id": "T07", "day": "Fri", "period": 2, "start_time": "10:00", "end_time": "10:55", "class_name": "ECE-3B", "subject": "Python"},
        {"teacher_id": "T08", "day": "Fri", "period": 2, "start_time": "10:00", "end_time": "10:55", "class_name": "ECE-5A", "subject": "VLSI"},

        {"teacher_id": "T04", "day": "Fri", "period": 3, "start_time": "11:15", "end_time": "12:10", "class_name": "CSE-3A", "subject": "DSA"},
        {"teacher_id": "T06", "day": "Fri", "period": 3, "start_time": "11:15", "end_time": "12:10", "class_name": "ECE-5B", "subject": "Digital Electronics"},

        {"teacher_id": "T01", "day": "Fri", "period": 4, "start_time": "12:15", "end_time": "13:10", "class_name": "CSE-3A", "subject": "Maths"},
        {"teacher_id": "T05", "day": "Fri", "period": 4, "start_time": "12:15", "end_time": "13:10", "class_name": "ECE-3A", "subject": "Maths"},

        {"teacher_id": "T03", "day": "Fri", "period": 5, "start_time": "14:00", "end_time": "14:55", "class_name": "CSE-5B", "subject": "Operating Systems"},
        {"teacher_id": "T07", "day": "Fri", "period": 5, "start_time": "14:00", "end_time": "14:55", "class_name": "ECE-5A", "subject": "Microprocessors"},

        {"teacher_id": "T02", "day": "Fri", "period": 6, "start_time": "15:00", "end_time": "15:55", "class_name": "CSE-5A", "subject": "Computer Networks"},
        {"teacher_id": "T08", "day": "Fri", "period": 6, "start_time": "15:00", "end_time": "15:55", "class_name": "ECE-3B", "subject": "VLSI"},
    ]

    df_teachers = pd.DataFrame(teachers_data)
    df_timetable = pd.DataFrame(timetable_data)

    bio = pd.ExcelWriter(SAMPLE_XLSX_PATH, engine="openpyxl")
    with bio as writer:
        df_teachers.to_excel(writer, sheet_name="Teachers", index=False)
        df_timetable.to_excel(writer, sheet_name="Timetable", index=False)

    with open(SAMPLE_XLSX_PATH, "rb") as f:
        return f.read()


async def seed_database():
    print(f"Generating sample timetable at {SAMPLE_XLSX_PATH}...")
    file_bytes = generate_sample_workbook()
    print("Initializing database tables...")
    await init_db()

    print("Importing sample timetable into database...")
    async with async_session() as session:
        result = await import_timetable_excel(session, file_bytes)
        if not result.success:
            print("Import failed with errors:")
            for err in result.errors:
                print(f"  - {err}")
            return

        print(f"Import successful! {result.teachers_count} teachers, {result.slots_count} slots created.")

    # Print teacher registration deep-links
    from sqlalchemy import select
    from app.db.models import Teacher

    bot_user = settings.TELEGRAM_BOT_USERNAME
    print("\n--- Teacher Registration Links ---")
    async with async_session() as session:
        t_res = await session.execute(select(Teacher).order_by(Teacher.id))
        teachers = t_res.scalars().all()
        for t in teachers:
            link = f"https://t.me/{bot_user}?start={t.registration_code}"
            print(f"[{t.teacher_code}] {t.name:<22} ({t.department:<4}): {link}")
    print("----------------------------------\n")


if __name__ == "__main__":
    asyncio.run(seed_database())
