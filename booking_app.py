from __future__ import annotations

import argparse
import os
import sys
from datetime import date
from decimal import Decimal
from typing import Callable, TypeVar

import psycopg
from dotenv import load_dotenv

from reports import money, print_table, show_report

load_dotenv()

# Значения из сценария защиты (docs/architecture.md)
PROPERTY_ID = 1
GUEST_ID = 5
HOST_ID = 1
GUESTS = 2
CHECK_IN = date(2027, 1, 10)
CHECK_OUT = date(2027, 1, 13)
CONFLICT_IN = date(2027, 1, 12)
CONFLICT_OUT = date(2027, 1, 14)

SEARCH_SQL = """
    SELECT p.id, p.title, p.type, p.max_guests, p.price_per_night,
           p.price_per_night * (%(check_out)s::date - %(check_in)s::date) AS total
    FROM properties p
    WHERE p.is_available
      AND p.max_guests >= %(guests)s
      AND NOT EXISTS (
          SELECT 1 FROM bookings b
          WHERE b.property_id = p.id
            AND b.status IN ('pending', 'confirmed')
            AND daterange(b.check_in_date, b.check_out_date, '[)')
                && daterange(%(check_in)s::date, %(check_out)s::date, '[)')
      )
    ORDER BY p.id
"""

CREATE_SQL = """
    INSERT INTO bookings (property_id, guest_id, guests_count, check_in_date, check_out_date)
    VALUES (%(property_id)s, %(guest_id)s, %(guests_count)s, %(check_in)s, %(check_out)s)
    RETURNING id, status, total_price
"""

GET_SQL = """
    SELECT b.id, b.status, p.id, p.title, u.first_name, b.guests_count,
           b.check_in_date, b.check_out_date, b.total_price
    FROM bookings b
    JOIN properties p ON p.id = b.property_id
    JOIN users u ON u.id = b.guest_id
    WHERE b.id = %s
"""

SUMMARY_SQL = """
    SELECT count(*), coalesce(sum(b.total_price), 0)
    FROM bookings b
    JOIN properties p ON p.id = b.property_id
    WHERE p.host_id = %s AND b.status = 'confirmed'
"""

# Удаляем только отменённую запись. Проверка «создана в этом запуске» — в сервисе.
DELETE_SQL = "DELETE FROM bookings WHERE id = %s AND status = 'cancelled' RETURNING id"


def explain(e: psycopg.Error) -> str:
    """Понятное объяснение ошибки БД."""
    code = e.sqlstate
    msg = e.diag.message_primary or str(e)
    if code == "23P01":
        return ("Даты пересекаются с другой заявкой (pending или confirmed) на этом объекте. "
                "Операция откатана, выберите другие даты.")
    if code == "23514":
        return f"БД отклонила данные: {msg}"
    if code == "23503":
        return f"Связанная запись не найдена: {msg}"
    if code == "P0001":  # RAISE EXCEPTION из процедур
        return msg
    return f"Ошибка БД ({code}): {msg}"


