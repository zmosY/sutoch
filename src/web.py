"""Локальная версия сайта. Общая база с консолью."""
from datetime import date, timedelta
from pathlib import Path
import re
from typing import Literal
from urllib.parse import urlencode, urlsplit

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader, select_autoescape
from psycopg.rows import dict_row
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from booking_app import BookingService, CHECK_IN, SEARCH_SQL
from src import features, semantic
from reports import host_report, money
from fastapi.exceptions import RequestValidationError
from src.auth import PUBLIC_ORIGIN, connect, current_user, signed_in, guest, owner, router, same_site

app = FastAPI(title="Суточно · PostgreSQL", docs_url=None, redoc_url=None)
app.include_router(router)
app.include_router(features.router)
allowed_hosts = ["localhost", "127.0.0.1"]
if PUBLIC_ORIGIN:
    public = urlsplit(PUBLIC_ORIGIN)
    if not public.hostname or PUBLIC_ORIGIN != "https://" + public.hostname or "*" in public.hostname:
        raise ValueError("Expected an exact HTTPS origin for PUBLIC_ORIGIN")
    allowed_hosts.append(public.hostname)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)
ROOT = Path(__file__).parent / "site"
app.mount("/assets", StaticFiles(directory=ROOT / "assets"))
templates = Environment(loader=FileSystemLoader(ROOT), autoescape=select_autoescape())
templates.filters["money"] = money
templates.globals["semantic_enabled"] = semantic.ENABLED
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


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    # Не возвращаем введённые пароли в ответах валидации.
    return JSONResponse({"detail": "Проверьте заполнение полей."}, status_code=422)


@app.middleware("http")
async def privacy(request: Request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' https: data:; style-src 'self' 'unsafe-inline'; form-action 'self'; base-uri 'none'"
    return response


@app.get("/login")
@app.get("/register")
def auth_page(request: Request, user=Depends(current_user)):
    if user:
        return RedirectResponse("/host" if user["role"] == "host" else "/trips")
    return page("auth", register=request.url.path == "/register")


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
         guests: int = 2, q: str = "", ai: bool = False):
    start = check_in or max(CHECK_IN, date.today())
    end = check_out or min(start, date.max - timedelta(days=3)) + timedelta(days=3)
    error = None
    if len(q) > 100 or "\x00" in q:
        error = "Введите поисковый запрос до 100 символов без нулевых байтов."
    if start < date.today() or end <= start:
        error = "Заезд возможен с сегодняшнего дня, выезд должен быть позже заезда."
    if not 1 <= guests <= 100:
        error = "Укажите от 1 до 100 гостей."
    return dict(check_in=start, check_out=end, guests=guests, q=q.strip(), ai=ai, error=error)


# Russian stemming handles inflections. Only expand terms from this curated
# vocabulary: a river embankment alone is not evidence of a seaside listing.
CONCEPTS = (
    ("море моря морю морем побережье побережья побережью пляж пляжа пляжу пляжем пляже бухта бухты бухте бухтой",
     "море | побережье | пляж | бухта | приморский"),
    ("горы горах гор гора горе горами горный горное", "гора | горный | горнолыжный"),
    ("питер питере питера спб петербург петербурге", "петербург | спб | питер"),
    ("мск", "москва"),
    ("интернет интернетом вайфай вайфаем wifi", "wifi | интернет | (wi & fi) | вайфай"),
)
EXPANSIONS = {word: expression for words, expression in CONCEPTS for word in words.split()}
FILLER = set("хочу ищу снять сниму нужен нужна нужно жилье рядом недалеко около возле близко".split())


