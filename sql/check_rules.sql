-- На базе со стартовыми данными. Для относительных дат используем отдельный объект,
-- чтобы тест не зависел от занятых дат в каталоге. В конце всё откатываем.
BEGIN;
DO $$
DECLARE
    listing_id INTEGER;
    b_past INTEGER;
    b_fut INTEGER;
    review_id INTEGER;
BEGIN
    INSERT INTO properties (host_id, title, price_per_night, latitude, longitude, address)
        VALUES (1, 'Проверка правил', 1000, 0, 0, 'Тест') RETURNING id INTO listing_id;

    BEGIN
        INSERT INTO bookings (property_id, guest_id, check_in_date, check_out_date, status)
            VALUES (listing_id, 5, CURRENT_DATE, CURRENT_DATE + 1, 'confirmed');
        RAISE EXCEPTION 'База разрешила пропустить этап заявки';
    EXCEPTION WHEN check_violation THEN NULL;
    END;

    INSERT INTO bookings (property_id, guest_id, guests_count, check_in_date, check_out_date)
        VALUES (listing_id, 5, 2, CURRENT_DATE - 10, CURRENT_DATE - 7) RETURNING id INTO b_past;
    CALL confirm_booking(b_past);
    UPDATE bookings SET status = 'completed' WHERE id = b_past;
    INSERT INTO reviews (booking_id, rating_location, rating_value, rating_cleanliness, comment)
        VALUES (b_past, 10, 9, 10, 'Отличная поездка') RETURNING id INTO review_id;

    INSERT INTO bookings (property_id, guest_id, check_in_date, check_out_date)
        VALUES (listing_id, 6, CURRENT_DATE + 10, CURRENT_DATE + 13) RETURNING id INTO b_fut;
    CALL confirm_booking(b_fut);

    -- Проверка ошибки не должна перехватывать собственный RAISE EXCEPTION.
    BEGIN
        UPDATE bookings SET status = 'completed' WHERE id = b_fut;
        RAISE EXCEPTION 'База разрешила завершить бронь до даты выезда';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
    BEGIN
        INSERT INTO reviews (booking_id, rating_location, rating_value, rating_cleanliness, comment)
            VALUES (b_fut, 8, 8, 8, 'До выезда');
        RAISE EXCEPTION 'База разрешила отзыв на незавершённую поездку';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
    BEGIN
        UPDATE reviews SET booking_id = b_fut WHERE id = review_id;
        RAISE EXCEPTION 'База разрешила перенести отзыв на незавершённую поездку';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
    BEGIN
        INSERT INTO reviews (booking_id, rating_location, rating_value, rating_cleanliness, comment)
            VALUES (b_past, 5, 5, 5, 'Повторный отзыв');
        RAISE EXCEPTION 'База разрешила повторный отзыв';
    EXCEPTION WHEN unique_violation THEN NULL;
    END;

    CALL cancel_booking(b_fut);
    BEGIN
        CALL confirm_booking(b_fut);
        -- Процедура отклоняет повторное подтверждение с P0001, тест падает с P0004.
        RAISE EXCEPTION 'Процедура приняла отменённую бронь' USING ERRCODE = 'P0004';
    EXCEPTION WHEN raise_exception THEN NULL;
    END;
    BEGIN
        UPDATE bookings SET status = 'confirmed' WHERE id = b_fut;
        RAISE EXCEPTION 'База разрешила подтвердить отменённую бронь через UPDATE';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
    BEGIN
        DELETE FROM bookings WHERE id = b_past;
        RAISE EXCEPTION 'База разрешила удалить завершённую бронь';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
    RAISE NOTICE 'OK. Поездка, отзыв и восемь проверок отказа пройдены.';
END $$;
ROLLBACK;
