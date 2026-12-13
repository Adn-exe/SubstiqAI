import hashlib
import hmac
import secrets
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional
from fastapi import APIRouter, Cookie, Depends, File, Form, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response as FastAPIResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.sender import send_disconnect_notice
from app.config import settings
from app.db.models import MasterSlot, ScheduleInstance, Substitution, Teacher
from app.db.session import get_db
from app.services.excel_sync import sync_db_to_excel
from app.services.schedule import (
    get_current_time,
    get_effective_teacher_for_instance,
    get_or_create_instances_for_date,
)
from app.services.timetable_import import (
    VALID_DAYS,
    _has_formula_prefix,
    format_time_str,
    import_timetable_excel,
    parse_time_str,
)
from seed.make_seed import OFFICIAL_XLSX_PATH, SAMPLE_XLSX_PATH, generate_sample_workbook

router = APIRouter()
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent / "templates"))

SESSION_COOKIE_NAME = "substiq_admin_auth"
CSRF_COOKIE_NAME = "substiq_csrf"
SESSION_TTL_SECONDS = 12 * 3600  # 12 hours
LOGIN_RATE_LIMIT_MAX = 5
LOGIN_RATE_LIMIT_WINDOW = 60  # seconds
_FAILED_LOGINS: Dict[str, List[float]] = defaultdict(list)


def _sign_payload(payload: str) -> str:
    return hmac.new(
        settings.session_secret.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def create_session_token() -> str:
    issued_at = str(int(time.time()))
    nonce = secrets.token_hex(16)
    payload = f"{issued_at}.{nonce}"
    sig = _sign_payload(payload)
    return f"{payload}.{sig}"


def verify_session_token(token: Optional[str]) -> bool:
    if not token or token.count(".") != 2:
        return False
    issued_str, nonce, sig = token.split(".", 2)
    try:
        issued_at = int(issued_str)
    except ValueError:
        return False
    if time.time() - issued_at > SESSION_TTL_SECONDS or issued_at > time.time() + 60:
        return False
    expected_sig = _sign_payload(f"{issued_str}.{nonce}")
    return hmac.compare_digest(sig, expected_sig)


def generate_csrf_token() -> str:
    nonce = secrets.token_hex(16)
    sig = _sign_payload(f"csrf.{nonce}")
    return f"{nonce}.{sig}"


def verify_csrf_token(cookie_token: Optional[str], form_token: Optional[str]) -> bool:
    if not cookie_token or not form_token or cookie_token.count(".") != 1:
        return False
    if not secrets.compare_digest(cookie_token, form_token):
        return False
    nonce, sig = cookie_token.split(".", 1)
    expected_sig = _sign_payload(f"csrf.{nonce}")
    return hmac.compare_digest(sig, expected_sig)


def _set_csrf_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=(request.url.scheme == "https"),
    )


def _is_rate_limited(client_ip: str) -> bool:
    now = time.time()
    recent = [t for t in _FAILED_LOGINS[client_ip] if now - t < LOGIN_RATE_LIMIT_WINDOW]
    _FAILED_LOGINS[client_ip] = recent
    return len(recent) >= LOGIN_RATE_LIMIT_MAX


def _record_failed_login(client_ip: str) -> None:
    _FAILED_LOGINS[client_ip].append(time.time())


def is_authenticated(admin_cookie: Optional[str] = Cookie(None, alias=SESSION_COOKIE_NAME)) -> bool:
    return verify_session_token(admin_cookie)


@router.get("/", response_class=RedirectResponse)
async def root(authenticated: bool = Depends(is_authenticated)):
    if authenticated:
        return RedirectResponse(url="/teachers", status_code=status.HTTP_302_FOUND)
    return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, authenticated: bool = Depends(is_authenticated)):
    if authenticated:
        return RedirectResponse(url="/teachers", status_code=status.HTTP_302_FOUND)
    csrf_token = generate_csrf_token()
    resp = templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"authenticated": False, "error": None, "csrf_token": csrf_token},
    )
    _set_csrf_cookie(resp, request, csrf_token)
    return resp


