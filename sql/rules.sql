BEGIN;
CREATE OR REPLACE FUNCTION check_booking_rules() RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status IS DISTINCT FROM 'pending' THEN
            RAISE EXCEPTION 'Новая бронь создается только в статусе pending' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;

    IF TG_OP = 'UPDATE' THEN
        IF OLD.status IN ('cancelled','completed') THEN
            RAISE EXCEPTION 'Изменение закрытой или отмененной брони запрещено' USING ERRCODE = '23514';
        END IF;

        IF NEW.status = OLD.status THEN
            RETURN NEW;
        END IF;

        IF OLD.status = 'pending' THEN
            IF NEW.status NOT IN ('confirmed','cancelled') THEN
                RAISE EXCEPTION 'Из статуса pending допустим переход только в confirmed или cancelled' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END IF;

        IF OLD.status = 'confirmed' THEN
            IF NEW.status = 'cancelled' THEN
                RETURN NEW;
            END IF;

            IF NEW.status = 'completed' THEN
                IF CURRENT_DATE < NEW.check_out_date THEN
                    RAISE EXCEPTION 'Завершить бронь можно не раньше даты выезда (%)', NEW.check_out_date USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'Недопустимый переход из статуса confirmed в %', NEW.status USING ERRCODE = '23514';
        END IF;
    END IF;

    IF TG_OP = 'DELETE' THEN
        IF OLD.status IS DISTINCT FROM 'cancelled' THEN
            RAISE EXCEPTION 'Удалять можно только отмененные бронирования (статус cancelled)' USING ERRCODE = '23514';
        END IF;
        RETURN OLD;
    END IF;

    RETURN NEW;

END $$;

CREATE OR REPLACE TRIGGER a_booking_status_rules
BEFORE INSERT OR UPDATE OR DELETE ON bookings
FOR EACH ROW EXECUTE FUNCTION check_booking_rules();

CREATE OR REPLACE FUNCTION check_review_rules() RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    b_status booking_status;
BEGIN
    SELECT status INTO b_status FROM bookings WHERE id = NEW.booking_id;
    IF b_status IS DISTINCT FROM 'completed' THEN
        RAISE EXCEPTION 'Отзыв можно оставить только после завершения поездки (статус completed), текущий статус %', b_status USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE TRIGGER review_completed_booking
BEFORE INSERT OR UPDATE OF booking_id ON reviews
FOR EACH ROW EXECUTE FUNCTION check_review_rules();

COMMIT;
