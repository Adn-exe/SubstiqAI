import pytest
from httpx import ASGITransport, AsyncClient

from app.config import settings
from app.db.session import init_db
from app.main import app
from app.web.routes import SESSION_COOKIE_NAME, SESSION_SECRET_VAL
from seed.make_seed import generate_sample_workbook


@pytest.fixture(autouse=True)
async def setup_db():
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
        res = await client.post("/login", data={"password": "wrongpassword"})
        assert res.status_code == 401
        assert "Invalid admin password" in res.text


@pytest.mark.asyncio
async def test_login_success_and_access_pages():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Successful login
        res = await client.post("/login", data={"password": settings.ADMIN_PASSWORD}, follow_redirects=False)
        assert res.status_code == 303
        assert res.headers["location"] == "/teachers"
        assert SESSION_COOKIE_NAME in res.cookies

        # Access teachers page with cookie
        client.cookies.set(SESSION_COOKIE_NAME, SESSION_SECRET_VAL)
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
        client.cookies.set(SESSION_COOKIE_NAME, SESSION_SECRET_VAL)
        files = {"file": ("timetable.xlsx", sample_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
        res = await client.post("/upload", files=files)
        assert res.status_code == 200
        assert "Timetable Imported Successfully!" in res.text


@pytest.mark.asyncio
async def test_logout():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        client.cookies.set(SESSION_COOKIE_NAME, SESSION_SECRET_VAL)
        res = await client.get("/logout", follow_redirects=False)
        assert res.status_code == 302
        assert res.headers["location"] == "/login"
