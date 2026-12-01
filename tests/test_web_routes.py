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