class BookingService:
    """Операции с БД. Каждая запись выполняется в своей транзакции."""

    def __init__(self, conn: psycopg.Connection):
        self.conn = conn
        self.created_ids: set[int] = set()  # заявки, созданные в этом запуске

    def search(self, check_in: date, check_out: date, guests: int) -> list[tuple]:
        if check_in >= check_out:
            raise ValueError("Дата заезда должна быть раньше даты выезда.")
        if guests < 1:
            raise ValueError("Укажите хотя бы одного гостя.")
        return self.conn.execute(SEARCH_SQL, {"check_in": check_in, "check_out": check_out,
                                              "guests": guests}).fetchall()

    def create(self, property_id: int, guest_id: int, guests: int,
               check_in: date, check_out: date) -> tuple[int, str, Decimal]:
        params = {"property_id": property_id, "guest_id": guest_id, "guests_count": guests,
                  "check_in": check_in, "check_out": check_out}
        with self.conn.transaction():  # при ошибке автоматически ROLLBACK
            row = self.conn.execute(CREATE_SQL, params).fetchone()
        if row is None:
            raise RuntimeError("INSERT не вернул строку: проверьте RETURNING в SQL")
        booking_id, status, total = row
        self.created_ids.add(booking_id)
        return booking_id, status, total

    def get(self, booking_id: int) -> tuple | None:
        return self.conn.execute(GET_SQL, (booking_id,)).fetchone()

    def confirm(self, booking_id: int) -> None:
        with self.conn.transaction():
            self.conn.execute("CALL confirm_booking(%s)", (booking_id,))

    def cancel(self, booking_id: int) -> None:
        with self.conn.transaction():
            self.conn.execute("CALL cancel_booking(%s)", (booking_id,))

    def delete_cancelled(self, booking_id: int) -> None:
        """DELETE только отменённой заявки, созданной в текущем запуске."""
        if booking_id not in self.created_ids:
            raise PermissionError(f"Заявка №{booking_id} создана не в этом запуске, удалять её нельзя.")
        with self.conn.transaction():
            row = self.conn.execute(DELETE_SQL, (booking_id,)).fetchone()
        if row is None:
            raise LookupError(f"Заявка №{booking_id} не найдена или не отменена: сначала отмените её.")
        self.created_ids.discard(booking_id)

    def host_summary(self, host_id: int) -> tuple[int, Decimal]:
        row = self.conn.execute(SUMMARY_SQL, (host_id,)).fetchone()
        if row is None:  # агрегат всегда возвращает строку; проверка нужна для типов
            return 0, Decimal(0)
        count, total = row
        return count, Decimal(total)

    def cleanup(self) -> None:
        """Убрать за собой заявки этого запуска (отмена + удаление), ошибки не прерывают."""
        for booking_id in sorted(self.created_ids):
            for action in (self.cancel, self.delete_cancelled):
                try:
                    action(booking_id)
                except (psycopg.Error, LookupError, PermissionError):
                    pass


# ---------------------------------------------------------------- вывод

def show_search(rows: list[tuple]) -> None:
    if not rows:
        print("Свободного жилья на эти даты нет.")
        return
    print_table(["№", "Название", "Тип", "Мест", "Цена/ночь", "Итого"],
                [(r[0], r[1], r[2], r[3], money(r[4]), money(r[5])) for r in rows])


def show_booking(row: tuple | None) -> None:
    if row is None:
        print("Заявка не найдена.")
        return
    bid, status, pid, title, guest, guests, ci, co, total = row
    print(f"Заявка №{bid} · статус: {status}")
    print(f"  Объект №{pid}: {title}")
    print(f"  Гость: {guest}, гостей: {guests}")
    print(f"  Даты: {ci} → {co}")
    print(f"  Сумма: {money(total)}")


def show_summary(svc: BookingService, host_id: int) -> None:
    count, total = svc.host_summary(host_id)
    print(f"Хозяин №{host_id}: подтверждённых броней {count}, на сумму {money(total)}")


# ---------------------------------------------------------------- сценарий

