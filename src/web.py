"""Локальная версия сайта. Роли демонстрационные, без авторизации."""
import os
from datetime import date, timedelta
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader, select_autoescape
from psycopg.rows import dict_row
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from booking_app import BookingService, CHECK_IN, GUEST_ID, SEARCH_SQL
from reports import host_report, money

app = FastAPI(title="Суточно · PostgreSQL")
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
ROOT = Path(__file__).parent / "site"
app.mount("/assets", StaticFiles(directory=ROOT / "assets"))
templates = Environment(loader=FileSystemLoader(ROOT), autoescape=select_autoescape())
templates.filters["money"] = money
# В учебных данных example.test зарезервирован для заглушек.
PHOTOS = {"https://example.test/sochi/sea.jpg": "0.jpg",
          "https://example.test/sochi/kitchen.jpg": "2.jpg",
          "https://example.test/spb/studio.jpg": "5.jpg"}

LISTINGS = """
SELECT p.*, concat_ws(' ',u.first_name,u.last_name) AS owner,
       ARRAY(SELECT a.name FROM amenities a JOIN property_amenities pa ON pa.amenity_id=a.id
             WHERE pa.property_id=p.id ORDER BY a.name) AS amenities,
       ARRAY(SELECT photo_url FROM property_photos WHERE property_id=p.id ORDER BY sort_order) AS photos,
       (SELECT round(avg((rating_location+rating_cleanliness+rating_value)/3.0),1)
        FROM reviews r JOIN bookings b ON r.booking_id=b.id WHERE b.property_id=p.id) AS score
FROM properties p JOIN users u ON u.id=p.host_id
"""
REVIEWS = """
SELECT b.property_id, r.comment, r.host_reply, u.first_name,
       round((rating_location+rating_cleanliness+rating_value)/3.0,1) AS score
FROM reviews r JOIN bookings b ON b.id=r.booking_id JOIN users u ON u.id=b.guest_id
"""


def connect():
    return psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=4, autocommit=True)


def page(name, **context):
    return HTMLResponse(templates.get_template(name + ".html").render(**context),
                        headers={"Cache-Control": "no-store"})


@app.get("/health")
def health():
    with connect() as db:
        db.execute("SELECT id FROM bookings LIMIT 1")
    return {"ok": True}


@app.exception_handler(psycopg.Error)
async def db_error(request: Request, exc: psycopg.Error):
    status, detail = {
        "23P01": (409, "Даты уже заняты. Выберите другой период."),
        "23514": (422, "Проверьте даты, доступность жилья и число гостей."),
        "23503": (404, "Объект не найден."),
        "P0001": (409, "Бронь уже изменилась. Обновите страницу."),
    }.get(exc.sqlstate, (503, "Ошибка базы данных. Проверьте подключение."))
    return JSONResponse({"detail": detail}, status_code=status)


def stay(check_in: date | None = None, check_out: date | None = None,
         guests: int = 2, q: str = ""):
    start = check_in or max(CHECK_IN, date.today())
    end = check_out or min(start, date.max - timedelta(days=3)) + timedelta(days=3)
    error = None
    if start < date.today() or end <= start:
        error = "Заезд возможен с сегодняшнего дня, выезд должен быть позже заезда."
    if not 1 <= guests <= 100:
        error = "Укажите от 1 до 100 гостей."
    return dict(check_in=start, check_out=end, guests=guests, q=q.strip(), error=error)


def listings(filters, property_id=None):
    if filters["error"]:
        return []
    with connect() as db, db.cursor(row_factory=dict_row) as cur:
        if property_id is None:
            sql = "WITH free AS (" + SEARCH_SQL + ") " + LISTINGS + """
                JOIN free ON free.id=p.id ORDER BY p.id"""
            cur.execute(sql, filters)
        else:
            cur.execute(LISTINGS + " WHERE p.id=%s AND p.is_available", (property_id,))
        items = []
        for p in cur.fetchall():
            text = " ".join([p["address"], p["title"], p["description"] or "", *p["amenities"]])
            if property_id is None and filters["q"].casefold() not in text.casefold():
                continue
            p["photos"] = ["/assets/" + PHOTOS[url] if url in PHOTOS else url
                           for url in p["photos"] if url.startswith("https://")]
            p["total"] = p["price_per_night"] * (filters["check_out"]-filters["check_in"]).days
            if property_id is not None:
                p["reviews"] = cur.execute(REVIEWS + " WHERE b.property_id=%s", (property_id,)).fetchall()
            items.append(p)
        return items


