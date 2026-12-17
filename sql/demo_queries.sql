-- Демонстрация PostgreSQL. Запросы только читают данные.
-- 1. Свободное жильё для двоих на 10–13 января. Выезд в день заезда разрешён.
SELECT p.id, p.title, p.price_per_night
FROM properties p
WHERE p.is_available AND p.max_guests >= 2 AND NOT EXISTS (
    SELECT 1 FROM bookings b
    WHERE b.property_id = p.id AND b.status IN ('pending', 'confirmed')
      AND b.check_in_date < DATE '2027-01-13' AND b.check_out_date > DATE '2027-01-10'
) ORDER BY p.id;

-- 2. Список броней хозяина № 1. Передать ID через параметр в reports.py.
SELECT b.id, p.title, u.first_name, b.guests_count, b.check_in_date, b.check_out_date,
       b.status, b.total_price
FROM bookings b
JOIN properties p ON p.id = b.property_id
JOIN users u ON u.id = b.guest_id
WHERE p.host_id = 1 ORDER BY b.id DESC;

-- 3. Сумма подтверждённых броней по объектам хозяина, включая нулевые итоги.
-- Для хозяина № 1 до подтверждения — 37 500, после — 60 000, после отмены — 37 500.
SELECT p.id, p.title, COUNT(b.id) AS n, COALESCE(SUM(b.total_price), 0) AS amount
FROM properties p LEFT JOIN bookings b ON p.id = b.property_id AND b.status = 'confirmed'
WHERE p.host_id = 1 GROUP BY p.id, p.title ORDER BY p.id;

-- 4. Связь многие ко многим. Подзапрос обложки не размножает удобства.
SELECT p.id, p.title,
       (SELECT photo_url FROM property_photos ph
        WHERE ph.property_id = p.id ORDER BY sort_order LIMIT 1) AS cover,
       string_agg(a.name, ', ' ORDER BY a.name) AS amenities
FROM properties p
LEFT JOIN property_amenities pa ON pa.property_id = p.id
LEFT JOIN amenities a ON a.id = pa.amenity_id
GROUP BY p.id, p.title ORDER BY p.id;
