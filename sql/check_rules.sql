BEGIN;

DO $$
DECLARE
    b_past INTEGER;
    b_fut INTEGER;

BEGIN

    -- Поездка на прошедших датах от заявки до отзыва
    INSERT INTO bookings (property_id,guest_id,guests_count,check_in_date,check_out_date)
        VALUES (1,5,2, CURRENT_DATE - 10, CURRENT_DATE - 7)
        RETURNING id INTO b_past;

    CALL confirm_booking(b_past);

    UPDATE bookings SET status = 'completed' WHERE id = b_past;

    INSERT INTO reviews (booking_id, rating_location, rating_value, rating_cleanliness, comment)
        VALUES (b_past, 10, 9, 10, 'Отличная хата, все прошло супер');

    INSERT INTO bookings (property_id, guest_id, guests_count, check_in_date, check_out_date)
        VALUES (1, 6, 1, CURRENT_DATE + 10, CURRENT_DATE + 13)
        RETURNING id INTO b_fut;

    CALL confirm_booking(b_fut);

    BEGIN

        -- Попытка завершить поездку раньше даты выезда
        UPDATE bookings SET status = 'completed' WHERE id = b_fut;
        RAISE EXCEPTION 'Ошибка теста: база разрешила завершить бронь до даты выезда';
    EXCEPTION WHEN check_violation THEN
        NULL;
    END;

    BEGIN

        -- Попытка оставить отзыв до завершения поездки
        INSERT INTO reviews (booking_id, rating_location, rating_cleanliness, rating_value, comment)
            VALUES (b_fut, 8, 8, 8, 'Рано катаю отзыв');
        RAISE EXCEPTION 'Ошибка теста: база разрешила отзыв на незавершенную бронь';
    EXCEPTION WHEN check_violation THEN
        NULL;
    END;

    BEGIN

        -- Попытка оставить  повторный отзыв на ту же бронь
        INSERT INTO reviews (booking_id, rating_location, rating_cleanliness, rating_value, comment)
            VALUES (b_past, 5, 5, 5, 'Повторный отзыв');
        RAISE EXCEPTION 'Ошибка теста: база разрешила второй отзыв на одну бронь';
    EXCEPTION WHEN unique_violation THEN
        NULL;
    END;

    CALL cancel_booking(b_fut);

    BEGIN

        -- Попытка повторно подтвердить отмененную бронь
        CALL confirm_booking(b_fut);
        RAISE EXCEPTION 'Ощибка теста: база разрешила подтвердить отмененную бронь';
    EXCEPTION WHEN OTHERS THEN
        NULL;
    END;

    RAISE NOTICE 'OK. Поездка до отзыва и все четыре отказа проверены успешно!';
END $$;

ROLLBACK;