@app.get("/api/search")
def search(filters=Depends(stay)):
    if filters["error"]:
        raise HTTPException(422, filters["error"])
    return {"results": listings(filters)}


@app.get("/")
@app.get("/property/{property_id}")
def catalog(property_id: int | None = None, filters=Depends(stay)):
    if filters["error"]:
        return page("catalog", items=[], f=filters, today=date.today(), query="", detail=False)
    items = listings(filters, property_id)
    if property_id is not None and not items:
        raise HTTPException(404, "Жильё не найдено")
    return page("catalog", items=items, f=filters, today=date.today(),
                query=urlencode({k: v for k, v in filters.items() if k != "error"}),
                detail=property_id is not None)


class Booking(BaseModel):
    property_id: int = Field(gt=0, le=2147483647)
    check_in: date
    check_out: date
    guests: int = Field(gt=0, le=100)


def local_action(request: Request):
    if request.headers.get("X-Sutoch") != "demo" or request.headers.get("Sec-Fetch-Site") == "cross-site":
        raise HTTPException(403, "Выполните действие на сайте")


@app.post("/api/bookings", status_code=201, dependencies=[Depends(local_action)])
def create(data: Booking):
    if data.check_in < date.today() or data.check_in >= data.check_out:
        raise HTTPException(422, "Проверьте даты заезда и выезда")
    with connect() as db:
        bid, status, total = BookingService(db).create(
            data.property_id, GUEST_ID, data.guests, data.check_in, data.check_out)
        host = db.execute("SELECT host_id FROM properties WHERE id=%s", (data.property_id,)).fetchone()[0]
        return dict(id=bid, status=status, total=str(total), host_id=host)


@app.get("/api/host/dashboard")
def dashboard(host_id: int = 1):
    with connect() as db, db.cursor(row_factory=dict_row) as cur:
        hosts = cur.execute("SELECT id, first_name, last_name FROM users WHERE role='host' ORDER BY id").fetchall()
        if host_id not in {h["id"] for h in hosts}:
            raise HTTPException(404, "Хозяин не найден")
        rows, totals = host_report(db, host_id)
        messages = cur.execute("""
            SELECT m.message_text,u.first_name,p.title FROM messages m
            JOIN chats c ON c.id=m.chat_id JOIN properties p ON p.id=c.property_id
            JOIN users u ON u.id=m.sender_id WHERE c.host_id=%s ORDER BY m.id DESC
        """, (host_id,)).fetchall()
        reviews = cur.execute(REVIEWS + " JOIN properties p ON p.id=b.property_id WHERE p.host_id=%s",
                              (host_id,)).fetchall()
        editable = [r[0] for r in db.execute('''
            SELECT b.id FROM bookings b JOIN properties p ON p.id=b.property_id
            WHERE p.host_id=%s AND b.guest_id=%s AND b.status IN ('pending','confirmed')
        ''', (host_id, GUEST_ID))]
        return dict(editable=editable, hosts=hosts, host_id=host_id, bookings=rows, totals=totals, messages=messages,
                    reviews=reviews, confirmed=sum(t[2] for t in totals), amount=sum(t[3] for t in totals))


@app.get("/host")
def host(host_id: int = 1):
    return page("host", **dashboard(host_id))


@app.post("/api/bookings/{bid}/{action}", dependencies=[Depends(local_action)])
def change(bid: int, action: Literal["confirm", "cancel"], host_id: int):
    with connect() as db, db.transaction():
        row = db.execute("""
            SELECT b.id FROM bookings b JOIN properties p ON b.property_id=p.id
            WHERE b.id=%s AND p.host_id=%s AND b.guest_id=%s FOR UPDATE OF b
        """, (bid, host_id, GUEST_ID)).fetchone()
        if not row:
            raise HTTPException(404, "Нет такой заявки демонстрационного гостя у этого хозяина")
        service = BookingService(db)
        if action == "confirm":
            service.confirm(bid)
        else:
            service.cancel(bid)
    return {"ok": True}
