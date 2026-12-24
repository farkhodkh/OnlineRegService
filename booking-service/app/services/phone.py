"""Нормализация телефонных номеров к формату E.164."""

import phonenumbers
from phonenumbers import NumberParseException, PhoneNumberFormat


def normalize_phone(raw: str, default_region: str = "RU") -> str:
    """'8 (999) 000-00-01' и '+7 999 000 00 01' → '+79990000001'."""
    try:
        number = phonenumbers.parse(raw, default_region)
    except NumberParseException as exc:
        raise ValueError("Некорректный номер телефона") from exc
    if not phonenumbers.is_valid_number(number):
        raise ValueError("Некорректный номер телефона")
    return phonenumbers.format_number(number, PhoneNumberFormat.E164)
