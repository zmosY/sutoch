"""Сквозной тест внутри контейнера web. Данные создаются отдельно для каждого прогона."""
import json
import secrets
import unittest
from datetime import date, timedelta
from http.cookiejar import CookieJar
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

from reports import host_report
from src.auth import connect, hasher


class Client:
    def __init__(self):
        self.jar = CookieJar()
        self.browser = build_opener(HTTPCookieProcessor(self.jar))

    def __call__(self, path, data=None, headers=None):
        req = Request('http://127.0.0.1:8000/api/' + path,
                  data=json.dumps(data).encode() if data is not None else None,
                  headers={'Content-Type': 'application/json', 'X-Sutoch': 'web', **(headers or {})})
        with self.browser.open(req, timeout=10) as response:
            return json.load(response)


class Website(unittest.TestCase):
    def denied(self, code, client, *args):
        with self.assertRaises(HTTPError) as error:
            client(*args)
        self.assertEqual(error.exception.code, code)

    def test_booking(self):
        start = date.today() + timedelta(days=30)
        end = start + timedelta(days=3)
        query = f'search?check_in={start}&check_out={end}&guests=2'
        key = secrets.token_hex(10)
        password = secrets.token_urlsafe(24)
        host_email = key + '-host@example.test'
        creds = dict(email=key + '@example.org', password=password)
        account = dict(creds, first_name='Гость')
        visitor, owner, guest = Client(), Client(), Client()
        db = connect()
        self.addCleanup(db.close)
        # Соединение остаётся открытым до завершения удалений в обратном порядке.
        self.addCleanup(db.execute, "DELETE FROM users WHERE email IN (%s,%s)", (host_email, creds['email']))
        host_id = db.execute("""
            INSERT INTO users (first_name,email,password_hash,role)
            VALUES ('Хозяин',%s,%s,'host') RETURNING id
        """, (host_email, hasher.hash(password))).fetchone()[0]
        pid = db.execute("""
            INSERT INTO properties (host_id,title,price_per_night,latitude,longitude,address,max_guests)
            VALUES (%s,'Тест',7500,0,0,'Тест',2) RETURNING id
        """, (host_id,)).fetchone()[0]
        self.addCleanup(db.execute, "DELETE FROM properties WHERE id=%s", (pid,))
        body = dict(property_id=pid, guests=2, check_in=str(start), check_out=str(end))
        self.denied(401, visitor, 'bookings', body)
        self.denied(401, visitor, 'host/dashboard')
        self.denied(422, visitor, 'auth/register', dict(account, role='host'))
        self.denied(403, visitor, 'auth/register', account, {'Origin': 'https://other.invalid'})
        self.assertEqual(guest('auth/register', account)['role'], 'guest')
        self.denied(409, visitor, 'auth/register', dict(account, email=creds['email'].upper()))
        self.denied(401, visitor, 'auth/login', dict(creds, password='wrong'))
        self.denied(403, guest, 'host/dashboard')
        owner('auth/login', dict(email=host_email, password=password))
        self.denied(403, owner, 'bookings', body)
        self.assertIn(pid, [p['id'] for p in visitor(query)['results']])
        self.denied(422, guest, 'bookings', dict(body, guests=6))
        bid = guest('bookings', body)['id']
        self.addCleanup(db.execute, "DELETE FROM bookings WHERE id=%s AND property_id=%s", (bid, pid))
        self.addCleanup(db.execute, """UPDATE bookings SET status='cancelled'
            WHERE id=%s AND property_id=%s AND status IN ('pending','confirmed')""", (bid, pid))
        self.assertNotIn(pid, [p['id'] for p in visitor(query)['results']])
        self.denied(409, guest, 'bookings', body)
        self.denied(403, guest, f'bookings/{bid}/confirm', {})
        self.assertEqual(owner('host/dashboard?host_id=1')['bookings'][0][0], bid)
        owner(f'bookings/{bid}/confirm', {})
        self.assertEqual(host_report(db, host_id)[1][0][3], 22500)
        guest('auth/logout', {})
        self.denied(401, guest, f'bookings/{bid}/cancel', {})
        guest('auth/login', creds)
        guest(f'bookings/{bid}/cancel', {})
        self.assertEqual(host_report(db, host_id)[1][0][3], 0)
        self.assertIn(pid, [p['id'] for p in visitor(query)['results']])
