import re

from pydantic import AliasChoices, BaseModel, Field, field_validator

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def only_digits(v: str) -> str:
    return re.sub(r"\D", "", v or "")


class SignupIn(BaseModel):
    name: str = Field(default="", validation_alias=AliasChoices("fullName", "name"))
    email: str
    cpf: str
    phone: str
    password: str

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        v = (v or "").strip()
        if len(v) < 3:
            raise ValueError("Informe seu nome completo.")
        return v

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        v = (v or "").lower().strip()
        if not EMAIL_RE.match(v):
            raise ValueError("E-mail invalido.")
        return v

    @field_validator("cpf")
    @classmethod
    def validate_cpf(cls, v: str) -> str:
        digits = only_digits(v)
        if len(digits) != 11:
            raise ValueError("CPF invalido. Informe os 11 digitos.")
        return digits

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        digits = only_digits(v)
        if len(digits) not in (10, 11):
            raise ValueError("Telefone invalido. Inclua o DDD.")
        return digits

    @field_validator("password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        if len(v or "") < 6:
            raise ValueError("A senha deve ter ao menos 6 caracteres.")
        return v


class LoginIn(BaseModel):
    email: str
    password: str
