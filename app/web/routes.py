from datetime import datetime
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, Cookie, Depends, File, Form, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response as FastAPIResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import MasterSlot, ScheduleInstance, Substitution, Teacher
from app.db.session import get_db
from app.services.schedule import (
    get_current_time,
    get_effective_teacher_for_instance,
    get_or_create_instances_for_date,
)
from app.services.timetable_import import import_timetable_excel
from seed.make_seed import SAMPLE_XLSX_PATH, generate_sample_workbook

router = APIRouter()
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent / "templates"))

SESSION_COOKIE_NAME = "substiq_admin_auth"
SESSION_SECRET_VAL = "substiq_authorized_session_token"


def is_authenticated(admin_cookie: Optional[str] = Cookie(None, alias=SESSION_COOKIE_NAME)) -> bool:
    return admin_cookie == SESSION_SECRET_VAL


@router.get("/", response_class=RedirectResponse)
async def root(authenticated: bool = Depends(is_authenticated)):
    if authenticated:
        return RedirectResponse(url="/teachers", status_code=status.HTTP_302_FOUND)
    return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, authenticated: bool = Depends(is_authenticated)):
    if authenticated:
        return RedirectResponse(url="/teachers", status_code=status.HTTP_302_FOUND)
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"authenticated": False, "error": None},
    )


@router.post("/login", response_class=HTMLResponse)
async def login_submit(
    request: Request,
    password: str = Form(...),
):
    if password == settings.ADMIN_PASSWORD:
        response = RedirectResponse(url="/teachers", status_code=status.HTTP_303_SEE_OTHER)
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=SESSION_SECRET_VAL,
            httponly=True,
            samesite="lax",
        )
        return response
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"authenticated": False, "error": "Invalid admin password."},
        status_code=status.HTTP_401_UNAUTHORIZED,
    )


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
    return templates.TemplateResponse(
        request=request,
        name="upload.html",
        context={
            "authenticated": True,
            "active_tab": "upload",
            "result": None,
        },
    )


@router.post("/upload", response_class=HTMLResponse)
async def handle_upload(
    request: Request,
    file: UploadFile = File(...),
    authenticated: bool = Depends(is_authenticated),
    db: AsyncSession = Depends(get_db),
):
    if not authenticated:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)

    content = await file.read()
    result = await import_timetable_excel(db, content)

    return templates.TemplateResponse(
        request=request,
        name="upload.html",
        context={
            "authenticated": True,
            "active_tab": "upload",
            "result": result,
        },
    )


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

    return templates.TemplateResponse(
        request=request,
        name="teachers.html",
        context={
            "authenticated": True,
            "active_tab": "teachers",
            "teachers": teachers,
            "bot_username": settings.TELEGRAM_BOT_USERNAME,
        },
    )


@router.get("/today", response_class=HTMLResponse)
async def today_page(
    request: Request,
    authenticated: bool = Depends(is_authenticated),
    db: AsyncSession = Depends(get_db),
):
    if not authenticated:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)

    now = get_current_time()
    today = now.date()
    day_name = now.strftime("%a")  # Mon..Sun

    instances = await get_or_create_instances_for_date(db, today)

    slots_view = []
    for inst in instances:
        slot = inst.master_slot
        eff_teacher, is_covering, covering_for = await get_effective_teacher_for_instance(db, inst)
        orig_teacher = slot.teacher
        slots_view.append({
            "period": slot.period,
            "start_time": slot.start_time,
            "end_time": slot.end_time,
            "class_name": slot.class_name,
            "subject": slot.subject,
            "original_teacher_name": orig_teacher.name if orig_teacher else "Faculty",
            "effective_teacher_name": eff_teacher.name,
            "is_substituted": is_covering,
            "status": inst.status,
        })

    slots_view.sort(key=lambda s: (s["period"], s["start_time"]))

    return templates.TemplateResponse(
        request=request,
        name="today.html",
        context={
            "authenticated": True,
            "active_tab": "today",
            "current_date_str": now.strftime("%A, %d %B %Y"),
            "current_day_name": day_name,
            "simulated_time_str": settings.FAKE_NOW or now.strftime("%H:%M:%S"),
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

    from datetime import timedelta

    thirty_days_ago = datetime.utcnow() - timedelta(days=30)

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
            delta_min = max(0.1, (s.decided_at - s.created_at).total_seconds() / 60.0)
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
            "fairness_rows": rows,
            "stats": stats,
        },
    )