@router.post("/login", response_class=HTMLResponse)
async def login_submit(
    request: Request,
    password: str = Form(...),
    csrf_token: str = Form(""),
    csrf_cookie: Optional[str] = Cookie(None, alias=CSRF_COOKIE_NAME),
):
    client_ip = request.client.host if request.client else "unknown"
    if _is_rate_limited(client_ip):
        new_csrf = generate_csrf_token()
        resp = templates.TemplateResponse(
            request=request,
            name="login.html",
            context={
                "authenticated": False,
                "error": "Too many failed login attempts. Please wait a minute and try again.",
                "csrf_token": new_csrf,
            },
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        )
        _set_csrf_cookie(resp, request, new_csrf)
        return resp

    if not verify_csrf_token(csrf_cookie, csrf_token):
        new_csrf = generate_csrf_token()
        resp = templates.TemplateResponse(
            request=request,
            name="login.html",
            context={"authenticated": False, "error": "Invalid or expired form session. Please try again.", "csrf_token": new_csrf},
            status_code=status.HTTP_403_FORBIDDEN,
        )
        _set_csrf_cookie(resp, request, new_csrf)
        return resp

    if secrets.compare_digest(password.encode("utf-8"), settings.ADMIN_PASSWORD.encode("utf-8")):
        response = RedirectResponse(url="/teachers", status_code=status.HTTP_303_SEE_OTHER)
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=create_session_token(),
            httponly=True,
            samesite="lax",
            secure=(request.url.scheme == "https"),
            max_age=SESSION_TTL_SECONDS,
        )
        return response

    _record_failed_login(client_ip)
    new_csrf = generate_csrf_token()
    resp = templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"authenticated": False, "error": "Invalid admin password.", "csrf_token": new_csrf},
        status_code=status.HTTP_401_UNAUTHORIZED,
    )
    _set_csrf_cookie(resp, request, new_csrf)
    return resp


@router.get("/logout")
async def logout():
    response = RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)
    response.delete_cookie(SESSION_COOKIE_NAME)
    return response


@router.get("/sample-template")
async def download_sample_template():
    if not SAMPLE_XLSX_PATH.exists():
        content = generate_sample_workbook()
    else:
        with open(SAMPLE_XLSX_PATH, "rb") as f:
            content = f.read()

    return FastAPIResponse(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=timetable_template.xlsx"},
    )


@router.get("/upload", response_class=HTMLResponse)
async def upload_page(
    request: Request,
    authenticated: bool = Depends(is_authenticated),
):
    if not authenticated:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)
    csrf_token = generate_csrf_token()
    resp = templates.TemplateResponse(
        request=request,
        name="upload.html",
        context={
            "authenticated": True,
            "active_tab": "upload",
            "demo_mode": settings.DEMO_MODE,
            "csrf_token": csrf_token,
            "result": None,
        },
    )
    _set_csrf_cookie(resp, request, csrf_token)
    return resp


@router.post("/upload", response_class=HTMLResponse)
async def handle_upload(
    request: Request,
    file: UploadFile = File(...),
    csrf_token: str = Form(""),
    csrf_cookie: Optional[str] = Cookie(None, alias=CSRF_COOKIE_NAME),
    authenticated: bool = Depends(is_authenticated),
    db: AsyncSession = Depends(get_db),
):
    if not authenticated:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)

    from app.services.timetable_import import ImportResult

    new_csrf = generate_csrf_token()
    if not verify_csrf_token(csrf_cookie, csrf_token):
        resp = templates.TemplateResponse(
            request=request,
            name="upload.html",
            context={
                "authenticated": True,
                "active_tab": "upload",
                "demo_mode": settings.DEMO_MODE,
                "csrf_token": new_csrf,
                "result": ImportResult(success=False, errors=["Invalid or expired form session. Please reload and try again."]),
            },
            status_code=status.HTTP_403_FORBIDDEN,
        )
        _set_csrf_cookie(resp, request, new_csrf)
        return resp

    filename = (file.filename or "").lower()
    if not filename.endswith(".xlsx"):
        resp = templates.TemplateResponse(
            request=request,
            name="upload.html",
            context={
                "authenticated": True,
                "active_tab": "upload",
                "demo_mode": settings.DEMO_MODE,
                "csrf_token": new_csrf,
                "result": ImportResult(success=False, errors=["Only .xlsx Excel workbooks are accepted."]),
            },
            status_code=status.HTTP_400_BAD_REQUEST,
        )
        _set_csrf_cookie(resp, request, new_csrf)
        return resp

    content = await file.read(settings.MAX_UPLOAD_BYTES + 1)
    if len(content) > settings.MAX_UPLOAD_BYTES:
        resp = templates.TemplateResponse(
            request=request,
            name="upload.html",
            context={
                "authenticated": True,
                "active_tab": "upload",
                "demo_mode": settings.DEMO_MODE,
                "csrf_token": new_csrf,
                "result": ImportResult(success=False, errors=[f"File exceeds maximum allowed size ({settings.MAX_UPLOAD_BYTES // (1024 * 1024)} MB)."]),
            },
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
        )
        _set_csrf_cookie(resp, request, new_csrf)
        return resp

    if not content.startswith(b"PK\x03\x04"):
        resp = templates.TemplateResponse(
            request=request,
            name="upload.html",
            context={
                "authenticated": True,
                "active_tab": "upload",
                "demo_mode": settings.DEMO_MODE,
                "csrf_token": new_csrf,
                "result": ImportResult(success=False, errors=["Invalid .xlsx file signature."]),
            },
            status_code=status.HTTP_400_BAD_REQUEST,
        )
        _set_csrf_cookie(resp, request, new_csrf)
        return resp

    result = await import_timetable_excel(db, content)

    resp = templates.TemplateResponse(
        request=request,
        name="upload.html",
        context={
            "authenticated": True,
            "active_tab": "upload",
            "demo_mode": settings.DEMO_MODE,
            "csrf_token": new_csrf,
            "result": result,
        },
    )
    _set_csrf_cookie(resp, request, new_csrf)
    return resp


