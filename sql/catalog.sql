-- Дополнительные примеры для стартовой БД. Не перезаписываем изменения хозяина.
BEGIN;
INSERT INTO amenities(name) VALUES ('Парковка'),('Кухня'),('Балкон'),('Камин'),('Терраса')
ON CONFLICT DO NOTHING;
DO $$
DECLARE
    listing record;
    pid integer;
    bid integer;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM users WHERE id=2 AND role='host' AND email='host2@example.test') THEN
        RAISE EXCEPTION 'Требуются пользователи из start_data.sql';
    END IF;
    FOR listing IN SELECT * FROM (VALUES
        ('Москва, ул. Арбат, 18','Светлая квартира на Арбате',55.7507,37.594,6900,3,7,'Кухня'),
        ('Казань, ул. Баумана, 37','Студия в старом городе',55.791,49.116,3600,2,8,'Кондиционер'),
        ('Санкт-Петербург, Литейный проспект, 28','Квартира с видом во двор',59.943,30.349,5300,4,4,'Лифт'),
        ('Калининград, ул. Октябрьская, 8','Апартаменты у Рыбной деревни',54.703,20.515,4200,3,6,'Балкон'),
        ('Москва, Пресненская набережная, 8','Панорамная студия в Сити',55.747,37.539,8900,2,9,'Лифт'),
        ('Екатеринбург, ул. Вайнера, 12','Лофт у Плотинки',56.835,60.594,3900,4,2,'Кухня'),
        ('Красная Поляна, ул. Турчинского, 10','Шале с камином в горах',43.679,40.196,11500,6,13,'Камин'),
        ('Зеленоградск, ул. Гагарина, 5','Апартаменты у Балтийского моря',54.958,20.465,5900,4,15,'Балкон'),
        ('Нижний Новгород, ул. Рождественская, 16','Уютная квартира у набережной',56.327,43.988,4100,3,17,'Лифт'),
        ('Геленджик, ул. Морская, 8','Апартаменты с террасой у бухты',44.566,38.075,7800,4,1,'Терраса'),
        ('Выборг, ул. Крепостная, 15','Квартира в историческом квартале',60.712,28.737,3800,2,18,'Кухня'),
        ('Суздаль, ул. Ленина, 74','Гостевой дом с садом',56.42,40.449,6400,5,11,'Парковка'),
        ('Петрозаводск, ул. Луначарского, 6','Дом рядом с парком',61.783,34.388,7200,6,14,'Камин'),
        ('Ярославль, Волжская набережная, 23','Студия на берегу Волги',57.629,39.896,3200,2,12,'Кондиционер'),
        ('Кисловодск, ул. Пушкина, 15','Дом для семейного отдыха',43.894,42.725,8500,6,10,'Терраса')
    ) AS t(address,title,lat,lon,price,guests,photo,extra)
    LOOP
        IF EXISTS (SELECT 1 FROM properties WHERE host_id=2 AND address=listing.address) THEN
            CONTINUE;
        END IF;
        INSERT INTO properties(host_id,title,address,latitude,longitude,price_per_night,max_guests,type)
        VALUES(2,listing.title,listing.address,listing.lat,listing.lon,listing.price,listing.guests,
            (CASE WHEN listing.photo IN (10,11,13,14) THEN 'house' ELSE 'apartment' END)::property_type)
        RETURNING id INTO pid;
        INSERT INTO property_photos(property_id,photo_url,sort_order)
            VALUES(pid, '/assets/'||listing.photo||'.jpg',0);
        INSERT INTO property_amenities SELECT pid,id FROM amenities WHERE name IN ('Wi-Fi',listing.extra);
        -- Для показа отзыва на сайте оставляем одну завершённую поездку.
        IF listing.photo=7 THEN
            INSERT INTO bookings(property_id,guest_id,guests_count,check_in_date,check_out_date)
            VALUES(pid,5,2,CURRENT_DATE-7,CURRENT_DATE-4) RETURNING id INTO bid;
            CALL confirm_booking(bid);
            UPDATE bookings SET status='completed' WHERE id=bid;
        END IF;
    END LOOP;
END $$;
COMMIT;
