"""Сквозной тест внутри контейнера web. Данные создаются отдельно для каждого прогона."""
import json
import secrets
import unittest
from datetime import date, timedelta
from http.cookiejar import CookieJar, DefaultCookiePolicy
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import HTTPCookieProcessor, Request, build_opener

from reports import host_report
from src.auth import PUBLIC_ORIGIN, connect, hasher
from src.semantic import ENABLED


class Client:
    def __init__(self):
        # TLS завершается на прокси Codespaces. Внутри тестового контейнера
        # только loopback-запросы к серверу на порту 8000 имитируют этот прокси.
        self.jar = CookieJar(DefaultCookiePolicy(secure_protocols=("https", "http")))
        self.browser = build_opener(HTTPCookieProcessor(self.jar))

    def __call__(self, path, data=None, headers=None):
        origin = PUBLIC_ORIGIN or 'http://127.0.0.1:8000'
        req = Request('http://127.0.0.1:8000/api/' + path,
                      data=json.dumps(data).encode() if data is not None else None,
                      headers={'Content-Type': 'application/json', 'X-Sutoch': 'web',
                               'Origin': origin, **(headers or {})})
        with self.browser.open(req, timeout=10) as response:
            if PUBLIC_ORIGIN and path in ('auth/register', 'auth/login'):
                assert 'Secure' in response.headers['Set-Cookie']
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
            VALUES (%s,'Студия у бухты',7500,0,0,'Тест',2) RETURNING id
        """, (host_id,)).fetchone()[0]
        self.addCleanup(db.execute, "DELETE FROM properties WHERE id=%s", (pid,))
        body = dict(property_id=pid, guests=2, check_in=str(start), check_out=str(end))
        self.denied(401, visitor, 'bookings', body)
        self.denied(401, visitor, 'host/dashboard')
        self.denied(422, visitor, 'auth/register', dict(account, role='admin'))
        self.denied(403, visitor, 'auth/register', account, {'Origin': 'https://other.invalid'})
        self.assertEqual(guest('auth/register', account)['role'], 'guest')
        self.denied(409, visitor, 'auth/register', dict(account, email=creds['email'].upper()))
        self.denied(401, visitor, 'auth/login', dict(creds, password='wrong'))
        self.denied(403, guest, 'host/dashboard')
        owner('auth/login', dict(email=host_email, password=password))
        self.denied(403, owner, 'bookings', body)
        self.assertIn(pid, [p['id'] for p in visitor(query)['results']])
        seaside = query + '&q=' + quote('Ищу студию у моря')
        self.assertIn(pid, [p['id'] for p in visitor(seaside)['results']])
        self.assertNotIn(pid, [p['id'] for p in visitor(seaside + quote(' с камином'))['results']])
        semantic = seaside + '&ai=1'
        result = visitor(semantic)
        self.assertEqual(result['semantic'], ENABLED)
        if ENABLED:
            self.assertLessEqual(len(result['results']), 3)
            self.assertTrue(db.execute("""
                SELECT vector_dims(embedding)=1536 AND vector_norm(embedding)>0
                FROM property_embeddings WHERE property_id=%s""", (pid,)).fetchone()[0])
            db.execute("UPDATE properties SET description='Тихая бухта' WHERE id=%s", (pid,))
            visitor(semantic)
            self.assertIn('Тихая бухта', db.execute(
                'SELECT document_text FROM property_embeddings WHERE property_id=%s', (pid,)).fetchone()[0])
        self.denied(422, guest, 'bookings', dict(body, guests=6))
        bid = guest('bookings', body)['id']
        self.addCleanup(db.execute, "DELETE FROM bookings WHERE id=%s AND property_id=%s", (bid, pid))
        self.addCleanup(db.execute, """UPDATE bookings SET status='cancelled'
            WHERE id=%s AND property_id=%s AND status IN ('pending','confirmed')""", (bid, pid))
        self.assertNotIn(pid, [p['id'] for p in visitor(query)['results']])
        self.assertNotIn(pid, [p['id'] for p in visitor(seaside)['results']])
        self.assertNotIn(pid, [p['id'] for p in visitor(semantic)['results']])
        self.denied(409, guest, 'bookings', body)
        self.denied(403, guest, f'bookings/{bid}/confirm', {})
        self.assertEqual(owner('host/dashboard?host_id=1')['bookings'][0][0], bid)
        review = dict(location=9, cleanliness=8, value=9, comment='Отлично')
        self.denied(409, guest, f'reviews/{bid}', review)
        owner(f'bookings/{bid}/confirm', {})
        self.denied(409, owner, f'bookings/{bid}/complete', {})
        self.assertEqual(host_report(db, host_id)[1][0][3], 22500)
        guest('auth/logout', {})
        self.denied(401, guest, f'bookings/{bid}/cancel', {})
        guest('auth/login', creds)
        guest(f'bookings/{bid}/cancel', {})
        self.assertEqual(host_report(db, host_id)[1][0][3], 0)
        self.assertIn(pid, [p['id'] for p in visitor(query)['results']])

    def test_listing_and_private_chat(self):
        db = connect()
        self.addCleanup(db.close)
        host, guest, outsider = Client(), Client(), Client()
        for client, role in [(host, 'host'), (guest, 'guest'), (outsider, 'host')]:
            email = secrets.token_hex(10) + '@example.org'
            result = client('auth/register', dict(first_name='Тест', role=role, email=email,
                                                  password=secrets.token_urlsafe(24)))
            self.addCleanup(db.execute, 'DELETE FROM users WHERE email=%s', (email,))
            self.assertEqual(result['role'], role)
        data = dict(title='Тестовая студия', address='Казань, ул. Баумана',
                    type='apartment', price_per_night=4200, max_guests=3,
                    latitude=55.79, longitude=49.12, photo='/assets/7.jpg',
                    is_available=True, amenities=[])
        self.denied(403, guest, 'properties', data)
        pid = host('properties', data)['id']
        self.addCleanup(db.execute, 'DELETE FROM properties WHERE id=%s', (pid,))
        url = f'properties/{pid}'
        self.denied(404, outsider, url, data)
        self.denied(404, outsider, url + '/delete', {})
        host(url, dict(data, price_per_night=5555))
        self.assertEqual(db.execute('SELECT price_per_night FROM properties WHERE id=%s', (pid,)).fetchone()[0], 5555)
        chat = guest(f'contact/{pid}', dict(text='Свободно?'))['id']
        self.addCleanup(db.execute, 'DELETE FROM chats WHERE id=%s', (chat,))
        self.denied(404, outsider, f'chats/{chat}')
        self.denied(404, outsider, f'chats/{chat}', dict(text='Нет'))
        self.assertEqual(host('unread')['count'], 1)
        last = host(f'chats/{chat}')[-1]['id']
        host(f'chats/{chat}/read?through={last}', {})
        self.assertEqual(host('unread')['count'], 0)
        host(f'chats/{chat}', dict(text='Да'))
        self.assertEqual([m['mine'] for m in guest(f'chats/{chat}')], [True, False])
        self.denied(409, host, url + '/delete', {})
        host(url, dict(data, is_available=False))
        self.assertNotIn(pid, [p['id'] for p in guest('search')['results']])
        fresh = host('properties', data)['id']
        self.addCleanup(db.execute, 'DELETE FROM properties WHERE id=%s', (fresh,))
        host(f'properties/{fresh}/delete', {})
        self.assertIsNone(db.execute('SELECT 1 FROM properties WHERE id=%s', (fresh,)).fetchone())
