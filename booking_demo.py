import os
from datetime import date

import psycopg
from dotenv import load_dotenv

load_dotenv()

PARAMS = {
    "property_id": 1,
    "guest_id": 5,
    "guests_count": 2,
    "check_in_date": date(2027, 1, 10),
    "check_out_date": date(2027, 1, 13),
}

SQL = """
    INSERT INTO bookings (property_id, guest_id, guests_count, check_in_date, check_out_date)
    VALUES (%(property_id)s, %(guest_id)s, %(guests_count)s, %(check_in_date)s, %(check_out_date)s)
    RETURNING id, total_price
"""


def main() -> None:
    try:
        # выход из блока без ошибки = COMMIT, с ошибкой = ROLLBACK
        with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
            with conn.cursor() as cur:
                cur.execute(SQL, PARAMS)
                row = cur.fetchone()
                if row is None:
                    raise RuntimeError("INSERT не вернул строку: проверьте RETURNING в SQL")
                booking_id, total_price = row
    except psycopg.errors.ExclusionViolation:
        raise SystemExit("Эти даты уже заняты, бронь не создана (повторный запуск?).")
    except (psycopg.errors.CheckViolation, psycopg.errors.ForeignKeyViolation) as e:
        raise SystemExit(f"БД отклонила бронь: {e.diag.message_primary}")

    amount = f"{total_price:,.0f}".replace(",", " ")
    print(f"Бронь №{booking_id} создана, сумма: {amount} ₽")


if __name__ == "__main__":
    main()