def run_scenario(svc: BookingService, pause: bool = False) -> bool:
    """Полный сценарий защиты; результат сверяется с таблицей из docs/architecture.md."""
    def show_results() -> None:
        rows = svc.search(CHECK_IN, CHECK_OUT, GUESTS)
        print(f"Свободно объектов: {len(rows)}. В кадре первые {min(3, len(rows))}.")
        show_search(rows[:3])

    def wait_for_presenter() -> None:
        if pause:
            input("\nНажмите Enter для следующего шага… ")

    if not any(r[0] == PROPERTY_ID for r in svc.search(CHECK_IN, CHECK_OUT, GUESTS)):
        raise SystemExit(
            f"Объект №{PROPERTY_ID} недоступен на {CHECK_IN}–{CHECK_OUT}. "
            "Проверьте отчёт хозяина №1 и отмените свою оставшуюся тестовую бронь через меню.")

    results: list[tuple[str, tuple, tuple]] = []

    def snapshot(step: str, expected: tuple) -> None:
        in_search = any(r[0] == PROPERTY_ID for r in svc.search(CHECK_IN, CHECK_OUT, GUESTS))
        count, total = svc.host_summary(HOST_ID)
        results.append((step, ("Есть" if in_search else "Нет", count, total), expected))

    try:
        print(f"\n[1] Начало. Поиск на {CHECK_IN}–{CHECK_OUT}, гостей: {GUESTS}")
        show_results()
        show_summary(svc, HOST_ID)
        snapshot("Начало", ("Есть", 1, Decimal(37500)))
        wait_for_presenter()

        print("\n[2] Создаём заявку (pending)")
        booking_id, status, total = svc.create(PROPERTY_ID, GUEST_ID, GUESTS, CHECK_IN, CHECK_OUT)
        print(f"Создана заявка №{booking_id}, статус {status}, сумма {money(total)}")
        show_booking(svc.get(booking_id))
        if status != "pending" or total != Decimal(22500):
            print("Ожидалась заявка pending на 22 500 ₽.")
            return False
        show_results()
        snapshot("Создана заявка pending", ("Нет", 1, Decimal(37500)))
        wait_for_presenter()

        print(f"\n[3] Подтверждаем заявку · CALL confirm_booking({booking_id})")
        svc.confirm(booking_id)
        show_booking(svc.get(booking_id))
        show_report(svc.conn, HOST_ID)
        snapshot("Подтверждение", ("Нет", 2, Decimal(60000)))
        wait_for_presenter()

        print(f"\n[4] Пробуем занять {CONFLICT_IN}–{CONFLICT_OUT} (пересечение дат)")
        try:
            extra_id, _, _ = svc.create(PROPERTY_ID, GUEST_ID, GUESTS, CONFLICT_IN, CONFLICT_OUT)
            print(f"Неожиданно создана заявка №{extra_id}: ограничение на пересечения не сработало!")
            return False
        except psycopg.errors.ExclusionViolation as e:
            print(f"Отказ ({e.sqlstate}): {explain(e)}")
        show_summary(svc, HOST_ID)
        snapshot(f"Отказ на {CONFLICT_IN.day}–{CONFLICT_OUT.day} января", ("Нет", 2, Decimal(60000)))
        wait_for_presenter()

        print(f"\n[5] Отменяем заявку · CALL cancel_booking({booking_id})")
        svc.cancel(booking_id)
        show_booking(svc.get(booking_id))
        show_results()
        show_summary(svc, HOST_ID)
        svc.delete_cancelled(booking_id)
        print(f"Заявка №{booking_id} удалена.")
        snapshot("Отмена или очистка тестовой записи", ("Есть", 1, Decimal(37500)))
    finally:
        svc.cleanup()  # если сценарий упал посередине, БД остаётся чистой

    print("\nИтоги сценария (ожидание из docs/architecture.md):")
    rows, ok = [], True
    for step, got, exp in results:
        match = got == exp
        ok &= match
        verdict = "✓" if match else f"✗ ожидалось {exp[0]}, {exp[1]}, {money(exp[2])}"
        rows.append((step, got[0], got[1], money(got[2]), verdict))
    print_table(["Шаг", "Объект №1 в поиске", "Подтверждено", "Сумма", "Сверка"], rows)
    print("\nСценарий пройден." if ok else "\nЕсть расхождения с ожидаемыми значениями.")
    return ok


# ---------------------------------------------------------------- меню

T = TypeVar("T")


def ask(prompt: str, default: T, cast: Callable[[str], T]) -> T:
    """Спросить значение; пустой ввод (Enter) подставляет default."""
    while True:
        raw = input(f"{prompt} [{default}]: ").strip()
        if not raw:
            return default
        try:
            return cast(raw)
        except ValueError:
            print("  Неверный формат, попробуйте ещё раз.")