def catalog_query(filters):
    sql = "WITH free AS (" + SEARCH_SQL + ") " + LISTINGS + " JOIN free ON free.id=p.id"
    if not filters["q"]:
        return sql + " ORDER BY p.id", filters
    params = dict(filters)
    normalized = re.sub(r"\b(?:wi[- ]fi|вай[- ]фай)\b", "wifi", filters["q"].casefold().replace("ё", "е"))
    words = [w for w in re.findall(r"\w+", normalized) if w not in FILLER]
    params["literal"] = " ".join(w for w in words if w not in EXPANSIONS)
    parts = ["plainto_tsquery('russian', %(literal)s)"]
    for expr in dict.fromkeys(EXPANSIONS[w] for w in words if w in EXPANSIONS):
        key = f"concept{len(parts)}"
        params[key] = expr
        parts.append(f"to_tsquery('russian', %({key})s)")
    # Keep the original substring match, including partial names and addresses.
    return f"""
        WITH candidates AS ({sql}), documents AS (
            SELECT c.*, concat_ws(' ', address, title, description,
                   array_to_string(amenities, ' ')) AS search_text FROM candidates c
        ), terms AS (
            SELECT {' && '.join(parts)} AS expanded, plainto_tsquery('russian', %(q)s) AS original
        )
        SELECT d.* FROM documents d CROSS JOIN terms
        CROSS JOIN LATERAL (SELECT to_tsvector('russian', search_text) AS tokens,
                            strpos(lower(search_text), lower(%(q)s)) > 0 AS exact) matches
        WHERE exact OR tokens @@ expanded
        ORDER BY exact DESC, (tokens @@ original) DESC, ts_rank(tokens, expanded) DESC, id
    """, params


def listings(filters, property_id=None):
    if filters["error"]:
        return []
    with connect() as db, db.cursor(row_factory=dict_row) as cur:
        rows = None
        if property_id is not None:
            cur.execute(LISTINGS + " WHERE p.id=%s AND p.is_available", (property_id,))
            rows = cur.fetchall()
        elif filters["ai"] and filters["q"]:
            cur.execute(*catalog_query(dict(filters, q="")))
            rows = semantic.rank(cur, filters["q"], cur.fetchall())
            filters["fallback"] = rows is None
        if rows is None:
            cur.execute(*catalog_query(filters))
            rows = cur.fetchall()
        items = []
        for p in rows:
            p.pop("search_text", None)
            p["photos"] = ["/assets/" + PHOTOS[url] if url in PHOTOS else url
                           for url in p["photos"] if url.startswith(("https://", "/assets/"))]
            p["total"] = p["price_per_night"] * (filters["check_out"]-filters["check_in"]).days
            if property_id is not None:
                p["reviews"] = cur.execute(REVIEWS + " WHERE b.property_id=%s", (property_id,)).fetchall()
            items.append(p)
        return items


@app.get("/api/search")
def search(filters=Depends(stay)):
    if filters["error"]:
        raise HTTPException(422, filters["error"])
    items = listings(filters)
    return {"results": items, "semantic": bool(filters["ai"] and filters["q"] and not filters.get("fallback"))}


@app.get("/")
@app.get("/property/{property_id}")
def catalog(request: Request, user=Depends(current_user), property_id: int | None = None, filters=Depends(stay)):
    if filters["error"]:
        return page("catalog", user=user, back=urlencode({"next": request.url.path + "?" + request.url.query}), items=[], f=filters, today=date.today(), query="", detail=False)
    items = listings(filters, property_id)
    if property_id is not None and not items:
        raise HTTPException(404, "Жильё не найдено")
    return page("catalog", user=user, back=urlencode({"next": request.url.path + "?" + request.url.query}), items=items, f=filters, today=date.today(),
                query=urlencode({k: v for k, v in filters.items() if k not in ("error", "fallback") and v is not False}),
                detail=property_id is not None)


class Booking(BaseModel):
    property_id: int = Field(gt=0, le=2147483647)
    check_in: date
    check_out: date
    guests: int = Field(gt=0, le=100)


@app.post("/api/bookings", status_code=201, dependencies=[Depends(same_site)])
def create(data: Booking, user=Depends(guest)):
    if data.check_in < date.today() or data.check_in >= data.check_out:
        raise HTTPException(422, "Проверьте даты заезда и выезда")
    with connect() as db:
        bid, status, total = BookingService(db).create(
            data.property_id, user["id"], data.guests, data.check_in, data.check_out)
        return dict(id=bid, status=status, total=str(total))


