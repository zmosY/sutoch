"""Объявления, отзывы и переписка. Права определяет сессия."""
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from psycopg.rows import dict_row
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, TypeAdapter, ValidationError

from src.auth import connect, guest, owner, same_site, signed_in

router = APIRouter(prefix="/api")
write = [Depends(same_site)]
COVERS = [f"/assets/{i}.jpg" for i in (0,5,7,8,4,6,9,2,13,15,17,1,18,11,14,12,10)]


class Form(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Listing(Form):
    title: str = Field(min_length=2, max_length=150)
    address: str = Field(min_length=3, max_length=250)
    description: str = Field(default="", max_length=2500)
    type: Literal["apartment", "house", "room"]
    price_per_night: Decimal = Field(gt=0, max_digits=10, decimal_places=2)
    max_guests: int = Field(ge=1, le=100)
    latitude: Decimal = Field(ge=-90, le=90)
    longitude: Decimal = Field(ge=-180, le=180)
    photo: str = Field(max_length=1500)
    amenities: list[int] = Field(max_length=30)
    is_available: bool


def own(db, pid, uid):
    if not db.execute("SELECT id FROM properties WHERE id=%s AND host_id=%s FOR UPDATE",
                      (pid, uid)).fetchone():
        raise HTTPException(404, "Объявление не найдено")


def editor(uid, pid):
    with connect() as db, db.cursor(row_factory=dict_row) as cur:
        item = {}
        selected = []
        if pid is not None:
            item = cur.execute("SELECT * FROM properties WHERE id=%s AND host_id=%s",
                               (pid, uid)).fetchone()
            if not item:
                raise HTTPException(404, "Объявление не найдено")
            selected = [r[0] for r in db.execute(
                "SELECT amenity_id FROM property_amenities WHERE property_id=%s", (pid,))]
            photo = db.execute("SELECT photo_url FROM property_photos WHERE property_id=%s ORDER BY sort_order LIMIT 1",
                               (pid,)).fetchone()
            item["photo"] = photo[0] if photo else COVERS[0]
        return dict(item=item, selected=selected, covers=COVERS,
                    choices=cur.execute("SELECT * FROM amenities ORDER BY name").fetchall())


@router.post("/properties", dependencies=write)
@router.post("/properties/{pid}", dependencies=write)
def save(data: Listing, pid: int | None = None, user=Depends(owner)):
    if data.photo not in COVERS:
        try:
            url = TypeAdapter(HttpUrl).validate_python(data.photo)
        except ValidationError:
            raise HTTPException(422, "Проверьте ссылку на фото")
        if url.scheme != "https" or url.username or url.password:
            raise HTTPException(422, "Нужна публичная HTTPS-ссылка на фото")
    values = data.model_dump()
    values["uid"] = user["id"]
    values["pid"] = pid
    with connect() as db, db.transaction():
        if pid is None:
            pid = db.execute("""
                INSERT INTO properties (host_id,title,address,description,type,price_per_night,
                    max_guests,latitude,longitude,is_available)
                VALUES (%(uid)s,%(title)s,%(address)s,%(description)s,%(type)s,%(price_per_night)s,
                    %(max_guests)s,%(latitude)s,%(longitude)s,%(is_available)s) RETURNING id
            """, values).fetchone()[0]
        else:
            own(db, pid, user["id"])
            db.execute("""
                UPDATE properties SET title=%(title)s,address=%(address)s,description=%(description)s,
                    type=%(type)s,price_per_night=%(price_per_night)s,max_guests=%(max_guests)s,
                    latitude=%(latitude)s,longitude=%(longitude)s,is_available=%(is_available)s
                WHERE id=%(pid)s AND host_id=%(uid)s
            """, values)
        if db.execute("SELECT 1 FROM property_photos WHERE property_id=%s AND photo_url=%s AND sort_order<>0",
                      (pid, data.photo)).fetchone():
            raise HTTPException(409, "Эта фотография уже есть в галерее")
        db.execute("""INSERT INTO property_photos(property_id,photo_url,sort_order) VALUES (%s,%s,0)
                      ON CONFLICT(property_id,sort_order) DO UPDATE SET photo_url=excluded.photo_url""",
                   (pid, data.photo))
        db.execute("DELETE FROM property_amenities WHERE property_id=%s", (pid,))
        db.execute("""INSERT INTO property_amenities SELECT %s,id FROM amenities WHERE id=ANY(%s)""",
                   (pid, data.amenities))
        return {"id": pid}


@router.post("/properties/{pid}/delete", dependencies=write)
def remove(pid: int, user=Depends(owner)):
    with connect() as db, db.transaction():
        own(db, pid, user["id"])
        if db.execute("""SELECT 1 FROM bookings WHERE property_id=%s
                         UNION ALL SELECT 1 FROM chats WHERE property_id=%s""", (pid, pid)).fetchone():
            raise HTTPException(409, "Есть брони или переписка. Снимите отметку «Опубликовано» и сохраните объявление.")
        db.execute("DELETE FROM properties WHERE id=%s AND host_id=%s", (pid, user["id"]))
    return {"ok": True}


class Review(Form):
    location: int = Field(ge=1, le=10)
    cleanliness: int = Field(ge=1, le=10)
    value: int = Field(ge=1, le=10)
    comment: str = Field(min_length=1, max_length=2000)


@router.post("/reviews/{bid}", dependencies=write)
def review(bid: int, data: Review, user=Depends(guest)):
    with connect() as db, db.transaction():
        row = db.execute("SELECT status FROM bookings WHERE id=%s AND guest_id=%s FOR SHARE",
                         (bid, user["id"])).fetchone()
        if not row:
            raise HTTPException(404, "Бронь не найдена")
        if row[0] != "completed":
            raise HTTPException(409, "Поездка ещё не завершена")
        inserted = db.execute("""
            INSERT INTO reviews(booking_id,rating_location,rating_cleanliness,rating_value,comment)
            VALUES (%s,%s,%s,%s,%s) ON CONFLICT (booking_id) DO NOTHING RETURNING id
        """, (bid, data.location, data.cleanliness, data.value, data.comment)).fetchone()
        if not inserted:
            raise HTTPException(409, "У этой поездки уже есть отзыв")
        return {"id": inserted[0]}


class Message(Form):
    text: str = Field(min_length=1, max_length=2000)


def inbox(uid):
    with connect() as db, db.cursor(row_factory=dict_row) as cur:
        return cur.execute("""
            SELECT c.id,p.title,u.first_name,
                (SELECT count(*) FROM messages WHERE chat_id=c.id AND sender_id<>%s AND NOT is_read) AS unread
            FROM chats c JOIN properties p ON p.id=c.property_id
            JOIN users u ON u.id=CASE WHEN c.host_id=%s THEN c.guest_id ELSE c.host_id END
            WHERE %s IN (c.guest_id,c.host_id)
            ORDER BY (SELECT max(id) FROM messages WHERE chat_id=c.id) DESC NULLS LAST
        """, (uid, uid, uid)).fetchall()


@router.post("/contact/{pid}", dependencies=write)
def contact(pid: int, data: Message, user=Depends(guest)):
    with connect() as db, db.transaction():
        row = db.execute("""SELECT host_id FROM properties WHERE id=%s AND is_available FOR SHARE""",
                         (pid,)).fetchone()
        if not row:
            raise HTTPException(404, "Объявление недоступно")
        cid = db.execute("""
            INSERT INTO chats(property_id,host_id,guest_id) VALUES (%s,%s,%s)
            ON CONFLICT (property_id,guest_id) DO UPDATE SET guest_id=excluded.guest_id RETURNING id
        """, (pid, row[0], user["id"])).fetchone()[0]
        send(db, cid, user["id"], data.text)
        return {"id": cid}


def member(db, cid, uid):
    if not db.execute("SELECT 1 FROM chats WHERE id=%s AND %s IN (guest_id,host_id)",
                      (cid, uid)).fetchone():
        raise HTTPException(404, "Диалог не найден")


def send(db, cid, uid, text):
    db.execute("INSERT INTO messages(chat_id,sender_id,message_text) VALUES (%s,%s,%s)", (cid, uid, text))


@router.post("/chats/{cid}", dependencies=write)
def reply(cid: int, data: Message, user=Depends(signed_in)):
    with connect() as db, db.transaction():
        member(db, cid, user["id"])
        send(db, cid, user["id"], data.text)
    return {"ok": True}


@router.get("/chats/{cid}")
def messages(cid: int, after: int = 0, user=Depends(signed_in)):
    with connect() as db, db.cursor(row_factory=dict_row) as cur:
        member(db, cid, user["id"])
        return cur.execute("""SELECT id,sender_id=%s AS mine,message_text,created_at FROM messages
                              WHERE chat_id=%s AND id>%s ORDER BY id""", (user["id"], cid, after)).fetchall()


@router.post("/chats/{cid}/read", dependencies=write)
def read(cid: int, through: int, user=Depends(signed_in)):
    with connect() as db:
        member(db, cid, user["id"])
        db.execute("UPDATE messages SET is_read=true WHERE chat_id=%s AND sender_id<>%s AND id<=%s AND NOT is_read",
                   (cid, user["id"], through))
    return {"ok": True}


@router.get("/unread")
def unread(user=Depends(signed_in)):
    with connect() as db:
        count = db.execute("""
            SELECT count(*) FROM messages m JOIN chats c ON c.id=m.chat_id
            WHERE %s IN (c.guest_id,c.host_id) AND m.sender_id<>%s AND NOT m.is_read
        """, (user["id"], user["id"])).fetchone()[0]
        return {"count": count}
