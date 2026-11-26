import io
import pandas as pd
import pytest
from sqlalchemy import select

from app.db.models import MasterSlot, Teacher
from app.db.session import async_session, init_db
from app.services.timetable_import import (
    format_time_str,
    import_timetable_excel,
    parse_time_str,
    validate_workbook,
)
from seed.make_seed import generate_sample_workbook


def create_test_excel(teachers_data, timetable_data) -> bytes:
    bio = io.BytesIO()
    with pd.ExcelWriter(bio, engine="openpyxl") as writer:
        pd.DataFrame(teachers_data).to_excel(writer, sheet_name="Teachers", index=False)
        pd.DataFrame(timetable_data).to_excel(writer, sheet_name="Timetable", index=False)
    return bio.getvalue()


@pytest.fixture(autouse=True)
async def setup_db():
    await init_db()


@pytest.mark.asyncio
async def test_parse_time_str():
    assert format_time_str(parse_time_str("09:00")) == "09:00"
    assert format_time_str(parse_time_str("9:05")) == "09:05"
    assert parse_time_str("25:00") is None
    assert parse_time_str("invalid") is None


@pytest.mark.asyncio
async def test_valid_sample_workbook():
    sample_bytes = generate_sample_workbook()
    df_teachers, df_timetable, errors = validate_workbook(sample_bytes)
    assert len(errors) == 0
    assert len(df_teachers) == 8
    assert len(df_timetable) == 72


@pytest.mark.asyncio
async def test_missing_sheets():
    bio = io.BytesIO()
    with pd.ExcelWriter(bio, engine="openpyxl") as writer:
        pd.DataFrame([{"a": 1}]).to_excel(writer, sheet_name="Sheet1", index=False)
    _, _, errors = validate_workbook(bio.getvalue())
    assert any("Teachers" in str(e) for e in errors)
    assert any("Timetable" in str(e) for e in errors)


@pytest.mark.asyncio
async def test_unknown_teacher_in_timetable():
    teachers = [{"teacher_id": "T01", "name": "Alice", "department": "CSE", "subjects": "Maths"}]
    timetable = [
        {
            "teacher_id": "T99",
            "day": "Mon",
            "period": 1,
            "start_time": "09:00",
            "end_time": "09:55",
            "class_name": "CSE-1",
            "subject": "Maths",
        }
    ]
    file_bytes = create_test_excel(teachers, timetable)
    _, _, errors = validate_workbook(file_bytes)
    assert any("T99" in str(e) and "does not exist in 'Teachers'" in str(e) for e in errors)


@pytest.mark.asyncio
async def test_invalid_time_and_end_before_start():
    teachers = [{"teacher_id": "T01", "name": "Alice", "department": "CSE", "subjects": "Maths"}]
    timetable = [
        {
            "teacher_id": "T01",
            "day": "Mon",
            "period": 1,
            "start_time": "10:00",
            "end_time": "09:55",
            "class_name": "CSE-1",
            "subject": "Maths",
        }
    ]
    file_bytes = create_test_excel(teachers, timetable)
    _, _, errors = validate_workbook(file_bytes)
    assert any("strictly after start_time" in str(e) for e in errors)


@pytest.mark.asyncio
async def test_teacher_overlapping_slots():
    teachers = [{"teacher_id": "T01", "name": "Alice", "department": "CSE", "subjects": "Maths"}]
    timetable = [
        {
            "teacher_id": "T01",
            "day": "Mon",
            "period": 1,
            "start_time": "09:00",
            "end_time": "10:00",
            "class_name": "CSE-1",
            "subject": "Maths",
        },
        {
            "teacher_id": "T01",
            "day": "Mon",
            "period": 2,
            "start_time": "09:30",
            "end_time": "10:30",
            "class_name": "CSE-2",
            "subject": "Maths",
        },
    ]
    file_bytes = create_test_excel(teachers, timetable)
    _, _, errors = validate_workbook(file_bytes)
    assert any("Overlapping time slot" in str(e) for e in errors)


@pytest.mark.asyncio
async def test_all_or_nothing_import_on_error():
    teachers = [{"teacher_id": "T01", "name": "Alice", "department": "CSE", "subjects": "Maths"}]
    timetable = [
        {
            "teacher_id": "T01",
            "day": "InvalidDay",
            "period": 1,
            "start_time": "09:00",
            "end_time": "10:00",
            "class_name": "CSE-1",
            "subject": "Maths",
        }
    ]
    file_bytes = create_test_excel(teachers, timetable)
    async with async_session() as session:
        res = await import_timetable_excel(session, file_bytes)
        assert res.success is False
        assert len(res.errors) > 0


@pytest.mark.asyncio
async def test_reimport_preserves_registration():
    sample_bytes = generate_sample_workbook()
    async with async_session() as session:
        res = await import_timetable_excel(session, sample_bytes)
        assert res.success is True

        # Simulate registration for T01
        t1 = (await session.execute(select(Teacher).where(Teacher.teacher_code == "T01"))).scalar_one()
        orig_code = t1.registration_code
        t1.telegram_chat_id = 987654321
        await session.commit()

        # Re-import same workbook
        res2 = await import_timetable_excel(session, sample_bytes)
        assert res2.success is True

        # Verify registration and code were kept
        t1_after = (await session.execute(select(Teacher).where(Teacher.teacher_code == "T01"))).scalar_one()
        assert t1_after.registration_code == orig_code
        assert t1_after.telegram_chat_id == 987654321
