-- Один раз на пустой схеме после db_schema_postgres.sql. Данные вымышлены.
BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM users) OR EXISTS (SELECT 1 FROM properties)
       OR EXISTS (SELECT 1 FROM bookings) THEN
        RAISE EXCEPTION 'Для этого примера нужна пустая тестовая база';
    END IF;
END $$;

INSERT INTO users (id, email, password_hash, first_name, last_name, role) VALUES
    (1, 'host1@example.test', 'disabled', 'Елена', 'Смирнова', 'host'),
    (2, 'host2@example.test', 'disabled', 'Максим', 'Волков', 'host'),
    (5, 'guest5@example.test', 'disabled', 'Иван', 'Петров', 'guest'),
    (6, 'guest6@example.test', 'disabled', 'Анна', 'Соколова', 'guest');

INSERT INTO properties
    (id, host_id, title, price_per_night, latitude, longitude, address, max_guests)
VALUES
    (1, 1, 'Панорамные апартаменты у моря «Black Sea View»',
     7500, 43.5786, 39.7288, 'Сочи, ул. Черноморская, 10', 4),
    (2, 2, 'Дизайнерская студия у Невского проспекта',
     4900, 59.93, 30.35, 'Санкт-Петербург, Невский проспект', 2);

INSERT INTO property_photos (property_id, photo_url, sort_order) VALUES
    (1, 'https://example.test/sochi/sea.jpg', 0),
    (1, 'https://example.test/sochi/kitchen.jpg', 1),
    (2, 'https://example.test/spb/studio.jpg', 0);
INSERT INTO amenities (name) VALUES ('Wi-Fi'), ('Кондиционер'), ('Лифт');
INSERT INTO property_amenities (property_id, amenity_id)
    SELECT 1, id FROM amenities WHERE name IN ('Wi-Fi', 'Кондиционер')
    UNION ALL SELECT 2, id FROM amenities WHERE name IN ('Wi-Fi', 'Лифт');

-- Тестовые ненулевые векторы для проверки типа и связей. Семантического смысла нет.
INSERT INTO property_embeddings (property_id, embedding, document_text)
    SELECT id, (ARRAY[id::real, 1::real] || array_fill(0::real, ARRAY[1534]))::vector, title
    FROM properties;

INSERT INTO bookings (property_id, guest_id, guests_count, check_in_date, check_out_date, status)
VALUES (1, 6, 2, '2026-11-20', '2026-11-25', 'confirmed'),
       (1, 5, 1, '2026-06-10', '2026-06-12', 'completed');

INSERT INTO reviews (booking_id, rating_location, rating_cleanliness, rating_value, comment)
    SELECT id, 10, 9, 9, 'Удобный заезд, до моря пять минут.' FROM bookings WHERE status = 'completed';
WITH new_chat AS (
    INSERT INTO chats (property_id, guest_id, host_id) VALUES (1, 5, 1) RETURNING id
)
INSERT INTO messages (chat_id, sender_id, message_text)
    SELECT id, 5, 'Есть ли кондиционер?' FROM new_chat;

SELECT setval(pg_get_serial_sequence('users','id'), MAX(id)) FROM users;
SELECT setval(pg_get_serial_sequence('properties','id'), MAX(id)) FROM properties;
COMMIT;
