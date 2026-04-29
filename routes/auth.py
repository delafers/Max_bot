import uuid
import asyncio
import logging
from fastapi import APIRouter, HTTPException

from MaxBridge import MaxAPI
from models.auth import (
    SendCodeRequest,
    SendCodeResponse,
    VerifyCodeRequest,
    VerifyCodeResponse,
    RegisterRequest,
    RegisterResponse,
    TokenLoginRequest,
    TokenLoginResponse,
)

logger = logging.getLogger("routes.auth")

router = APIRouter(prefix="/auth", tags=["Auth"])

# Хранилище сессий в памяти: session_id -> MaxAPI.
# Каждая сессия — отдельное WS-соединение с бэкендом Max.
_sessions: dict[str, MaxAPI] = {}


# ---------------------------------------------------------------------------
# Блокирующие обёртки (запускаются через run_in_executor, чтобы не блокировать
# asyncio event loop FastAPI)
# ---------------------------------------------------------------------------

def _create_api_with_token(token: str) -> MaxAPI:
    """Создаёт MaxAPI с готовым токеном — подключение + handshake + authenticate."""
    return MaxAPI(auth_token=token)


def _create_api() -> MaxAPI:
    """Создаёт новый MaxAPI без токена — только WS-соединение + handshake."""
    return MaxAPI()


def _send_verify(api: MaxAPI, phone: str) -> None:
    res = api.send_verify_code(phone)
    # MaxBridge возвращает ответ, но не бросает исключение при cmd=3.
    # Проверяем явно — если сервер вернул ошибку, пробрасываем её.
    if res and res.get("cmd") == 3:
        err = res.get("payload", {})
        raise ValueError(err.get("message") or err.get("error") or "Ошибка сервера Max")


def _check_verify(api: MaxAPI, code: str) -> str | dict:
    # check_verify_code может вернуть ответ с cmd=3 если код неверный
    return api.check_verify_code(code)


def _submit_reg(api: MaxAPI, first_name: str, last_name: str, reg_token: str) -> str:
    return api.submit_registration(first_name, last_name, reg_token)


def _close_api(api: MaxAPI) -> None:
    try:
        api.close()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Эндпоинты
# ---------------------------------------------------------------------------

@router.post(
    "/send-code",
    response_model=SendCodeResponse,
    summary="Отправить SMS-код на номер телефона",
    description=(
        "Инициирует авторизацию: открывает WS-сессию с Max и отправляет "
        "одноразовый код на указанный номер. Возвращает `session_id`, "
        "который нужно передавать в последующие запросы."
    ),
)
async def send_code(body: SendCodeRequest) -> SendCodeResponse:
    loop = asyncio.get_running_loop()

    # Создаём WS-клиент (блокирующий вызов — до 20 сек на подключение)
    try:
        api: MaxAPI = await loop.run_in_executor(None, _create_api)
    except TimeoutError:
        raise HTTPException(503, detail="Не удалось подключиться к серверу Max")

    # Отправляем запрос на SMS
    try:
        await loop.run_in_executor(None, _send_verify, api, body.phone)
    except ValueError as exc:
        await loop.run_in_executor(None, _close_api, api)
        raise HTTPException(400, detail=str(exc))
    except TimeoutError:
        await loop.run_in_executor(None, _close_api, api)
        raise HTTPException(408, detail="Таймаут при отправке кода — сервер Max не ответил")
    except Exception as exc:
        await loop.run_in_executor(None, _close_api, api)
        logger.error("send_verify_code failed: %s", exc)
        raise HTTPException(500, detail=f"Внутренняя ошибка: {exc}")

    session_id = str(uuid.uuid4())
    _sessions[session_id] = api
    logger.info("Session created: %s for phone %s", session_id, body.phone)

    return SendCodeResponse(
        session_id=session_id,
        message=f"Код отправлен на номер {body.phone}",
    )


