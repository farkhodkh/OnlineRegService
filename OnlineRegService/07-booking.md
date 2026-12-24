# Шаг 7. Бронирование без переполнения (≈1,5 ч). Самый важный шаг

`POST /api/public/{slug}/bookings {starts_at}` (нужна авторизация). Всё выполняется **в одной транзакции**:

```sql
-- 1) проверить, что starts_at реально попадает в расписание и в будущем (в Python)
-- 2) создать слот, если его ещё нет
INSERT INTO slots (admin_id, starts_at, capacity, booked_count)
VALUES (:a, :t, :cap, 0) ON CONFLICT (admin_id, starts_at) DO NOTHING;
-- 3) атомарно занять место
UPDATE slots SET booked_count = booked_count + 1
WHERE admin_id = :a AND starts_at = :t AND booked_count < capacity
RETURNING id;            -- 0 строк → 409 «мест нет»
-- 4) INSERT INTO bookings ...  (нарушение частичного индекса → 409 «вы уже записаны»)
-- 5) INSERT INTO webhook_events (event_type='booking.created', payload=...)
```

Условный `UPDATE` гарантирует, что лимит не превысится даже при одновременных запросах. Проверка «прочитал количество, потом записал» в Python так не работает.

## Ответы

| Ситуация | Код |
|---|---|
| Запись создана | 201 |
| Время вне расписания или в прошлом | 422 |
| Мест нет | 409 |
| Клиент уже записан на этот слот | 409 |

**Готово, когда** запись создаётся, `booked_count` растёт, событие `booking.created` появляется в `webhook_events`.

← [Шаг 6](06-slots.md) · [Шаг 8 →](08-client-cabinet.md)
