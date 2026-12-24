"""Учётные записи и серверные сессии локального сайта."""
from typing import Literal
import getpass
import hashlib
import os
import secrets
import sys
import time
from collections import defaultdict, deque
from threading import Lock

import psycopg
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError
from email_validator import EmailNotValidError, validate_email
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from psycopg.rows import dict_row
from pydantic import BaseModel, ConfigDict, Field, SecretStr

COOKIE = "sutoch_session"
PUBLIC_ORIGIN = os.getenv("PUBLIC_ORIGIN", "").rstrip("/")
LIFETIME = 12 * 3600
hasher = PasswordHasher()
dummy = hasher.hash(secrets.token_urlsafe(32))
attempts = defaultdict(deque)
lock = Lock()


def connect():
    return psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=4, autocommit=True)


def initialize():
    with connect() as db, db.transaction():
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS users_email_ci ON users (lower(email))")
        db.execute("""
            CREATE TABLE IF NOT EXISTS web_sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expires_at TIMESTAMPTZ NOT NULL
            )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS web_sessions_user ON web_sessions(user_id)")
        db.execute("DELETE FROM web_sessions WHERE expires_at <= now()")


def same_site(request: Request):
    origin = request.headers.get("origin")
    if (request.headers.get("X-Sutoch") != "web"
            or request.headers.get("Sec-Fetch-Site") == "cross-site"
            or (origin and origin != (PUBLIC_ORIGIN or str(request.base_url).rstrip("/")))):
        raise HTTPException(403, "Выполните действие на сайте")


router = APIRouter(prefix="/api/auth", dependencies=[Depends(same_site)])


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def current_user(request: Request):
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    with connect() as db, db.cursor(row_factory=dict_row) as cur:
        return cur.execute("""
            SELECT u.id, u.first_name, u.email, u.role FROM users u
            JOIN web_sessions s ON s.user_id=u.id
            WHERE s.token_hash=%s AND s.expires_at>now() AND u.password_hash <> 'disabled'
        """, (digest(token),)).fetchone()


def signed_in(user=Depends(current_user)):
    if not user:
        raise HTTPException(401, "Войдите в аккаунт")
    return user


def guest(user=Depends(signed_in)):
    if user["role"] != "guest":
        raise HTTPException(403, "Бронировать жильё может только гость")
    return user


def owner(user=Depends(signed_in)):
    if user["role"] != "host":
        raise HTTPException(403, "Раздел доступен только хозяину")
    return user


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(max_length=255)
    password: SecretStr = Field(max_length=128)


class Registration(Credentials):
    role: Literal["guest", "host"] = "guest"
    first_name: str = Field(max_length=100)


def throttle(request):
    # Один процесс Uvicorn на локальной машине.
    now = time.monotonic()
    with lock:
        recent = attempts[request.client.host]
        while recent and recent[0] < now - 60:
            recent.popleft()
        if len(recent) >= 20:
            raise HTTPException(429, "Много попыток. Подождите минуту.")
        recent.append(now)


def token_response(db, uid, request, response):
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM web_sessions WHERE expires_at<=now() OR token_hash=%s",
               (digest(request.cookies.get(COOKIE, "")),))
    db.execute("""INSERT INTO web_sessions VALUES (%s,%s,now()+make_interval(secs=>%s))""",
               (digest(token), uid, LIFETIME))
    response.set_cookie(COOKIE, token, max_age=LIFETIME, httponly=True,
                        secure=PUBLIC_ORIGIN.startswith("https://") or request.url.scheme == "https",
                        samesite="lax")


@router.post("/register", status_code=201)
def register(data: Registration, request: Request, response: Response):
    throttle(request)
    name = data.first_name.strip()
    password = data.password.get_secret_value()
    if not name or len(password) < 12:
        raise HTTPException(422, "Укажите имя и пароль от 12 символов.")
    try:
        email = validate_email(data.email.strip(), check_deliverability=False).normalized.lower()
    except EmailNotValidError:
        raise HTTPException(422, "Проверьте адрес электронной почты.")
    with connect() as db, db.transaction():
        row = db.execute("""
            INSERT INTO users (first_name,email,password_hash,role)
            VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id
        """, (name, email, hasher.hash(password), data.role)).fetchone()
        if not row:
            raise HTTPException(409, "Не удалось создать аккаунт. Попробуйте войти.")
        token_response(db, row[0], request, response)
    return {"role": data.role}


@router.post("/login")
def login(data: Credentials, request: Request, response: Response):
    throttle(request)
    with connect() as db, db.transaction():
        row = db.execute("""SELECT id,password_hash,role FROM users
                            WHERE lower(email)=%s FOR SHARE""", (data.email.strip().lower(),)).fetchone()
        enabled = row and row[1] != "disabled"
        try:
            valid = hasher.verify(row[1] if enabled else dummy, data.password.get_secret_value())
        except (VerificationError, InvalidHashError):
            valid = False
        if not enabled or not valid:
            raise HTTPException(401, "Неверная почта или пароль.")
        token_response(db, row[0], request, response)
        return {"role": row[2]}


@router.post("/logout")
def logout(request: Request, response: Response):
    with connect() as db:
        db.execute("DELETE FROM web_sessions WHERE token_hash=%s",
                   (digest(request.cookies.get(COOKIE, "")),))
    response.delete_cookie(COOKIE)
    return {"ok": True}


def set_password(email):
    password = getpass.getpass("Новый пароль: ") if sys.stdin.isatty() else sys.stdin.readline().rstrip("\r\n")
    if not 12 <= len(password) <= 128:
        raise SystemExit("Пароль должен содержать от 12 до 128 символов")
    if sys.stdin.isatty() and password != getpass.getpass("Повторите пароль: "):
        raise SystemExit("Пароли не совпадают")
    with connect() as db, db.transaction():
        row = db.execute("UPDATE users SET password_hash=%s WHERE lower(email)=%s RETURNING id",
                         (hasher.hash(password), email.lower())).fetchone()
        if not row:
            raise SystemExit("Пользователь не найден")
        db.execute("DELETE FROM web_sessions WHERE user_id=%s", (row[0],))


if __name__ == "__main__":
    if sys.argv[1:] == ["init"]:
        initialize()
    elif len(sys.argv) == 3 and sys.argv[1] == "passwd":
        set_password(sys.argv[2])
    else:
        raise SystemExit("python -m src.auth init | passwd EMAIL")