def dashboard(host_id):
    with connect() as db, db.cursor(row_factory=dict_row) as cur:
        rows, totals = host_report(db, host_id)
        messages = cur.execute("""
            SELECT m.message_text,u.first_name,p.title FROM messages m
            JOIN chats c ON c.id=m.chat_id JOIN properties p ON p.id=c.property_id
            JOIN users u ON u.id=m.sender_id WHERE c.host_id=%s ORDER BY m.id DESC
        """, (host_id,)).fetchall()
        reviews = cur.execute(REVIEWS + " JOIN properties p ON p.id=b.property_id WHERE p.host_id=%s",
                              (host_id,)).fetchall()
        visible = {r[0]:r[1] for r in db.execute("SELECT id,is_available FROM properties WHERE host_id=%s", (host_id,))}
        return dict(visible=visible, today=date.today(), bookings=rows, totals=totals, messages=messages,
                    reviews=reviews, confirmed=sum(t[2] for t in totals), amount=sum(t[3] for t in totals))


@app.get("/api/host/dashboard")
def host_data(user=Depends(owner)):
    return dashboard(user["id"])


@app.get("/host")
def host(user=Depends(current_user)):
    if not user:
        return RedirectResponse("/login?next=/host")
    if user["role"] != "host":
        return RedirectResponse("/trips")
    return page("host", user=user, **dashboard(user["id"]))


@app.get("/trips")
def trips(user=Depends(current_user)):
    if not user:
        return RedirectResponse("/login?next=/trips")
    if user["role"] != "guest":
        return RedirectResponse("/host" if user["role"] == "host" else "/")
    with connect() as db:
        rows = db.execute("""
            SELECT b.id,p.title,u.first_name,b.guests_count,b.check_in_date,b.check_out_date,
                   b.status,b.total_price
            FROM bookings b JOIN properties p ON b.property_id=p.id
            JOIN users u ON u.id=p.host_id WHERE b.guest_id=%s ORDER BY b.id DESC
        """, (user["id"],)).fetchall()
        reviewed = {r[0] for r in db.execute("SELECT booking_id FROM reviews JOIN bookings ON bookings.id=booking_id WHERE guest_id=%s", (user["id"],))}
    return page("host", user=user, bookings=rows, reviewed=reviewed)


@app.post("/api/bookings/{bid}/{action}", dependencies=[Depends(same_site)])
def change(bid: int, action: Literal["confirm", "cancel", "complete"], user=Depends(signed_in)):
    if action in ("confirm","complete") and user["role"] != "host":
        raise HTTPException(403, "Заявку подтверждает хозяин")
    with connect() as db, db.transaction():
        row = db.execute("""
            SELECT b.id FROM bookings b JOIN properties p ON b.property_id=p.id
            WHERE b.id=%s AND ((%s::text='host' AND p.host_id=%s)
                OR (%s::text='guest' AND b.guest_id=%s)) FOR UPDATE OF b,p
        """, (bid, user["role"], user["id"], user["role"], user["id"])).fetchone()
        if not row:
            raise HTTPException(404, "Бронь не найдена")
        service = BookingService(db)
        if action == "confirm":
            service.confirm(bid)
        elif action == "complete":
            changed = db.execute("""UPDATE bookings SET status='completed'
                WHERE id=%s AND status='confirmed' AND check_out_date <= CURRENT_DATE RETURNING id""", (bid,))
            if not changed.fetchone():
                raise HTTPException(409, "Завершить подтверждённую поездку можно со дня выезда")
        else:
            service.cancel(bid)
    return {"ok": True}


@app.get("/host/new")
@app.get("/host/edit/{pid}")
def editor(pid: int | None = None, user=Depends(owner)):
    data = features.editor(user["id"], pid)
    photo = data["item"].get("photo")
    if photo in PHOTOS:
        data["item"]["photo"] = "/assets/" + PHOTOS[photo]
    return page("editor", user=user, **data)


@app.get("/messages")
def mailbox(chat: int | None = None, user=Depends(signed_in)):
    threads = features.inbox(user["id"])
    if chat is None and threads:
        chat = threads[0]["id"]
    active = next((t for t in threads if t["id"] == chat), None)
    if chat is not None and not active:
        raise HTTPException(404, "Диалог не найден")
    return page("messages", user=user, threads=threads, active=active)