@router.get("/teachers", response_class=HTMLResponse)
async def teachers_page(
    request: Request,
    authenticated: bool = Depends(is_authenticated),
    db: AsyncSession = Depends(get_db),
):
    if not authenticated:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)

    res = await db.execute(select(Teacher).order_by(Teacher.id))
    teachers = res.scalars().all()

    csrf = generate_csrf_token()
    response = templates.TemplateResponse(
        request=request,
        name="teachers.html",
        context={
            "authenticated": True,
            "active_tab": "teachers",
            "demo_mode": settings.DEMO_MODE,
            "teachers": teachers,
            "csrf_token": csrf,
            "bot_username": settings.TELEGRAM_BOT_USERNAME,
        },
    )
    _set_csrf_cookie(response, request, csrf)
    response.headers["Cache-Control"] = "no-store"
    return response


async def _disconnect(db: AsyncSession, teacher_id: int, current_code: str, *conditions) -> Optional[str]:
    new_code = secrets.token_hex(16).upper()
    result = await db.execute(
        update(Teacher).where(
            Teacher.id == teacher_id, Teacher.registration_code == current_code,
            Teacher.telegram_chat_id.is_not(None), *conditions,
        ).values(telegram_chat_id=None, registered_at=None, recovery_password_hash=None, registration_code=new_code)
    )
    await db.commit()
    return new_code if result.rowcount else None


@router.post("/teachers/{teacher_id}/disconnect")
async def disconnect_teacher(
    request: Request, teacher_id: int, password: str = Form(...), current_code: str = Form(...),
    csrf_token: str = Form(""), csrf_cookie: Optional[str] = Cookie(None, alias=CSRF_COOKIE_NAME),
    authenticated: bool = Depends(is_authenticated), db: AsyncSession = Depends(get_db),
):
    if not authenticated:
        return RedirectResponse("/login", status_code=303)
    if not verify_csrf_token(csrf_cookie, csrf_token):
        raise HTTPException(403, "Invalid form session. Reload the Teachers page and try again.")
    client_ip = request.client.host if request.client else "unknown"
    if _is_rate_limited(client_ip):
        raise HTTPException(429, "Too many password attempts. Try again in a minute.")
    if not secrets.compare_digest(password.encode(), settings.ADMIN_PASSWORD.encode()):
        _record_failed_login(client_ip)
        raise HTTPException(403, "Incorrect coordinator password.")
    # Serialize account changes so a retried form cannot notify a stale or newly linked chat.
    await db.execute(text("BEGIN IMMEDIATE"))
    chat_id = await db.scalar(select(Teacher.telegram_chat_id).where(
        Teacher.id == teacher_id, Teacher.registration_code == current_code,
    ))
    if chat_id is None:
        raise HTTPException(409, "This connection has changed. Reload the Teachers page.")
    notified = await send_disconnect_notice(chat_id)
    await _disconnect(db, teacher_id, current_code)
    destination = "/teachers" if notified else "/teachers?notice=delivery-unconfirmed"
    return RedirectResponse(destination, status_code=303)


def _recovery_page(request: Request, *, error=None, link=None, status_code=200):
    csrf = generate_csrf_token()
    response = templates.TemplateResponse(
        request=request, name="telegram_recovery.html",
        context={"csrf_token": csrf, "error": error, "link": link}, status_code=status_code,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )
    _set_csrf_cookie(response, request, csrf)
    return response


