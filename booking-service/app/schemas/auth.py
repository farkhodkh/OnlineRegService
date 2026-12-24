from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.services.phone import normalize_phone


class PhoneIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    phone: str = Field(examples=["+7 999 000-00-01"])

    @field_validator("phone")
    @classmethod
    def _normalize(cls, value: str) -> str:
        return normalize_phone(value)


class VerifyIn(PhoneIn):
    code: str = Field(pattern=r"^\d{4}$", examples=["0000"])
    # Имя и фамилию передаёт клиент при записи; при обычном входе их можно не указывать.
    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    last_name: str | None = Field(default=None, min_length=1, max_length=100)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    phone: str
    first_name: str
    last_name: str


class AuthOut(BaseModel):
    user: UserOut
    access_token: str
    token_type: str = "bearer"


class MeOut(BaseModel):
    user: UserOut
    admin_slug: str | None  # None — пользователь не зарегистрирован как администратор
