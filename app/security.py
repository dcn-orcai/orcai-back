import base64
import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque
from threading import Lock

from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError

from .config import settings
from .errors import AppError

_hasher = PasswordHasher()  # Argon2id
_dummy = _hasher.hash("senha-inexistente")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def check_password(hashed: str | None, password: str) -> bool:
    try:  # o hash falso mantém o tempo igual quando a conta não existe
        return _hasher.verify(hashed or _dummy, password) and hashed is not None
    except (Argon2Error, InvalidHashError):
        return False


def new_token() -> str:
    return secrets.token_urlsafe(32)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _enc(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _dec(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _mac(raw: bytes) -> bytes:
    return hmac.new(settings.signing_key.encode(), raw, hashlib.sha256).digest()


def sign(value: str, seconds: int) -> str:
    raw = f"{value}|{int(time.time()) + seconds}".encode()
    return f"{_enc(raw)}.{_enc(_mac(raw))}"


def unsign(token: str) -> str | None:
    try:
        raw, mac = map(_dec, token.split("."))
        value, expires = raw.decode().rsplit("|", 1)
        return value if hmac.compare_digest(_mac(raw), mac) and int(expires) > time.time() else None
    except ValueError:
        return None


_hits: dict[str, deque] = defaultdict(deque)
_lock = Lock()


def rate_limit(key: str, limit: int, seconds: int) -> None:
    """Limite em memória. Vale para um processo da API."""
    moment = time.monotonic()
    with _lock:
        if len(_hits) > 50_000:
            for k in [k for k, q in _hits.items() if not q or q[-1] < moment - 3600]:
                del _hits[k]
        queue = _hits[key]
        while queue and queue[0] <= moment - seconds:
            queue.popleft()
        if len(queue) >= limit:
            raise AppError("Muitas requisições. Espere um pouco e tente de novo.", 429)
        queue.append(moment)