@router.get("/telegram/recovery", response_class=HTMLResponse)
async def telegram_recovery_page(request: Request):
    return _recovery_page(request)


@router.post("/telegram/recovery", response_class=HTMLResponse)
async def recover_telegram(
    request: Request, teacher_code: str = Form(...), password: str = Form(...),
    csrf_token: str = Form(""), csrf_cookie: Optional[str] = Cookie(None, alias=CSRF_COOKIE_NAME),
    db: AsyncSession = Depends(get_db),
):
    if not verify_csrf_token(csrf_cookie, csrf_token):
        return _recovery_page(request, error="Your form expired. Please try again.", status_code=403)
    client_ip = request.client.host if request.client else "unknown"
    if _is_rate_limited(client_ip):
        return _recovery_page(request, error="Too many attempts. Try again in a minute.", status_code=429)
    teacher = await db.scalar(select(Teacher).where(Teacher.teacher_code == teacher_code.strip()))
    digest = hashlib.sha256(password.encode()).hexdigest()
    if teacher and teacher.recovery_password_hash and secrets.compare_digest(digest, teacher.recovery_password_hash):
        code = await _disconnect(db, teacher.id, teacher.registration_code, Teacher.recovery_password_hash == digest)
        if code:
            return _recovery_page(request, link=f"https://t.me/{settings.TELEGRAM_BOT_USERNAME}?start={code}")
    _record_failed_login(client_ip)
    return _recovery_page(request, error="Check your faculty code and recovery password.", status_code=403)


@router.get("/today", response_class=HTMLResponse)
async def today_page(
    request: Request,
    class_filter: str = "All",
    authenticated: bool = Depends(is_authenticated),
    db: AsyncSession = Depends(get_db),
):
    if not authenticated:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)

    now = get_current_time()
    today = now.date()
    day_name = now.strftime("%a")  # Mon..Sun

    instances = await get_or_create_instances_for_date(db, today)
    class_names = sorted({inst.master_slot.class_name for inst in instances})

    slots_view = []
    for inst in instances:
        slot = inst.master_slot
        if class_filter != "All" and slot.class_name != class_filter:
            continue
        eff_teacher, is_covering, covering_for = await get_effective_teacher_for_instance(db, inst)
        orig_teacher = slot.teacher
        slots_view.append({
            "period": slot.period,
            "start_time": slot.start_time,
            "end_time": slot.end_time,
            "class_name": slot.class_name,
            "subject": slot.subject,
            "room": slot.room or "",
            "is_substitutable": slot.is_substitutable,
            "original_teacher_name": orig_teacher.name if orig_teacher else "Faculty",
            "effective_teacher_name": eff_teacher.name,
            "is_substituted": is_covering,
            "status": inst.status,
        })

    slots_view.sort(key=lambda s: (s["class_name"], s["period"], s["start_time"]))

    return templates.TemplateResponse(
        request=request,
        name="today.html",
        context={
            "authenticated": True,
            "active_tab": "today",
            "demo_mode": settings.DEMO_MODE,
            "current_date_str": now.strftime("%A, %d %B %Y"),
            "current_day_name": day_name,
            "simulated_time_str": settings.FAKE_NOW or (f"{now.strftime('%Y-%m-%d %H:%M:%S')} (Demo)" if settings.DEMO_MODE else now.strftime("%H:%M:%S")),
            "class_names": class_names,
            "class_filter": class_filter,
            "slots": slots_view,
        },
    )


@router.get("/substitutions", response_class=HTMLResponse)
async def substitutions_page(
    request: Request,
    authenticated: bool = Depends(is_authenticated),
    db: AsyncSession = Depends(get_db),
):
    if not authenticated:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)

    res = await db.execute(
        select(Substitution)
        .options(
            selectinload(Substitution.original_teacher),
            selectinload(Substitution.substitute_teacher),
            selectinload(Substitution.instance).selectinload(ScheduleInstance.master_slot),
        )
        .order_by(Substitution.created_at.desc())
    )
    subs = res.scalars().all()

    sub_list = []
    for s in subs:
        inst = s.instance
        slot = inst.master_slot if inst else None
        sub_list.append({
            "id": s.id,
            "date": inst.date.strftime("%Y-%m-%d") if inst else "N/A",
            "period": slot.period if slot else "N/A",
            "class_name": slot.class_name if slot else "N/A",
            "subject": slot.subject if slot else "N/A",
            "original_teacher_name": s.original_teacher.name if s.original_teacher else "N/A",
            "substitute_teacher_name": s.substitute_teacher.name if s.substitute_teacher else None,
            "status": s.status,
            "created_at": s.created_at.strftime("%d %b %H:%M") if s.created_at else "N/A",
        })

    return templates.TemplateResponse(
        request=request,
        name="substitutions.html",
        context={
            "authenticated": True,
            "active_tab": "substitutions",
            "demo_mode": settings.DEMO_MODE,
            "substitutions": sub_list,
        },
    )


