# Шаг 11. Тесты (≈1,5 ч, главы 01, 04)

`pytest-asyncio` + `httpx.AsyncClient(transport=ASGITransport(app))`, тестовая база в compose.

## Обязательные тесты

- **Гонка:** групповой слот на 3 места, 10 клиентов отправляют запросы одновременно через `asyncio.gather`. Должно пройти ровно 3 записи, остальные получают 409.
- Индивидуальный слот: второй клиент получает 409.
- Отмена освобождает место, после неё можно записаться снова.
- Нельзя записаться на время вне расписания или в прошлом.
- Нельзя отменить чужую запись.
- Создание записи кладёт событие в `webhook_events`, и воркер его доставляет (с моком HTTP).

## Набросок теста на гонку

```python
async def test_group_slot_capacity_race(client_factory, group_admin, slot_time):
    clients = [await client_factory(phone=f"+7999000000{i}") for i in range(10)]
    responses = await asyncio.gather(*[
        c.post(f"/api/public/{group_admin.slug}/bookings", json={"starts_at": slot_time})
        for c in clients
    ])
    codes = sorted(r.status_code for r in responses)
    assert codes.count(201) == 3
    assert codes.count(409) == 7
```

**Готово, когда** `pytest` проходит, включая тест на гонку.

← [Шаг 10](10-ui.md) · [Шаг 12 →](12-delivery.md)
