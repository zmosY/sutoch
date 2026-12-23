"""Сквозной тест на тестовой базе. Запуск внутри контейнера web."""
import json
import unittest
from datetime import date, timedelta
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from src.web import connect
from reports import host_report


def request(path, data=None):
    req = Request('http://127.0.0.1:8000/api/' + path,
                  data=json.dumps(data).encode() if data is not None else None,
                  headers={'Content-Type': 'application/json', 'X-Sutoch': 'demo'})
    with urlopen(req, timeout=8) as response:
        return json.load(response)


class Website(unittest.TestCase):
    def test_booking(self):
        start = date.today() + timedelta(days=1500)
        end = start + timedelta(days=3)
        query = f'search?check_in={start}&check_out={end}&guests=2'
        body = dict(property_id=1, guests=2, check_in=str(start), check_out=str(end))
        with connect() as db:
            before = host_report(db, 1)
            self.assertIn(1, [p['id'] for p in request(query)['results']])
            with self.assertRaises(HTTPError) as invalid:
                request('bookings', dict(body, guests=6))
            self.assertEqual(invalid.exception.code, 422)
            bid = request('bookings', body)['id']
            try:
                self.assertNotIn(1, [p['id'] for p in request(query)['results']])
                with self.assertRaises(HTTPError) as conflict:
                    request('bookings', body)
                self.assertEqual(conflict.exception.code, 409)
                with self.assertRaises(HTTPError) as foreign:
                    request(f'bookings/{bid}/confirm?host_id=2', {})
                self.assertEqual(foreign.exception.code, 404)
                request(f'bookings/{bid}/confirm?host_id=1', {})
                self.assertEqual(host_report(db, 1)[1][0][3], before[1][0][3] + 22500)
                request(f'bookings/{bid}/cancel?host_id=1', {})
                self.assertEqual(host_report(db, 1)[1], before[1])
                self.assertIn(1, [p['id'] for p in request(query)['results']])
            finally:
                if db.execute(
                    "SELECT 1 FROM bookings WHERE id=%s AND status IN ('pending','confirmed')",
                    (bid,)).fetchone():
                    db.execute("CALL cancel_booking(%s)", (bid,))
                db.execute("DELETE FROM bookings WHERE id=%s AND status='cancelled'", (bid,))
            self.assertEqual(host_report(db, 1), before)
