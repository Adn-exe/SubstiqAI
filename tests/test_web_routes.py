import re
import pytest
from httpx import ASGITransport, AsyncClient

from app.config import settings
from app.db.session import init_db
from app.main import app
from app.web.routes import (
    _FAILED_LOGINS,
    CSRF_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    create_session_token,
    generate_csrf_token,
)
from seed.make_seed import generate_sample_workbook


def _extract_csrf(html: str) -> str:
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert m, "CSRF token input not found in HTML"
    return m.group(1)


@pytest.fixture(autouse=True)
async def setup_db():
    _FAILED_LOGINS.clear()
    await init_db()


@pytest.mark.asyncio
async def test_unauthenticated_redirects():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/teachers", follow_redirects=False)
        assert res.status_code == 302
        assert res.headers["location"] == "/login"


@pytest.mark.asyncio
async def test_login_failure():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        get_res = await client.get("/login")
        csrf = _extract_csrf(get_res.text)
        res = await client.post("/login", data={"password": "wrongpassword", "csrf_token": csrf})
        assert res.status_code == 401
        assert "Invalid admin password" in res.text


@pytest.mark.asyncio
async def test_login_success_and_access_pages():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        get_res = await client.get("/login")
        csrf = _extract_csrf(get_res.text)

        # Successful login
        res = await client.post(
            "/login",
            data={"password": settings.ADMIN_PASSWORD, "csrf_token": csrf},
            follow_redirects=False,
        )
        assert res.status_code == 303
        assert res.headers["location"] == "/teachers"
        assert SESSION_COOKIE_NAME in res.cookies

        # Access teachers page with signed cookie
        teachers_res = await client.get("/teachers")
        assert teachers_res.status_code == 200
        assert "Teachers" in teachers_res.text

        # Access upload page
        upload_res = await client.get("/upload")
        assert upload_res.status_code == 200
        assert "Upload College Timetable" in upload_res.text


@pytest.mark.asyncio
async def test_sample_template_download():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/sample-template")
        assert res.status_code == 200
        assert "spreadsheetml.sheet" in res.headers["content-type"]
        assert len(res.content) > 1000


@pytest.mark.asyncio
async def test_upload_excel_via_web():
    transport = ASGITransport(app=app)
    sample_bytes = generate_sample_workbook()

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        client.cookies.set(SESSION_COOKIE_NAME, create_session_token())
        csrf = generate_csrf_token()
        client.cookies.set(CSRF_COOKIE_NAME, csrf)
        files = {"file": ("timetable.xlsx", sample_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
        res = await client.post("/upload", files=files, data={"csrf_token": csrf})
        assert res.status_code == 200
        assert "Timetable Imported Successfully!" in res.text


@pytest.mark.asyncio
async def test_logout():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        client.cookies.set(SESSION_COOKIE_NAME, create_session_token())
        res = await client.get("/logout", follow_redirects=False)
        assert res.status_code == 302
        assert res.headers["location"] == "/login"

@pytest.mark.asyncio
@pytest.mark.parametrize("delivery_fails", [False, True])
async def test_telegram_recovery_and_coordinator_reset(monkeypatch, delivery_fails):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from telegram.error import Forbidden
    from app.bot import sender
    from app.bot.callbacks import handle_agent_free_text_request
    from app.bot.handlers import recovery_command, start_command
    from app.db.models import Teacher
    from app.db.session import async_session

    async with async_session() as session:
        teacher_code = f"RecoveryTest{int(delivery_fails)}"
        teacher = Teacher(name="Recovery Test", teacher_code=teacher_code, department="Science",
                          telegram_chat_id=890001, registration_code="ABCD0123")
        session.add(teacher)
        await session.commit()
        teacher_id = teacher.id

    async def receive_notice(*, chat_id, text):
        async with async_session() as session:
            linked_teacher = await session.get(Teacher, teacher_id)
            assert chat_id == linked_teacher.telegram_chat_id == 890002
        assert "no longer linked to your teacher profile" in text
        if delivery_fails:
            raise Forbidden("Bot blocked")

    bot = AsyncMock()
    bot.send_message.side_effect = receive_notice
    monkeypatch.setattr(sender, "_running_bot", bot)

    def telegram_update(chat_id):
        return SimpleNamespace(effective_chat=SimpleNamespace(id=chat_id, type="private"), message=AsyncMock())

    old = telegram_update(890001)
    await recovery_command(old, None)
    password = re.search(r"Recovery password: (\S+)", old.message.reply_text.call_args.args[0])[1]

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        page = await client.get("/telegram/recovery")
        form = {"teacher_code": teacher_code, "password": "wrong", "csrf_token": _extract_csrf(page.text)}
        rejected = await client.post("/telegram/recovery", data=form)
        assert rejected.status_code == 403
        form.update(password=password, csrf_token="invalid")
        assert (await client.post("/telegram/recovery", data=form)).status_code == 403
        form["csrf_token"] = client.cookies.get(CSRF_COOKIE_NAME)
        recovered = await client.post("/telegram/recovery", data=form)
        assert recovered.status_code == 200
        new_code = re.search(r'\?start=([A-Z0-9]+)"', recovered.text)[1]
        assert new_code != "ABCD0123"

        new = telegram_update(890002)
        await start_command(old, SimpleNamespace(args=["ABCD0123"]))
        assert "invalid" in old.message.reply_text.call_args.args[0]
        new.message.text = f"https://t.me/TestBot?start={new_code}"
        await handle_agent_free_text_request(new, None)
        async with async_session() as session:
            teacher = await session.get(Teacher, teacher_id)
            assert teacher.telegram_chat_id == new.effective_chat.id
            assert teacher.registered_at and teacher.recovery_password_hash is None

        form["csrf_token"] = client.cookies.get(CSRF_COOKIE_NAME)
        assert (await client.post("/telegram/recovery", data=form)).status_code == 403
        route = f"/teachers/{teacher_id}/disconnect"
        admin_form = {"password": settings.ADMIN_PASSWORD, "current_code": new_code}
        assert (await client.post(route, data=admin_form)).status_code == 303
        client.cookies.set(SESSION_COOKIE_NAME, create_session_token())
        dashboard = await client.get("/teachers")
        assert route in dashboard.text
        admin_form.update(password="wrong", csrf_token=_extract_csrf(dashboard.text))
        assert (await client.post(route, data=admin_form)).status_code == 403
        admin_form["password"] = settings.ADMIN_PASSWORD
        bot.send_message.assert_not_awaited()
        result = await client.post(route, data=admin_form)
        assert result.status_code == 303
        assert (await client.post(route, data=admin_form)).status_code == 409
        dashboard = await client.get(result.headers["location"])
        assert ("could not confirm delivery" in dashboard.text) == delivery_fails
        bot.send_message.assert_awaited_once()
        async with async_session() as session:
            teacher = await session.get(Teacher, teacher_id)
            assert teacher.telegram_chat_id is None and teacher.registered_at is None
            assert teacher.registration_code != new_code
