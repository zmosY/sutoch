-- Суточная аренда • PostgreSQL 16 + pgvector, btree_gist
-- Начальная схема для НОВОЙ базы. Существующую БД этот файл не мигрирует.
BEGIN;
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE TYPE user_role AS ENUM ('guest', 'host', 'admin');
CREATE TYPE property_type AS ENUM ('apartment', 'house', 'room');
CREATE TYPE booking_status AS ENUM ('pending', 'confirmed', 'cancelled', 'completed');

CREATE TABLE users (
    id SERIAL PRIMARY KEY,
    email VARCHAR(255) UNIQUE NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    phone VARCHAR(50),
    first_name VARCHAR(100) NOT NULL,
    last_name VARCHAR(100),
    role user_role NOT NULL DEFAULT 'guest',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE properties (
    id SERIAL PRIMARY KEY,
    host_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    title VARCHAR(255) NOT NULL CHECK (btrim(title) <> ''),
    description TEXT,
    type property_type NOT NULL DEFAULT 'apartment',
    price_per_night NUMERIC(10,2) NOT NULL CHECK (price_per_night > 0 AND price_per_night <> 'NaN'),
    latitude NUMERIC(10,8) NOT NULL CHECK (latitude BETWEEN -90 AND 90),
    longitude NUMERIC(11,8) NOT NULL CHECK (longitude BETWEEN -180 AND 180),
    address TEXT NOT NULL,
    max_guests INTEGER NOT NULL DEFAULT 2 CHECK (max_guests > 0),
    is_available BOOLEAN NOT NULL DEFAULT TRUE,
    -- Для составного внешнего ключа чата.
    UNIQUE (id, host_id)
);
CREATE INDEX idx_properties_host ON properties(host_id);
CREATE INDEX idx_properties_price ON properties(price_per_night) WHERE is_available;

CREATE TABLE property_photos (
    id SERIAL PRIMARY KEY,
    property_id INTEGER NOT NULL REFERENCES properties(id) ON DELETE CASCADE,
    photo_url TEXT NOT NULL CHECK (btrim(photo_url) <> ''),
    sort_order INTEGER NOT NULL CHECK (sort_order >= 0),
    UNIQUE (property_id, sort_order),
    UNIQUE (property_id, photo_url)
);

CREATE TABLE amenities (
    id SERIAL PRIMARY KEY,
    name VARCHAR(100) NOT NULL UNIQUE CHECK (btrim(name) <> '')
);

CREATE TABLE property_amenities (
    property_id INTEGER REFERENCES properties(id) ON DELETE CASCADE,
    amenity_id INTEGER REFERENCES amenities(id) ON DELETE RESTRICT,
    PRIMARY KEY (property_id, amenity_id)
);
CREATE INDEX idx_amenity_properties ON property_amenities(amenity_id, property_id);

CREATE TABLE property_embeddings (
    property_id INTEGER PRIMARY KEY REFERENCES properties(id) ON DELETE CASCADE,
    embedding VECTOR(1536) NOT NULL,
    document_text TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_property_embeddings_cosine
    ON property_embeddings USING hnsw (embedding vector_cosine_ops);

CREATE TABLE bookings (
    id SERIAL PRIMARY KEY,
    property_id INTEGER NOT NULL REFERENCES properties(id) ON DELETE RESTRICT,
    guest_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    guests_count INTEGER NOT NULL DEFAULT 1 CHECK (guests_count > 0),
    check_in_date DATE NOT NULL,
    check_out_date DATE NOT NULL,
    total_price NUMERIC(14,2) NOT NULL CHECK (total_price > 0 AND total_price <> 'NaN'),
    status booking_status NOT NULL DEFAULT 'pending',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT valid_stay CHECK (check_in_date < check_out_date),
    -- Полуоткрытый интервал допускает заезд в день выезда предыдущего гостя.
    CONSTRAINT bookings_no_overlap EXCLUDE USING gist (
        property_id WITH =,
        daterange(check_in_date, check_out_date, '[)') WITH &&
    ) WHERE (status IN ('pending', 'confirmed'))
);
CREATE INDEX idx_bookings_property_status ON bookings(property_id, status);
CREATE INDEX idx_bookings_guest ON bookings(guest_id);

-- Цена фиксируется при бронировании. Смена статуса не меняет старую цену.
CREATE FUNCTION prepare_booking() RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    listing properties%ROWTYPE;
    recalculate BOOLEAN := TG_OP = 'INSERT';
BEGIN
    IF TG_OP = 'UPDATE' THEN
        recalculate := (NEW.property_id, NEW.check_in_date, NEW.check_out_date)
            IS DISTINCT FROM (OLD.property_id, OLD.check_in_date, OLD.check_out_date);
        IF NOT recalculate AND NEW.total_price IS DISTINCT FROM OLD.total_price THEN
            RAISE EXCEPTION 'Стоимость рассчитывает БД' USING ERRCODE = '23514';
        END IF;
        IF NOT recalculate AND (NEW.guests_count, NEW.guest_id) = (OLD.guests_count, OLD.guest_id)
           AND NOT (NEW.status IN ('pending','confirmed') AND OLD.status IN ('completed','cancelled')) THEN
            RETURN NEW;
        END IF;
    END IF;
    SELECT * INTO listing FROM properties WHERE id = NEW.property_id FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Объект не найден' USING ERRCODE = '23503';
    END IF;
    IF NOT listing.is_available OR NEW.guests_count > listing.max_guests
       OR NEW.guest_id = listing.host_id THEN
        RAISE EXCEPTION 'Проверьте доступность объекта, гостя и вместимость' USING ERRCODE = '23514';
    END IF;
    IF recalculate THEN
        NEW.total_price := (NEW.check_out_date - NEW.check_in_date) * listing.price_per_night;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER booking_price_and_capacity BEFORE INSERT OR UPDATE ON bookings
    FOR EACH ROW EXECUTE FUNCTION prepare_booking();

CREATE PROCEDURE confirm_booking(IN booking_id INTEGER) LANGUAGE plpgsql AS $$
BEGIN
    UPDATE bookings SET status = 'confirmed' WHERE id = booking_id AND status = 'pending';
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Бронь % не найдена или уже обработана', booking_id;
    END IF;
END $$;

CREATE PROCEDURE cancel_booking(IN booking_id INTEGER) LANGUAGE plpgsql AS $$
BEGIN
    UPDATE bookings SET status = 'cancelled' WHERE id = booking_id AND status IN ('pending','confirmed');
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Бронь % не найдена или уже закрыта', booking_id;
    END IF;
END $$;

CREATE TABLE reviews (
    id SERIAL PRIMARY KEY,
    booking_id INTEGER UNIQUE NOT NULL REFERENCES bookings(id) ON DELETE RESTRICT,
    rating_location INTEGER NOT NULL CHECK (rating_location BETWEEN 1 AND 10),
    rating_cleanliness INTEGER NOT NULL CHECK (rating_cleanliness BETWEEN 1 AND 10),
    rating_value INTEGER NOT NULL CHECK (rating_value BETWEEN 1 AND 10),
    comment TEXT NOT NULL,
    host_reply TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE chats (
    id SERIAL PRIMARY KEY,
    property_id INTEGER NOT NULL,
    guest_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    host_id INTEGER NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (property_id, host_id) REFERENCES properties(id, host_id) ON DELETE RESTRICT,
    UNIQUE (property_id, guest_id),
    CHECK (guest_id <> host_id)
);
CREATE INDEX idx_chats_guest ON chats(guest_id);

CREATE TABLE messages (
    id SERIAL PRIMARY KEY,
    chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    message_text TEXT NOT NULL CHECK (btrim(message_text) <> ''),
    is_read BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_messages_chat ON messages(chat_id, created_at);

CREATE FUNCTION check_message_sender() RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM chats WHERE id = NEW.chat_id
                   AND NEW.sender_id IN (host_id, guest_id)) THEN
        RAISE EXCEPTION 'Отправитель не участвует в чате' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER message_participant BEFORE INSERT OR UPDATE OF chat_id, sender_id ON messages
    FOR EACH ROW EXECUTE FUNCTION check_message_sender();
COMMIT;