@router.get("/fairness", response_class=HTMLResponse)
async def fairness_page(
    request: Request,
    authenticated: bool = Depends(is_authenticated),
    db: AsyncSession = Depends(get_db),
):
    if not authenticated:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)

    thirty_days_ago = datetime.now(timezone.utc) - timedelta(days=30)

    # Query accepted substitutions
    subs_res = await db.execute(
        select(Substitution).where(Substitution.status == "accepted")
    )
    all_accepted = subs_res.scalars().all()
    total_filled = len(all_accepted)

    # Calculate average turnaround
    turnarounds = []
    for s in all_accepted:
        if s.decided_at and s.created_at:
            d_at = s.decided_at if s.decided_at.tzinfo else s.decided_at.replace(tzinfo=timezone.utc)
            c_at = s.created_at if s.created_at.tzinfo else s.created_at.replace(tzinfo=timezone.utc)
            delta_min = max(0.1, (d_at - c_at).total_seconds() / 60.0)
            turnarounds.append(delta_min)
    avg_turnaround = round(sum(turnarounds) / len(turnarounds), 1) if turnarounds else 0.0

    # Counts per substitute in last 30 days
    counts_res = await db.execute(
        select(Substitution.substitute_teacher_id, func.count(Substitution.id))
        .where(
            Substitution.status == "accepted",
            Substitution.created_at >= thirty_days_ago,
        )
        .group_by(Substitution.substitute_teacher_id)
    )
    counts_map = dict(counts_res.all())

    t_res = await db.execute(select(Teacher).order_by(Teacher.id))
    teachers = t_res.scalars().all()

    max_count = max(counts_map.values()) if counts_map else 1
    max_count = max(max_count, 1)

    rows = []
    for t in teachers:
        count = counts_map.get(t.id, 0)
        burden_pct = int((count / max_count) * 100) if max_count > 0 else 0
        rows.append({
            "teacher_code": t.teacher_code,
            "name": t.name,
            "department": t.department,
            "covered_count": count,
            "burden_pct": burden_pct,
        })
    rows.sort(key=lambda r: (-r["covered_count"], r["name"]))

    # Total requests & approval rate
    all_subs_res = await db.execute(select(Substitution))
    total_subs = len(all_subs_res.scalars().all())
    approval_rate = int((total_filled / total_subs) * 100) if total_subs > 0 else 100

    stats = {
        "total_filled": total_filled,
        "avg_turnaround_min": str(avg_turnaround) if avg_turnaround > 0 else "N/A",
        "approval_rate": approval_rate,
    }

    return templates.TemplateResponse(
        request=request,
        name="fairness.html",
        context={
            "authenticated": True,
            "active_tab": "fairness",
            "demo_mode": settings.DEMO_MODE,
            "fairness_rows": rows,
            "stats": stats,
        },
    )


@router.get("/demo", response_class=HTMLResponse)
async def demo_page(
    request: Request,
    thread_id: Optional[str] = None,
    notice: Optional[str] = None,
    authenticated: bool = Depends(is_authenticated),
    db: AsyncSession = Depends(get_db),
):
    if not settings.DEMO_MODE:
        raise HTTPException(status_code=404, detail="Not found")
    if not authenticated:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)

    from app.agent.graph import get_graph

    t_res = await db.execute(select(Teacher).order_by(Teacher.id))
    teachers = t_res.scalars().all()

    graph_state = None
    next_nodes: List[str] = []
    if thread_id:
        graph = await get_graph()
        snap = await graph.aget_state({"configurable": {"thread_id": thread_id}})
        if snap and snap.values:
            graph_state = snap.values
            next_nodes = list(snap.next or [])

    csrf_token = generate_csrf_token()
    resp = templates.TemplateResponse(
        request=request,
        name="demo.html",
        context={
            "authenticated": True,
            "active_tab": "demo",
            "demo_mode": True,
            "csrf_token": csrf_token,
            "teachers": teachers,
            "thread_id": thread_id,
            "graph_state": graph_state,
            "next_nodes": next_nodes,
            "notice": notice,
            "simulated_time": get_current_time().strftime("%Y-%m-%d %H:%M:%S (%a)"),
        },
    )
    _set_csrf_cookie(resp, request, csrf_token)
    return resp