@router.post(
    "/verify",
    response_model=VerifyCodeResponse,
    summary="Проверить SMS-код",
    description=(
        "Проверяет код из SMS. \n\n"
        "- Если номер уже зарегистрирован → `status=ok`, поле `token` содержит токен сессии.\n"
        "- Если номер новый → `status=register`, поле `reg_token` нужно передать в `/auth/register`."
    ),
)
async def verify_code(body: VerifyCodeRequest) -> VerifyCodeResponse:
    api = _sessions.get(body.session_id)
    if api is None:
        raise HTTPException(404, detail="Сессия не найдена или истекла")

    loop = asyncio.get_running_loop()

    try:
        result = await loop.run_in_executor(None, _check_verify, api, body.code)
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc))
    except TimeoutError:
        raise HTTPException(408, detail="Таймаут при проверке кода")
    except Exception as exc:
        logger.error("check_verify_code failed: %s", exc)
        raise HTTPException(500, detail=f"Внутренняя ошибка: {exc}")

    # Новый пользователь — нужна регистрация
    if isinstance(result, dict) and result.get("status") == "register":
        logger.info("Registration required for session %s", body.session_id)
        return VerifyCodeResponse(status="register", reg_token=result["token"])

    # Успешный вход
    _sessions.pop(body.session_id, None)
    logger.info("Login successful for session %s", body.session_id)
    return VerifyCodeResponse(status="ok", token=result)


@router.post(
    "/register",
    response_model=RegisterResponse,
    summary="Завершить регистрацию нового пользователя",
    description=(
        "Отправляет имя и фамилию для создания аккаунта Max. "
        "Требует `reg_token` из ответа `/auth/verify` и активную `session_id`."
    ),
)
async def register(body: RegisterRequest) -> RegisterResponse:
    api = _sessions.get(body.session_id)
    if api is None:
        raise HTTPException(404, detail="Сессия не найдена или истекла")

    loop = asyncio.get_running_loop()

    try:
        token = await loop.run_in_executor(
            None, _submit_reg, api, body.first_name, body.last_name, body.reg_token
        )
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc))
    except TimeoutError:
        raise HTTPException(408, detail="Таймаут при регистрации")
    except Exception as exc:
        logger.error("submit_registration failed: %s", exc)
        raise HTTPException(500, detail=f"Внутренняя ошибка: {exc}")

    _sessions.pop(body.session_id, None)
    logger.info("Registration successful for session %s", body.session_id)
    return RegisterResponse(status="ok", token=token)


@router.post(
    "/login",
    response_model=TokenLoginResponse,
    summary="Войти по токену из браузера",
    description=(
        "Авторизуется с готовым токеном из localStorage браузера.\n\n"
        "**Как получить токен:** откройте `https://web.max.ru`, войдите в аккаунт, "
        "затем DevTools → Application → Local Storage → `https://web.max.ru` → "
        "ключ `__oneme_auth`."
    ),
)
async def login_with_token(body: TokenLoginRequest) -> TokenLoginResponse:
    loop = asyncio.get_running_loop()

    try:
        api: MaxAPI = await loop.run_in_executor(None, _create_api_with_token, body.token)
    except TimeoutError:
        raise HTTPException(503, detail="Не удалось подключиться к серверу Max")
    except ValueError as exc:
        raise HTTPException(401, detail=str(exc))
    except Exception as exc:
        logger.error("login_with_token failed: %s", exc)
        raise HTTPException(500, detail=f"Внутренняя ошибка: {exc}")

    contact = api.user or {}
    names = contact.get("names", [{}])
    user_name = names[0].get("name", "—") if names else "—"
    chats_count = len(api.chats)

    # Сохраняем сессию — токен может пригодиться для дальнейших запросов
    session_id = str(uuid.uuid4())
    _sessions[session_id] = api
    logger.info("Token login successful: %s, session %s", user_name, session_id)

    return TokenLoginResponse(
        status="ok",
        user_name=user_name,
        chats_count=chats_count,
    )
