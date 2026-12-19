import hashlib
import hmac
import secrets
import threading
import time
from typing import Optional

from fastapi import Header, HTTPException, Request

from backend.db import get_conn, tbl

SESSION_TTL_MS = 30 * 24 * 3600 * 1000  # 30 ngay
PBKDF2_ITERATIONS = 120_000
SESSION_CACHE_TTL_SEC = 60.0

# Cache phiên đăng nhập trên RAM để tránh query UserSessions lặp lại trên mỗi cú bấm
_SESSION_CACHE: dict[str, tuple[dict, int, float]] = {}
_SESSION_CACHE_LOCK = threading.Lock()


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    if stored_hash.startswith("PLAIN_INIT:"):
        expected = stored_hash.split("PLAIN_INIT:", 1)[1]
        return hmac.compare_digest(password, expected)
    try:
        alg, iters_s, salt, digest_hex = stored_hash.split("$", 3)
        if alg != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), int(iters_s))
        return hmac.compare_digest(dk.hex(), digest_hex)
    except Exception:
        return False


def create_session(shop_id: int) -> str:
    token = secrets.token_urlsafe(36)
    expires_ms = int(time.time() * 1000) + SESSION_TTL_MS
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"INSERT INTO {tbl('UserSessions')} (Token, ShopId, ExpiresAtMs) VALUES (?, ?, ?)",
            (token, shop_id, expires_ms),
        )
    return token


def delete_session(token: str) -> None:
    if not token:
        return
    with _SESSION_CACHE_LOCK:
        _SESSION_CACHE.pop(token, None)
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(f"DELETE FROM {tbl('UserSessions')} WHERE Token = ?", (token,))


def update_cached_username(shop_id: int, new_username: str) -> None:
    with _SESSION_CACHE_LOCK:
        for tok, (shop_dict, exp_ms, cached_until) in list(_SESSION_CACHE.items()):
            if shop_dict.get("shopId") == shop_id:
                updated = {**shop_dict, "username": new_username}
                _SESSION_CACHE[tok] = (updated, exp_ms, cached_until)


def extract_token(request: Request, authorization: Optional[str]) -> Optional[str]:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization.split(" ", 1)[1].strip()
    return request.cookies.get("btl_session")


def get_current_shop(
    request: Request,
    authorization: Optional[str] = Header(default=None),
) -> dict:
    token = extract_token(request, authorization)
    if not token:
        raise HTTPException(status_code=401, detail="Vui lòng đăng nhập để tiếp tục.")

    now_ms = int(time.time() * 1000)
    now_mono = time.monotonic()

    with _SESSION_CACHE_LOCK:
        cached = _SESSION_CACHE.get(token)
        if cached:
            shop_dict, exp_ms, cached_until = cached
            if now_mono < cached_until and now_ms < exp_ms:
                return shop_dict
            _SESSION_CACHE.pop(token, None)

    with get_conn(commit=False) as conn:
        cur = conn.cursor()
        cur.execute(
            f"""
            SELECT s.Id, s.Username, s.OwnerName, sess.ExpiresAtMs
            FROM {tbl('UserSessions')} sess
            JOIN {tbl('Shops')} s ON s.Id = sess.ShopId
            WHERE sess.Token = ?
            """,
            (token,),
        )
        row = cur.fetchone()
        if not row or int(row[3]) < now_ms:
            raise HTTPException(status_code=401, detail="Phiên đăng nhập đã hết hạn, vui lòng đăng nhập lại.")
        exp_ms = int(row[3])
        shop_dict = {
            "shopId": int(row[0]),
            "username": row[1],
            "ownerName": row[2],
            "token": token,
        }

    with _SESSION_CACHE_LOCK:
        _SESSION_CACHE[token] = (shop_dict, exp_ms, now_mono + SESSION_CACHE_TTL_SEC)
    return shop_dict