@router.post("/demo/action", response_class=HTMLResponse)
async def demo_action(
    request: Request,
    action: str = Form(...),
    teacher_id: Optional[int] = Form(None),
    raw_message: str = Form(""),
    thread_id: str = Form(""),
    csrf_token: str = Form(""),
    csrf_cookie: Optional[str] = Cookie(None, alias=CSRF_COOKIE_NAME),
    authenticated: bool = Depends(is_authenticated),
    db: AsyncSession = Depends(get_db),
):
    if not settings.DEMO_MODE:
        raise HTTPException(status_code=404, detail="Not found")
    if not authenticated:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)
    if not verify_csrf_token(csrf_cookie, csrf_token):
        raise HTTPException(status_code=403, detail="Invalid CSRF token")

    import uuid
    from urllib.parse import quote
    from langgraph.types import Command
    from app.agent.graph import get_graph
    from app.services.reminders import check_and_send_reminders
    from app.bot.sender import send_telegram_message

    notice = ""
    out_thread = thread_id

    if action == "connect_demo_faculty":
        res = await db.execute(select(Teacher).order_by(Teacher.id))
        updated = 0
        for idx, t in enumerate(res.scalars().all(), start=1):
            if t.telegram_chat_id is None:
                t.telegram_chat_id = -(9000 + idx)
                t.registered_at = datetime.now(timezone.utc)
                updated += 1
        await db.commit()
        notice = f"Connected {updated} unregistered teacher(s) with simulated chat IDs for demo."

    elif action == "trigger_reminders":
        sent = await check_and_send_reminders(bot_send_message_fn=send_telegram_message)
        notice = f"Reminder tick executed: {sent} reminder(s) dispatched."

    elif action == "simulate_request":
        if not teacher_id or not raw_message.strip():
            notice = "Please select a teacher and enter a substitution message."
        else:
            t = (await db.execute(select(Teacher).where(Teacher.id == teacher_id))).scalar_one_or_none()
            if not t:
                notice = "Selected teacher not found."
            else:
                out_thread = str(uuid.uuid4())
                graph = await get_graph()
                await graph.ainvoke(
                    {
                        "requester_id": t.id,
                        "requester_name": t.name,
                        "requester_chat_id": t.telegram_chat_id or -(9000 + t.id),
                        "raw_message": raw_message.strip()[:500],
                        "current_candidate_index": 0,
                        "status": "started",
                    },
                    config={"configurable": {"thread_id": out_thread}},
                )
                notice = f"Simulated request started for {t.name}."

    elif action == "edit" and thread_id:
        edited_text = raw_message.strip()[:600]
        if edited_text:
            graph = await get_graph()
            await graph.ainvoke(
                Command(resume={"action": "edit", "edited_text": edited_text}),
                config={"configurable": {"thread_id": thread_id}},
            )
            notice = "Updated drafted request message."
        else:
            notice = "Message cannot be empty."

    elif action in {"approve", "switch", "cancel", "accept", "decline"} and thread_id:
        graph = await get_graph()
        if action in {"approve", "switch", "cancel"}:
            await graph.ainvoke(Command(resume={"action": action}), config={"configurable": {"thread_id": thread_id}})
        else:
            await graph.ainvoke(Command(resume={"decision": action}), config={"configurable": {"thread_id": thread_id}})
        notice = f"Executed '{action}' on workflow."

    url = f"/demo?notice={quote(notice)}"
    if out_thread:
        url += f"&thread_id={quote(out_thread)}"
    return RedirectResponse(url=url, status_code=status.HTTP_303_SEE_OTHER)


@router.get("/export-excel")
async def export_live_excel(
    authenticated: bool = Depends(is_authenticated),
    db: AsyncSession = Depends(get_db),
):
    if not authenticated:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)
    await sync_db_to_excel(db, OFFICIAL_XLSX_PATH)
    with open(OFFICIAL_XLSX_PATH, "rb") as f:
        content = f.read()
    return FastAPIResponse(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=official_timetable.xlsx"},
    )


