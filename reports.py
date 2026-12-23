"""Брони хозяина и сводка подтверждённых сумм по каждому объекту."""

import argparse
import csv
import os
import sys
from decimal import Decimal
from pathlib import Path

import psycopg
from dotenv import load_dotenv


BOOKINGS_SQL = """
    SELECT b.id, p.title, u.first_name, b.guests_count,
           b.check_in_date, b.check_out_date, b.status, b.total_price
    FROM bookings b
    JOIN properties p ON p.id = b.property_id
    JOIN users u ON u.id = b.guest_id
    WHERE p.host_id = %s
    ORDER BY b.id DESC
"""

# Фильтр статуса в ON сохраняет объекты без подтверждённых броней.
TOTALS_SQL = """
    SELECT p.id, p.title, COUNT(b.id), COALESCE(SUM(b.total_price), 0)
    FROM properties p
    LEFT JOIN bookings b ON p.id = b.property_id AND b.status = 'confirmed'
    WHERE p.host_id = %s
    GROUP BY p.id, p.title
    ORDER BY p.id
"""

TOTAL_HEADERS = ["ID", "Объект", "Подтверждено", "Сумма, ₽"]


def money(value: Decimal) -> str:
    return f"{value:,.2f}".removesuffix(".00").replace(",", " ").replace(".", ",") + " ₽"


def print_table(headers: list[str], rows: list[tuple]) -> None:
    cells = [[str(c) for c in r] for r in rows]
    widths = [max(map(len, column)) for column in zip(headers, *cells)]
    line = "  ".join(h.ljust(w) for h, w in zip(headers, widths))
    print(line)
    print("-" * len(line))
    for row in cells:
        print("  ".join(cell.ljust(w) for cell, w in zip(row, widths)))


def host_report(conn: psycopg.Connection, host_id: int) -> tuple[list[tuple], list[tuple]]:
    """Оба отчёта используют один снимок БД даже при параллельной отмене."""
    with conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        bookings = conn.execute(BOOKINGS_SQL, (host_id,)).fetchall()
        totals = conn.execute(TOTALS_SQL, (host_id,)).fetchall()
    return bookings, totals


def show_report(conn: psycopg.Connection, host_id: int) -> list[tuple]:
    bookings, totals = host_report(conn, host_id)
    print(f"Хозяин №{host_id} · Все бронирования")
    if not totals:
        print("У этого хозяина нет объектов.")
        return totals
    if bookings:
        print_table(
            ["ID", "Объект", "Гость", "Чел.", "Заезд", "Выезд", "Статус", "Стоимость"],
            [(*row[:-1], money(row[-1])) for row in bookings],
        )
    else:
        print("Бронирований пока нет.")
    print("\nПодтверждённые брони по объектам")
    print_table(TOTAL_HEADERS, [(*row[:-1], money(row[-1])) for row in totals])
    return totals


def export_totals(path: Path, totals: list[tuple]) -> None:
    """Сводка с разделителем для русской локали Excel. Существующий файл сохраняем."""
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream, delimiter=";")
        writer.writerow(TOTAL_HEADERS)
        for pid, title, count, amount in totals:
            if title.lstrip().startswith(("=", "+", "-", "@")):
                title = "'" + title
            writer.writerow([pid, title, count, f"{amount:.2f}".replace(".", ",")])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", type=int, required=True, help="ID хозяина")
    parser.add_argument("--csv", type=Path, help="сохранить сводку в новый CSV-файл")
    args = parser.parse_args()
    if args.host < 1:
        parser.error("ID хозяина должен быть положительным")
    load_dotenv()
    url = os.getenv("DATABASE_URL")
    if not url:
        parser.error("Задайте DATABASE_URL в .env или запустите модуль через Docker Compose.")
    try:
        with psycopg.connect(url, autocommit=True) as conn:
            totals = show_report(conn, args.host)
        if args.csv:
            export_totals(args.csv, totals)
            print(f"Сводка сохранена в {args.csv}")
    except FileExistsError:
        print("Файл уже существует. Выберите другое имя.", file=sys.stderr)
        return 1
    except (psycopg.Error, OSError) as exc:
        print(f"Не удалось сформировать отчёт: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
