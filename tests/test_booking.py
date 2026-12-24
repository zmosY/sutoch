"""Интеграционные проверки на отдельной БД с данными sql/start_data.sql."""

import csv
import os
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

import psycopg

from booking_app import BookingService, CHECK_IN, CHECK_OUT, run_scenario
from reports import export_totals, host_report


@unittest.skipUnless(os.getenv("DATABASE_URL"), "Задайте DATABASE_URL тестовой базы")
class BookingTests(unittest.TestCase):
    def setUp(self):
        self.db = self.connect()
        self.svc = BookingService(self.db)
        self.addCleanup(self.svc.cleanup)

    def connect(self):
        conn = psycopg.connect(os.environ["DATABASE_URL"], autocommit=True)
        self.addCleanup(conn.close)
        conn.execute("SET statement_timeout = '10s'")
        return conn

    def test_scenario_repeated_and_clean(self):
        before = host_report(self.db, 1)
        for _ in range(2):
            out = StringIO()
            with redirect_stdout(out):
                self.assertTrue(run_scenario(self.svc))
            self.assertIn("23P01", out.getvalue())
            self.assertEqual(host_report(self.db, 1), before)

    def test_report_filters_and_csv(self):
        rows, totals = host_report(self.db, 1)
        self.assertEqual(len(rows), 2)
        self.assertEqual(totals[0][2:], (1, 37500))
        rows, totals = host_report(self.db, 2)
        other_before = rows, totals
        self.assertTrue(all(row[6] == "completed" for row in rows))
        self.assertGreaterEqual(len(totals), 1)
        self.assertTrue(all(t[2:] == (0, 0) for t in totals))
        self.assertEqual(totals[0][2:], (0, 0))

        bid, status, amount = self.svc.create(1, 5, 2, CHECK_IN, CHECK_OUT)
        self.assertEqual((status, amount), ("pending", 22500))
        self.assertEqual(host_report(self.db, 1)[1][0][2:], (1, 37500))
        self.svc.confirm(bid)
        rows, totals = host_report(self.db, 1)
        self.assertEqual(totals[0][2:], (2, 60000))
        self.assertEqual(host_report(self.db, 2), other_before)
        with tempfile.TemporaryDirectory() as folder:
            filename = Path(folder) / "summary.csv"
            export_totals(filename, totals)
            with filename.open(encoding="utf-8-sig", newline="") as stream:
                self.assertEqual(list(csv.reader(stream, delimiter=";"))[1][2:], ["2", "60000,00"])
            with self.assertRaises(FileExistsError):
                export_totals(filename, totals)
        self.svc.cancel(bid)
        self.assertEqual(host_report(self.db, 1)[1][0][2:], (1, 37500))

    def test_capacity_and_delete_guard(self):
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.svc.create(1, 5, 5, CHECK_IN, CHECK_OUT)
        with self.assertRaises(PermissionError):
            self.svc.delete_cancelled(1)
        bid, _, _ = self.svc.create(1, 5, 2, CHECK_IN, CHECK_OUT)
        with self.assertRaises(LookupError):
            self.svc.delete_cancelled(bid)
        self.svc.cancel(bid)
        self.svc.delete_cancelled(bid)
        self.assertIsNone(self.svc.get(bid))

    def test_concurrent_bookings(self):
        """Второй гость ждёт фиксации первой транзакции, затем получает 23P01."""
        other = BookingService(self.connect())
        self.addCleanup(other.cleanup)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.db.transaction():
                self.svc.create(1, 5, 2, CHECK_IN, CHECK_OUT)
                second = pool.submit(other.create, 1, 6, 1, CHECK_IN, CHECK_OUT)
                deadline = time.monotonic() + 5
                while not self.db.execute(
                    "SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))",
                    (other.conn.info.backend_pid,),
                ).fetchone()[0]:
                    if time.monotonic() > deadline or second.done():
                        self.fail("Вторая заявка не дождалась первой транзакции")
                    time.sleep(0.02)
            with self.assertRaises(psycopg.errors.ExclusionViolation):
                second.result(timeout=5)
        self.assertEqual(len(host_report(self.db, 1)[0]), 3)
