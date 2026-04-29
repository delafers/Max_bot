import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from routes.auth import router as auth_router, _sessions, _close_api

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
    datefmt="%H:%M:%S",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    # Закрываем все открытые WS-сессии при остановке сервера
    for session_id, api in list(_sessions.items()):
        _close_api(api)
    _sessions.clear()


app = FastAPI(
    title="Max Auth API",
    description=(
        "Регистрация и авторизация пользователей через мессенджер Max.\n\n"
        "**Сценарий входа (существующий аккаунт):**\n"
        "1. `POST /auth/send-code` — отправить SMS\n"
        "2. `POST /auth/verify` — подтвердить код → получить `token`\n\n"
        "**Сценарий регистрации (новый номер):**\n"
        "1. `POST /auth/send-code` — отправить SMS\n"
        "2. `POST /auth/verify` → `status=register`, получить `reg_token`\n"
        "3. `POST /auth/register` — передать имя + `reg_token` → получить `token`"
    ),
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(auth_router)


@app.get("/", tags=["Health"], summary="Проверка состояния сервиса")
def healthcheck():
    return {
        "status": "ok",
        "active_sessions": len(_sessions),
    }