def ask_date(prompt: str, default: date) -> date:
    return ask(prompt, default, date.fromisoformat)  # формат ГГГГ-ММ-ДД


def ask_id(prompt: str) -> int:
    """Спросить обязательный номер; пустой ввод не принимается."""
    while True:
        raw = input(f"{prompt}: ").strip()
        try:
            return int(raw)
        except ValueError:
            print("  Введите число.")


MENU = """
Меню
  1. Найти свободное жильё
  2. Создать заявку
  3. Показать заявку
  4. Подтвердить заявку
  5. Отменить заявку
  6. Удалить отменённую заявку (созданную в этом запуске)
  7. Сводка по хозяину
  8. Список броней и суммы по объектам
  0. Выход"""


def menu(svc: BookingService) -> None:
    print("Enter без ввода подставляет значение из сценария защиты. Даты: ГГГГ-ММ-ДД.")
    while True:
        print(MENU)
        choice = input("Выбор: ").strip()
        try:
            if choice == "0":
                if svc.created_ids:
                    ids = ", ".join(f"№{i}" for i in sorted(svc.created_ids))
                    print(f"Заявки {ids} сохранены. Отменить тестовую бронь можно в пункте 5.")
                return
            elif choice == "1":
                ci, co = ask_date("Заезд", CHECK_IN), ask_date("Выезд", CHECK_OUT)
                show_search(svc.search(ci, co, ask("Гостей", GUESTS, int)))
            elif choice == "2":
                pid, gid = ask("Объект №", PROPERTY_ID, int), ask("Гость №", GUEST_ID, int)
                guests = ask("Гостей", GUESTS, int)
                ci, co = ask_date("Заезд", CHECK_IN), ask_date("Выезд", CHECK_OUT)
                bid, status, total = svc.create(pid, gid, guests, ci, co)
                print(f"Создана заявка №{bid}, статус {status}, сумма {money(total)}")
            elif choice == "3":
                show_booking(svc.get(ask_id("№ заявки")))
            elif choice == "4":
                bid = ask_id("№ заявки")
                svc.confirm(bid)
                print(f"Заявка №{bid} подтверждена.")
            elif choice == "5":
                bid = ask_id("№ заявки")
                svc.cancel(bid)
                print(f"Заявка №{bid} отменена.")
            elif choice == "6":
                bid = ask_id("№ заявки")
                svc.delete_cancelled(bid)
                print(f"Заявка №{bid} удалена.")
            elif choice == "7":
                show_summary(svc, ask("Хозяин №", HOST_ID, int))
            elif choice == "8":
                show_report(svc.conn, ask("Хозяин №", HOST_ID, int))
            else:
                print("Выберите пункт из меню.")
        except psycopg.Error as e:
            print(f"✗ {explain(e)}")  # транзакция уже откатана, можно продолжать
        except (ValueError, LookupError, PermissionError) as e:
            print(f"✗ {e}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Консольное бронирование (PostgreSQL)")
    parser.add_argument("--scenario", action="store_true", help="выполнить сценарий защиты без меню")
    parser.add_argument("--pause", action="store_true", help="ждать Enter между шагами сценария")
    args = parser.parse_args()
    if args.pause and not args.scenario:
        parser.error("--pause используется вместе с --scenario")

    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL не задан: скопируйте .env.example в .env.")
        return 2
    try:
        # autocommit: чтение видит свежие данные, записи оборачиваются в conn.transaction()
        conn = psycopg.connect(url, autocommit=True)
    except psycopg.OperationalError as e:
        print(f"Не удалось подключиться к БД: {e}\nПроверьте, что запущен docker compose up -d --wait.")
        return 2

    with conn:
        svc = BookingService(conn)
        try:
            if args.scenario:
                return 0 if run_scenario(svc, args.pause) else 1
            menu(svc)
        except psycopg.Error as e:
            print(explain(e), file=sys.stderr)
            return 1
        except (EOFError, KeyboardInterrupt):
            print("\nВыход.")
            return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
