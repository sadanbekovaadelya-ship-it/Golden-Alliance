"""Авторизация: пользователи в SQLite (таблица users), пароли только в виде хеша, сессия в подписанной cookie.

Только стандартная библиотека: пароль хешируется PBKDF2-HMAC-SHA256 с солью, cookie подписана HMAC.
Секрет подписи генерируется один раз и хранится в таблице kv (или берётся из переменной SECRET_KEY),
поэтому сессии переживают перезапуск сервера.
"""
import hashlib
import hmac
import os
import secrets
import time

import storage

COOKIE = "gold_session"
SESSION_TTL = 7 * 24 * 3600          # сессия живёт неделю
ITERATIONS = 200_000

# Пользователь для входа создаётся при старте, если его ещё нет (повторный запуск дубля не создаёт).
# Для боевого запуска смените пароль и задайте свои значения переменными AUTH_LOGIN / AUTH_PASSWORD.
SEED_LOGIN = os.environ.get("AUTH_LOGIN", "ade")
SEED_PASSWORD = os.environ.get("AUTH_PASSWORD", "112233")


def hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password, stored):
    try:
        _, iters, salt, digest = stored.split("$")
        calc = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), int(iters))
        return hmac.compare_digest(calc.hex(), digest)
    except (ValueError, AttributeError):
        return False


_DUMMY = hash_password("dummy-password")   # сверяем с ним, когда логина нет: время ответа не выдаёт, существует ли пользователь


def ensure_seed_user():
    """Создаёт пользователя при первом запуске. Если логин уже есть, ничего не меняет."""
    if storage.get_user(SEED_LOGIN) is None:
        storage.add_user(SEED_LOGIN, hash_password(SEED_PASSWORD))


def authenticate(login, password):
    user = storage.get_user(login.strip())
    ok = verify_password(password, user["password_hash"] if user else _DUMMY)
    return user["login"] if user and ok else None


def _secret():
    key = os.environ.get("SECRET_KEY") or storage.get_kv("auth_secret")
    if not key:
        key = secrets.token_hex(32)
        storage.set_kv("auth_secret", key)
    return key.encode()


def _sign(payload):
    return hmac.new(_secret(), payload.encode(), hashlib.sha256).hexdigest()


def make_session(login):
    payload = f"{login}|{int(time.time()) + SESSION_TTL}"
    return f"{payload}|{_sign(payload)}"


def read_session(cookie):
    """Логин из cookie, если подпись верна, срок не вышел и пользователь всё ещё есть в базе."""
    parts = (cookie or "").split("|")
    if len(parts) != 3:
        return None
    login, expires, sig = parts
    try:
        if not hmac.compare_digest(sig, _sign(f"{login}|{expires}")):
            return None
        if int(expires) < time.time() or storage.get_user(login) is None:
            return None
    except ValueError:
        return None
    return login


# Ограничение подбора пароля: не больше 8 неудачных попыток за 5 минут с одного адреса.
_fails = {}
MAX_FAILS, FAIL_WINDOW = 8, 300


def blocked(ip):
    now = time.time()
    _fails[ip] = [t for t in _fails.get(ip, []) if now - t < FAIL_WINDOW]
    return len(_fails[ip]) >= MAX_FAILS


def register_fail(ip):
    _fails.setdefault(ip, []).append(time.time())


def clear_fails(ip):
    _fails.pop(ip, None)