@router.get("/manage", response_class=HTMLResponse)
async def manage_page(
    request: Request,
    class_filter: str = "All",
    day_filter: str = "All",
    notice: Optional[str] = None,
    authenticated: bool = Depends(is_authenticated),
    db: AsyncSession = Depends(get_db),
):
    if not authenticated:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)

    t_res = await db.execute(select(Teacher).order_by(Teacher.teacher_code))
    teachers = t_res.scalars().all()

    s_res = await db.execute(select(MasterSlot).options(selectinload(MasterSlot.teacher)))
    all_slots = s_res.scalars().all()

    class_names = sorted({s.class_name for s in all_slots})
    day_order = {"Mon": 1, "Tue": 2, "Wed": 3, "Thu": 4, "Fri": 5, "Sat": 6}
    filtered_slots = [
        s for s in all_slots
        if (class_filter == "All" or s.class_name == class_filter)
        and (day_filter == "All" or s.day_of_week == day_filter)
    ]
    filtered_slots.sort(key=lambda s: (s.class_name, day_order.get(s.day_of_week, 9), s.period))

    csrf_token = generate_csrf_token()
    resp = templates.TemplateResponse(
        request=request,
        name="manage.html",
        context={
            "authenticated": True,
            "active_tab": "manage",
            "demo_mode": settings.DEMO_MODE,
            "csrf_token": csrf_token,
            "teachers": teachers,
            "slots": filtered_slots,
            "class_names": class_names,
            "class_filter": class_filter,
            "day_filter": day_filter,
            "days": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat"],
            "notice": notice,
        },
    )
    _set_csrf_cookie(resp, request, csrf_token)
    return resp


