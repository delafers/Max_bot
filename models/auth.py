from pydantic import BaseModel, field_validator
import re


class SendCodeRequest(BaseModel):
    phone: str

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        cleaned = re.sub(r"[\s\-\(\)]", "", v)
        if not re.fullmatch(r"\+\d{7,15}", cleaned):
            raise ValueError("Номер телефона должен быть в формате +79991234567")
        return cleaned


class SendCodeResponse(BaseModel):
    session_id: str
    message: str


class VerifyCodeRequest(BaseModel):
    session_id: str
    code: str


class VerifyCodeResponse(BaseModel):
    """
    status="ok"       — пользователь успешно вошёл, token содержит финальный токен.
    status="register" — номер не зарегистрирован, нужно вызвать /auth/register
                        с полученным reg_token.
    """
    status: str
    token: str | None = None
    reg_token: str | None = None


class RegisterRequest(BaseModel):
    session_id: str
    reg_token: str
    first_name: str
    last_name: str


class RegisterResponse(BaseModel):
    status: str
    token: str


class TokenLoginRequest(BaseModel):
    token: str


class TokenLoginResponse(BaseModel):
    status: str
    user_name: str
    chats_count: int
