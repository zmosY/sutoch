-- Проверка базового сценария после start_data.sql на отдельной тестовой БД.
-- Изменения строк откатываются. Как обычно в PostgreSQL, номера SERIAL расходуются.
BEGIN;
DO $$
DECLARE
    test_id INTEGER;
    price NUMERIC;
    total NUMERIC;
BEGIN
    INSERT INTO bookings (property_id, guest_id, guests_count, check_in_date, check_out_date)
        VALUES (1, 5, 2, '2027-01-10', '2027-01-13') RETURNING id, total_price INTO test_id, price;
    IF price IS DISTINCT FROM 22500 THEN RAISE EXCEPTION 'Сумма % вместо 22500', price; END IF;
    BEGIN
        INSERT INTO bookings (property_id, guest_id, check_in_date, check_out_date)
            VALUES (1, 6, '2027-01-12', '2027-01-14');
        RAISE EXCEPTION 'База разрешила пересечение';
    EXCEPTION WHEN exclusion_violation THEN NULL;
    END;
    INSERT INTO bookings (property_id, guest_id, check_in_date, check_out_date)
        VALUES (1, 6, '2027-01-13', '2027-01-14');
    CALL confirm_booking(test_id);
    SELECT SUM(total_price) INTO total FROM bookings WHERE property_id = 1 AND status = 'confirmed';
    IF total IS DISTINCT FROM 60000 THEN RAISE EXCEPTION 'Ожидалось 60000, получено %', total; END IF;
    CALL cancel_booking(test_id);
    SELECT SUM(total_price) INTO total FROM bookings WHERE property_id = 1 AND status = 'confirmed';
    IF total IS DISTINCT FROM 37500 THEN RAISE EXCEPTION 'После отмены ожидалось 37500'; END IF;
    DELETE FROM bookings WHERE id = test_id AND status = 'cancelled';
    IF NOT FOUND THEN RAISE EXCEPTION 'Тестовая бронь не удалена'; END IF;
    INSERT INTO bookings (property_id, guest_id, check_in_date, check_out_date)
        VALUES (1, 6, '2027-01-10', '2027-01-13');
    RAISE NOTICE 'OK. Расчёт, даты, подтверждение, отмена и повторная бронь проверены.';
END $$;
ROLLBACK;
