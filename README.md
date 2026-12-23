# Sutoch · Посуточная аренда жилья

## Курсовая по базам данных

Рабочая ветка команды — [`architecture-diagram`](https://github.com/zmosY/sutoch/tree/architecture-diagram). В ней хранятся SQL-скрипты и задания. База запускается локально в PostgreSQL.

**Задания** · [Андрей](tasks/andrey.md) · [Тимофей](tasks/timofey.md) · [Захар](tasks/zakhar.md) · [Миша](tasks/misha.md)

[Общая архитектура, порядок запуска и контрольные результаты](docs/architecture.md) · [ER-диаграмма](docs/erd.png)

Для курсовой используем PostgreSQL с десятью таблицами, pgvector и btree_gist. [Начальная схема](db_schema_postgres.sql) предназначена для пустой БД. [Стартовые данные](sql/start_data.sql), [проверка бронирования](sql/check_schema.sql) и [запросы для защиты](sql/demo_queries.sql) запускаются отдельно. Docker и консольные модули Python запланированы следующим этапом.

![Целевая архитектура](docs/architecture.png)

## Веб-прототип на SQLite

Далее описан отдельный прототип поиска жилья. Он использует семь таблиц SQLite. Без внешнего API поиск и ответы работают локально по упрощённому алгоритму. Запуск прототипа не изменяет PostgreSQL.

## 1. Архитектурная схема системы

```mermaid
flowchart LR
    User["👤 Пользователь / Браузер"] -->|"1. Поисковый запрос"| API["⚙️ Backend API"]
    API -->|"2. Текст запроса"| EmbedModel["🧠 Embedding Model (1536d)"]
    EmbedModel -->|"3. Вектор запроса"| CosineSearch["📐 Семантический поиск (Cosine Similarity)"]
    
    subgraph Storage ["🗄️ Хранилище данных"]
        PE[("Property Embeddings (VECTOR 1536)")]
        Prop[("Properties (Объекты)")]
        Rev[("Reviews (Отзывы)")]
        Book[("Bookings (Брони)")]
        UserTbl[("USER (Пользователи)")]
        Msgs[("Messages (Чаты)")]
    end

    PE <-->|"Скалярное произведение"| CosineSearch
    CosineSearch -->|"4. Топ-3 / Топ-5 объектов (Контекст)"| LLM["🤖 LLM Model"]
    LLM -->|"5. Связный ответ с рекомендациями"| API
    API -->|"6. Выдача на экран"| User
```

---

## 2. Структура базы данных (7 таблиц схемы)

Основные сущности локального прототипа

| № | Таблица на диаграмме | Назначение и ключевые поля |
|---|---|---|
| 1 | **`USER`** (`users`) | Пользователи системы: `id`, `email`, `password_hash`, `phone`, `first_name`, `last_name`, `role` (`'guest'`, `'host'`, `'admin'`), `created_at`. |
| 2 | **`Properties`** (`properties`) | Объекты аренды: `id`, `host_id`, `title`, `description`, `type` (`'apartment'`, `'house'`, `'room'`), `price_per_night`, `latitude`, `longitude`, `address`, `max_guests`, `is_available`. |
| 3 | **`Property Embeddings`** (`property_embeddings`) | Векторные эмбеддинги жилья: `property_id`, `embedding` (`VECTOR(1536)`), `document_text`. |
| 4 | **`Bookings`** (`bookings`) | Сделки бронирования: `id`, `property_id`, `guest_id`, `check_in_date`, `check_out_date`, `total_price`, `status` (`'pending'`, `'confirmed'`, `'cancelled'`, `'completed'`), `created_at`. |
| 5 | **`Messages chats`** (`chats`) | Чаты по объектам: `id`, `property_id`, `guest_id`, `host_id`, `created_at`. |
| 6 | **`Messages messages`** (`messages`) | Сообщения диалога: `id`, `chat_id`, `sender_id`, `message_text`, `is_read`, `created_at`. |
| 7 | **`Reviews`** (`reviews`) | Отзывы гостей: `id`, `booking_id`, `rating_location`, `rating_cleanliness`, `rating_value`, `comment`, `host_reply`, `created_at`. |

Схема SQLite находится в [`src/db/schema_sqlite.py`](src/db/schema_sqlite.py)

---

## 3. RAG-Конвейер (4 шага из таблицы)

| № | Название этапа | Входные данные | Компонент / Процесс | Выходные данные | Хранение / Результат |
|---|---|---|---|---|---|
| **1** | **Векторизация базы** | Текст: `title + description` (из таблицы `properties`) | **Embedding Model** (преобразование слов в математические координаты 1536d) | Вектор числовых значений (размерность 1536d) | Запись в векторную БД (`property_embeddings`) |
| **2** | **Векторизация запроса** | Текстовый поисковый запрос пользователя (*«квартира у парка»*) | **Embedding Model** (обработка той же моделью, что и на Шаге 1) | Вектор запроса (1536d) | Передача в блок математического сравнения |
| **3** | **Семантический поиск** | Вектор запроса пользователя | Расчет косинусного сходства (**Cosine Similarity**) между запросом и базой | ID и данные наиболее похожих объектов (Топ-3 или Топ-5) | Извлеченный текстовый контекст для нейросети |
| **4** | **Генерация ответа** | Контекст (Топ квартир) + Текст запроса пользователя | **LLM (Языковая модель)** формирует естественный текстовый ответ | Финализированный связный текст с рекомендациями | Выдача ИИ на экран пользователю |

Реализация находится в [`src/ai_engine/search_engine.py`](src/ai_engine/search_engine.py).

---

## 4. Как запустить и продемонстрировать

### 1) Создание тестовой SQLite с нуля

Скрипт пересоздаёт таблицы. Используйте отдельную копию проекта без ценных данных в `data/sutochno_booking.db`.

```powershell
python src/db/seed_data.py
```
*Скрипт автоматически создаёт все 7 таблиц и выполняет **Шаг 1 (векторизацию базы в 1536d)**.*

### 2) Демонстрация 4 шагов RAG в терминале
```powershell
python demo.py
```
*Выполняет Шаги 2, 3 и 4 по тестовым запросам, отображая векторы, косинусное сходство и ответ языковой модели.*

### 3) Интерактивный терминальный чат
```powershell
python chat.py
```

### 4) Запуск веб-сервера и браузерного интерфейса
```powershell
python -m uvicorn src.api:app --reload
```
* Открыть в браузере: **http://127.0.0.1:8000**
* Документация API Swagger: **http://127.0.0.1:8000/docs**

## Запуск PostgreSQL-части (Docker + консольное приложение)

Нужны Docker с Compose v2 и Python 3.10+.

### 1. База

macOS / Linux:

```bash
cp .env.example .env            # впишите свой пароль в POSTGRES_PASSWORD и в DATABASE_URL (он должен совпасть)
docker compose up -d --wait     # ждёт статуса healthy
```

Windows (PowerShell):

```powershell
Copy-Item .env.example .env     # впишите свой пароль в POSTGRES_PASSWORD и в DATABASE_URL
docker compose up -d --wait
```

На **пустом томе** автоматически применяются, строго по порядку:
`db_schema_postgres.sql` → `sql/start_data.sql` → `sql/rules.sql` (если файл есть в репозитории).
При ошибке инициализация останавливается, причина видна в `docker compose logs db`.

Повторный запуск `docker compose up` данные **сохраняет**. Начать с чистой базы:

```bash
docker compose down -v && docker compose up -d --wait
```

### 2. Приложение

macOS / Linux:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

Windows (PowerShell):

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Оба Python-модуля (`booking_app.py`, `reports.py`) читают один и тот же `DATABASE_URL` из `.env`.

### 3. Демонстрация

Сценарий целиком, без меню. Он сам убирает за собой тестовую запись, поэтому повторный запуск возможен без пересоздания базы:

```bash
python booking_app.py --scenario
```

Что выполняется: поиск свободного жилья на 10–13 января 2027 для двоих → заявка (`pending`, 22 500 ₽) →
`CALL confirm_booking` → отказ на 12–14 января (`23P01`, откат и объяснение) → `CALL cancel_booking` →
`DELETE` только этой отменённой записи. В конце выводится таблица шагов со сверкой с ожидаемыми значениями
из `docs/architecture.md`. Код выхода 0 означает, что все шаги совпали.

Интерактивное меню (поиск, заявка, просмотр, подтверждение, отмена, удаление, сводка по хозяину):

```bash
python booking_app.py
```

Отчёт по хозяину № 1 (модуль Захара):

```bash
python reports.py --host 1
```

Запустите отчёт после сценария: у хозяина № 1 должно быть подтверждено 1 бронь на 37 500 ₽.

### 4. Проверки

Скрипты проверок откатывают изменения, но номера ID могут пропускаться. Это нормально: приложение
получает реальный ID через `RETURNING`.

```bash
docker compose exec db psql -U booking -d booking -v ON_ERROR_STOP=1 -f /sql/check_schema.sql
docker compose exec db psql -U booking -d booking -v ON_ERROR_STOP=1 -f /sql/check_rules.sql
docker compose exec db psql -U booking -d booking -f /sql/demo_queries.sql
```

(`check_rules.sql` появится вместе с `rules.sql` Андрея.)

### 5. Правила Андрея на уже созданной базе

Скрипты инициализации выполняются только на пустом томе. Если база уже создана, а `sql/rules.sql` добавлен позже,
примените его вручную, после данных и до проверок:

```bash
docker compose exec db psql -U booking -d booking -v ON_ERROR_STOP=1 -f /sql/rules.sql
```

Либо пересоздайте базу командой `docker compose down -v && docker compose up -d --wait`.
Эту команду нужно выполнить один раз, если файл `rules.sql` появился в репозитории после первого запуска.

### Если что-то не работает

| Симптом | Что делать |
| --- | --- |
| `Cannot connect to the Docker daemon` | Запустите Docker Desktop. |
| `port is already allocated` | Порт 5432 занят локальным PostgreSQL. Остановите его или смените порт в `docker-compose.yml` и `DATABASE_URL`. |
| `Объект №1 уже занят на 2027-01-10–2027-01-13` | В базе осталась заявка прошлого запуска (например, из `booking_demo.py`). Пересоздайте базу: `docker compose down -v && docker compose up -d --wait`. |
| `password authentication failed` | Пароль в `DATABASE_URL` не совпадает с `POSTGRES_PASSWORD` либо том создан со старым паролем. Поможет `down -v`. |