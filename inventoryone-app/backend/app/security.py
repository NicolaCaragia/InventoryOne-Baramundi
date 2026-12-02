"""Password (argon2), sessioni firmate e token CSRF."""
import hmac
import time
from collections import defaultdict, deque

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, VerifyMismatchError
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from .config import settings

_ph = PasswordHasher()
_session = URLSafeTimedSerializer(settings.secret_key, salt="session-v1")
_csrf = URLSafeTimedSerializer(settings.secret_key, salt="csrf-v1")

MIN_PASSWORD = 10


def hash_password(p: str) -> str:
    return _ph.hash(p)


def verify_password(h: str | None, p: str) -> bool:
    if not h:
        return False
    try:
        return _ph.verify(h, p)
    except (VerifyMismatchError, VerificationError):
        return False


def check_password_policy(p: str) -> str | None:
    if len(p) < MIN_PASSWORD:
        return f"La password deve avere almeno {MIN_PASSWORD} caratteri."
    if p.lower() == p or p.upper() == p or not any(c.isdigit() for c in p):
        return "Usa maiuscole, minuscole e almeno un numero."
    return None


def make_session(user_id: int, version: int) -> str:
    return _session.dumps({"u": user_id, "v": version})


def read_session(token: str) -> dict | None:
    try:
        return _session.loads(token, max_age=settings.session_hours * 3600)
    except (BadSignature, SignatureExpired):
        return None


def make_csrf(user_id: int) -> str:
    return _csrf.dumps({"u": user_id})


def csrf_ok(token: str, cookie: str, user_id: int) -> bool:
    if not token or not cookie or not hmac.compare_digest(token, cookie):
        return False
    try:
        return _csrf.loads(token, max_age=settings.session_hours * 3600).get("u") == user_id
    except (BadSignature, SignatureExpired):
        return False


class LoginLimiter:
    """Blocca i tentativi di login ripetuti: 5 errori in 5 minuti per email+IP, 30 per IP (qualunque email)."""
    MAX_KEYS = 20000  # tetto alla memoria usata: oltre, si scartano le chiavi senza tentativi recenti

    def __init__(self, limit: int = 5, window: int = 300, ip_limit: int = 30) -> None:
        self.limit, self.window, self.ip_limit = limit, window, ip_limit
        self.hits: dict[str, deque] = defaultdict(deque)

    def _prune(self, key: str) -> deque:
        q = self.hits[key]
        cut = time.time() - self.window
        while q and q[0] < cut:
            q.popleft()
        return q

    def _cap(self, key: str) -> int:
        return self.ip_limit if key.startswith("ip|") else self.limit

    def blocked(self, *keys: str) -> bool:
        return any(len(self._prune(k)) >= self._cap(k) for k in keys)

    def fail(self, *keys: str) -> None:
        now = time.time()
        for k in keys:
            self._prune(k).append(now)
        if len(self.hits) > self.MAX_KEYS:
            for k in [k for k in list(self.hits) if not self._prune(k)]:
                self.hits.pop(k, None)

    def clear(self, key: str) -> None:
        self.hits.pop(key, None)


limiter = LoginLimiter()