@router.post("/manage/slot")
async def manage_save_slot(
    slot_id: Optional[int] = Form(None),
    class_name: str = Form(...),
    day_of_week: str = Form(...),
    period: int = Form(...),
    start_time: str = Form(...),
    end_time: str = Form(...),
    teacher_id: int = Form(...),
    subject: str = Form(...),
    subject_code: str = Form(""),
    room: str = Form(""),
    slot_type: str = Form("Theory"),
    is_substitutable: Optional[str] = Form(None),
    csrf_token: str = Form(""),
    csrf_cookie: Optional[str] = Cookie(None, alias=CSRF_COOKIE_NAME),
    authenticated: bool = Depends(is_authenticated),
    db: AsyncSession = Depends(get_db),
):
    if not authenticated:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)
    if not verify_csrf_token(csrf_cookie, csrf_token):
        raise HTTPException(status_code=403, detail="Invalid CSRF token")

    from urllib.parse import quote

    is_sub_bool = is_substitutable == "on" or is_substitutable == "true"
    day_clean = day_of_week.strip()
    start_t = parse_time_str(start_time.strip())
    end_t = parse_time_str(end_time.strip())

    if day_clean not in VALID_DAYS:
        return RedirectResponse(url=f"/manage?notice={quote('Invalid day. Must be Mon-Sat.')}", status_code=status.HTTP_303_SEE_OTHER)
    if not (1 <= period <= 8):
        return RedirectResponse(url=f"/manage?notice={quote('Period must be between 1 and 8.')}", status_code=status.HTTP_303_SEE_OTHER)
    if not start_t or not end_t or end_t <= start_t:
        return RedirectResponse(url=f"/manage?notice={quote('Invalid start/end time (HH:MM, end must be after start).')}", status_code=status.HTTP_303_SEE_OTHER)

    for val in (class_name.strip(), subject.strip(), subject_code.strip(), room.strip()):
        if _has_formula_prefix(val):
            return RedirectResponse(url=f"/manage?notice={quote('Fields cannot start with formula characters (=, +, -, @).')}", status_code=status.HTTP_303_SEE_OTHER)

    teacher_exists = (await db.execute(select(Teacher.id).where(Teacher.id == teacher_id))).scalar_one_or_none()
    if not teacher_exists:
        return RedirectResponse(url=f"/manage?notice={quote('Selected faculty member not found.')}", status_code=status.HTTP_303_SEE_OTHER)

    start_fmt = format_time_str(start_t)
    end_fmt = format_time_str(end_t)

    if slot_id:
        slot = (await db.execute(select(MasterSlot).where(MasterSlot.id == slot_id))).scalar_one_or_none()
        if not slot:
            raise HTTPException(status_code=404, detail="Slot not found")
        slot.class_name = class_name.strip()
        slot.day_of_week = day_clean
        slot.period = period
        slot.start_time = start_fmt
        slot.end_time = end_fmt
        slot.teacher_id = teacher_id
        slot.subject = subject.strip()
        slot.subject_code = subject_code.strip() or None
        slot.room = room.strip() or None
        slot.slot_type = slot_type.strip() or "Theory"
        slot.is_substitutable = is_sub_bool
        msg = f"Updated {slot.class_name} {slot.day_of_week} P{slot.period} and synced to Excel."
    else:
        slot = MasterSlot(
            class_name=class_name.strip(),
            day_of_week=day_clean,
            period=period,
            start_time=start_fmt,
            end_time=end_fmt,
            teacher_id=teacher_id,
            subject=subject.strip(),
            subject_code=subject_code.strip() or None,
            room=room.strip() or None,
            slot_type=slot_type.strip() or "Theory",
            is_substitutable=is_sub_bool,
        )
        db.add(slot)
        msg = f"Added {slot.class_name} {slot.day_of_week} P{slot.period} and synced to Excel."

    await db.commit()
    await sync_db_to_excel(db, OFFICIAL_XLSX_PATH)
    return RedirectResponse(url=f"/manage?notice={quote(msg)}", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/manage/slot/delete")
async def manage_delete_slot(
    slot_id: int = Form(...),
    csrf_token: str = Form(""),
    csrf_cookie: Optional[str] = Cookie(None, alias=CSRF_COOKIE_NAME),
    authenticated: bool = Depends(is_authenticated),
    db: AsyncSession = Depends(get_db),
):
    if not authenticated:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)
    if not verify_csrf_token(csrf_cookie, csrf_token):
        raise HTTPException(status_code=403, detail="Invalid CSRF token")

    from urllib.parse import quote

    slot = (await db.execute(select(MasterSlot).where(MasterSlot.id == slot_id))).scalar_one_or_none()
    if slot:
        await db.delete(slot)
        await db.commit()
        await sync_db_to_excel(db, OFFICIAL_XLSX_PATH)
        msg = "Deleted slot and synced to Excel."
    else:
        msg = "Slot not found."
    return RedirectResponse(url=f"/manage?notice={quote(msg)}", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/manage/teacher")
async def manage_add_teacher(
    teacher_code: str = Form(...),
    name: str = Form(...),
    department: str = Form("AIML"),
    subjects: str = Form(...),
    role: str = Form("Faculty"),
    can_substitute: Optional[str] = Form(None),
    csrf_token: str = Form(""),
    csrf_cookie: Optional[str] = Cookie(None, alias=CSRF_COOKIE_NAME),
    authenticated: bool = Depends(is_authenticated),
    db: AsyncSession = Depends(get_db),
):
    if not authenticated:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)
    if not verify_csrf_token(csrf_cookie, csrf_token):
        raise HTTPException(status_code=403, detail="Invalid CSRF token")

    import json
    from urllib.parse import quote

    code_clean = teacher_code.strip().upper()
    for val in (code_clean, name.strip(), department.strip(), subjects.strip(), role.strip()):
        if _has_formula_prefix(val):
            return RedirectResponse(url=f"/manage?notice={quote('Fields cannot start with formula characters (=, +, -, @).')}", status_code=status.HTTP_303_SEE_OTHER)
    if not code_clean or not name.strip():
        return RedirectResponse(url=f"/manage?notice={quote('Teacher code and name are required.')}", status_code=status.HTTP_303_SEE_OTHER)
    existing = (await db.execute(select(Teacher).where(Teacher.teacher_code == code_clean))).scalar_one_or_none()
    subj_list = [s.strip() for s in subjects.split(";") if s.strip()]
    can_sub = can_substitute == "on" or can_substitute == "true"

    if existing:
        existing.name = name.strip()
        existing.department = department.strip()
        existing.subjects = subj_list
        existing.role = role.strip() or "Faculty"
        existing.can_substitute = can_sub
        msg = f"Updated {existing.name} ({code_clean}) and synced to Excel."
    else:
        t = Teacher(
            teacher_code=code_clean,
            name=name.strip(),
            department=department.strip(),
            subjects_json=json.dumps(subj_list),
            registration_code=secrets.token_hex(4).upper(),
            role=role.strip() or "Faculty",
            can_substitute=can_sub,
        )
        db.add(t)
        msg = f"Added {t.name} ({code_clean}) and synced to Excel."

    await db.commit()
    await sync_db_to_excel(db, OFFICIAL_XLSX_PATH)
    return RedirectResponse(url=f"/manage?notice={quote(msg)}", status_code=status.HTTP_303_SEE_OTHER)
