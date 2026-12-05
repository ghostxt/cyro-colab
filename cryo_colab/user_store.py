# -*- coding: utf-8 -*-
"""模块 8：SQLite 多用户认证、scrypt 密码哈希、抗代理 IP 漂移签名会话与会话级 CU 估算账本。"""
from __future__ import annotations

import contextlib, hashlib, hmac, os, re, secrets, sqlite3, threading, time
from pathlib import Path
from typing import Dict, List, Optional

from . import config

VALID_USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,31}$")
VALID_ROLES = {"admin", "user"}
SCRYPT_N, SCRYPT_R, SCRYPT_P, SCRYPT_DKLEN = 16384, 8, 1, 32
MAX_LOGIN_FAILURES, MAX_IP_FAILURES, FAIL_WINDOW_SEC, LOCKOUT_SEC, DEFAULT_SESSION_TTL = 5, 20, 300.0, 60.0, 604800
_UNSET = object()
_DB_LOCK, _RATE_LOCK = threading.RLock(), threading.RLock()
_FAILURES: Dict[str, List[float]] = {}
_LOCKED_UNTIL: Dict[str, float] = {}
_DUMMY_HASH = "scrypt$16384$8$1$" + ("00" * 16) + "$" + ("00" * 32)
_SCHEMA_SQL = (
    "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
    "CREATE TABLE IF NOT EXISTS users ("
    "  username TEXT PRIMARY KEY, password_hash TEXT NOT NULL, role TEXT NOT NULL,"
    "  disabled INTEGER NOT NULL DEFAULT 0, token_version INTEGER NOT NULL DEFAULT 1,"
    "  cu_used REAL NOT NULL DEFAULT 0.0, cu_limit REAL, created_at REAL NOT NULL, updated_at REAL NOT NULL);"
    "CREATE TABLE IF NOT EXISTS cu_sessions ("
    "  id INTEGER PRIMARY KEY AUTOINCREMENT, app_name TEXT NOT NULL, username TEXT NOT NULL,"
    "  gpu TEXT NOT NULL, started_at REAL NOT NULL, updated_at REAL NOT NULL,"
    "  ended_at REAL, cu_burned REAL NOT NULL DEFAULT 0.0, end_reason TEXT NOT NULL DEFAULT '');"
    "CREATE TABLE IF NOT EXISTS revoked_sessions (token_hash TEXT PRIMARY KEY, expires_at INTEGER NOT NULL);"
)


class AuthRateLimitError(PermissionError):
    """单用户名登录失败过多触发短时冷却（不按共享代理出口 IP 封锁）。"""
    def __init__(self, retry_after: int):
        self.retry_after = max(1, int(retry_after))
        super().__init__("登录失败次数过多，请 %d 秒后重试" % self.retry_after)


def _default_auth_db_path() -> Path:
    override = os.environ.get("CRYO_AUTH_DB")
    return Path(override).expanduser() if override else (Path.home() / ".config" / "cryo-colab" / "auth.db")

AUTH_DB_PATH = _default_auth_db_path()

def reset_rate_limits() -> None:
    with _RATE_LOCK: _FAILURES.clear(); _LOCKED_UNTIL.clear()

def validate_username(username: str) -> str:
    value = str(username or "").strip().lower()
    if not VALID_USERNAME_RE.fullmatch(value) or ".." in value:
        raise ValueError("非法用户名：仅允许小写字母或数字开头，含字母/数字/点/下划线/连字符（2-32 位）")
    return value

def validate_password(password: str) -> str:
    if not isinstance(password, str) or not (8 <= len(password) <= 128):
        raise ValueError("密码长度须在 8 到 128 位之间")
    return password

def _validate_cu_limit(cu_limit) -> Optional[float]:
    if cu_limit is None or cu_limit == "": return None
    val = float(cu_limit)
    if val <= 0: raise ValueError("CU 配额上限必须大于 0（留空表示不限）")
    return round(val, 4)

def hash_password(password: str) -> str:
    validate_password(password)
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=SCRYPT_DKLEN)
    return "scrypt$%d$%d$%d$%s$%s" % (SCRYPT_N, SCRYPT_R, SCRYPT_P, salt.hex(), digest.hex())

def verify_password(password: str, stored_hash: str) -> bool:
    if not isinstance(password, str) or not password or len(password) > 256: return False
    try:
        scheme, n_s, r_s, p_s, salt_hex, digest_hex = str(stored_hash).split("$")
        if scheme != "scrypt": return False
        raw_salt, raw_dig = bytes.fromhex(salt_hex), bytes.fromhex(digest_hex)
        derived = hashlib.scrypt(password.encode("utf-8"), salt=raw_salt, n=int(n_s), r=int(r_s), p=int(p_s), dklen=len(raw_dig))
        return hmac.compare_digest(derived, raw_dig)
    except Exception:
        return False

def _prepare_db_file(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError): os.chmod(path.parent, 0o700)
    if not path.exists(): os.close(os.open(str(path), os.O_CREAT | os.O_WRONLY, 0o600))
    with contextlib.suppress(OSError): os.chmod(path, 0o600)

@contextlib.contextmanager
def _db():
    with _DB_LOCK:
        _prepare_db_file(AUTH_DB_PATH)
        conn = sqlite3.connect(str(AUTH_DB_PATH), timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL"); conn.executescript(_SCHEMA_SQL)
            yield conn; conn.commit()
        except Exception: conn.rollback(); raise
        finally: conn.close()

def _user_dict(row: sqlite3.Row) -> dict:
    return {"username": row["username"], "role": row["role"], "disabled": bool(row["disabled"]),
            "cu_used": round(float(row["cu_used"]), 4),
            "cu_limit": round(float(row["cu_limit"]), 4) if row["cu_limit"] is not None else None,
            "created_at": float(row["created_at"]), "updated_at": float(row["updated_at"])}

def _cookie_secret(conn: sqlite3.Connection) -> bytes:
    env_sec = (os.environ.get("CRYO_SESSION_SECRET") or "").strip()
    if len(env_sec) >= 16: return env_sec.encode("utf-8")
    row = conn.execute("SELECT value FROM meta WHERE key='cookie_secret'").fetchone()
    if row is not None: return row["value"].encode("utf-8")
    generated = secrets.token_hex(32)
    conn.execute("INSERT INTO meta(key, value) VALUES('cookie_secret', ?)", (generated,))
    return generated.encode("utf-8")

def _active_admin_count(conn: sqlite3.Connection, exclude: str = "") -> int:
    return int(conn.execute("SELECT COUNT(*) AS c FROM users WHERE role='admin' AND disabled=0 AND username != ?", (exclude,)).fetchone()["c"])

def ensure_initialized() -> bool:
    """初始化表结构；若尚无启用管理员且配置了 CRYO_ADMIN_PASSWORD，自动播种管理员。"""
    seed = (os.environ.get("CRYO_ADMIN_PASSWORD") or "").strip()
    with _db() as conn:
        _cookie_secret(conn)
        if _active_admin_count(conn) > 0: return True
        if len(seed) >= 8 and conn.execute("SELECT 1 FROM users WHERE username='admin'").fetchone() is None:
            now = time.time()
            conn.execute("INSERT INTO users(username, password_hash, role, disabled, token_version, cu_used, cu_limit,"
                         " created_at, updated_at) VALUES('admin', ?, 'admin', 0, 1, 0.0, NULL, ?, ?)", (hash_password(seed), now, now))
            return True
        return False

def create_user(username: str, password: str, role: str = "user", cu_limit=None) -> dict:
    uname = validate_username(username)
    if role not in VALID_ROLES: raise ValueError("不支持的角色: " + str(role))
    limit_val, pwd_hash, now = _validate_cu_limit(cu_limit), hash_password(password), time.time()
    with _db() as conn:
        if conn.execute("SELECT 1 FROM users WHERE username=?", (uname,)).fetchone() is not None: raise ValueError("用户名已存在: " + uname)
        conn.execute("INSERT INTO users(username, password_hash, role, disabled, token_version, cu_used, cu_limit,"
                     " created_at, updated_at) VALUES(?, ?, ?, 0, 1, 0.0, ?, ?, ?)", (uname, pwd_hash, role, limit_val, now, now))
        return _user_dict(conn.execute("SELECT * FROM users WHERE username=?", (uname,)).fetchone())

def upsert_cli_password(username: str, new_password: str) -> dict:
    uname, pwd_hash, now = validate_username(username), hash_password(new_password), time.time()
    with _db() as conn:
        row = conn.execute("SELECT * FROM users WHERE username=?", (uname,)).fetchone()
        if row is None:
            role = "admin" if (uname == "admin" or _active_admin_count(conn) == 0) else "user"
            conn.execute("INSERT INTO users(username, password_hash, role, disabled, token_version, cu_used, cu_limit,"
                         " created_at, updated_at) VALUES(?, ?, ?, 0, 1, 0.0, NULL, ?, ?)", (uname, pwd_hash, role, now, now))
        else:
            dis = 0 if row["role"] == "admin" else row["disabled"]
            conn.execute("UPDATE users SET password_hash=?, disabled=?, token_version=token_version+1, updated_at=?"
                         " WHERE username=?", (pwd_hash, dis, now, uname))
        out = _user_dict(conn.execute("SELECT * FROM users WHERE username=?", (uname,)).fetchone())
    _clear_failures(uname)
    return out

def _norm_ip(client_ip: str) -> str:
    return (str(client_ip or "").strip()[:64] or "local")

def _check_rate_limit(uname: str, ip: str) -> None:
    now = time.time()
    with _RATE_LOCK:
        for key in ("p:" + ip + ":" + uname, "i:" + ip):
            until = _LOCKED_UNTIL.get(key, 0.0)
            if until > now: raise AuthRateLimitError(int(until - now) + 1)

def _record_failure(uname: str, ip: str) -> None:
    now = time.time()
    with _RATE_LOCK:
        if len(_FAILURES) > 2048:
            cutoff = now - FAIL_WINDOW_SEC
            for k in [x for x, ts in _FAILURES.items() if not ts or ts[-1] <= cutoff]: _FAILURES.pop(k, None)
            for k in [x for x, u in _LOCKED_UNTIL.items() if u <= now]: _LOCKED_UNTIL.pop(k, None)
            if len(_FAILURES) > 2048:
                for k in sorted(_FAILURES, key=lambda x: _FAILURES[x][-1])[:len(_FAILURES) - 1536]: _FAILURES.pop(k, None)
        for key, limit in (("p:" + ip + ":" + uname, MAX_LOGIN_FAILURES), ("i:" + ip, MAX_IP_FAILURES)):
            recent = [t for t in _FAILURES.get(key, []) if now - t < FAIL_WINDOW_SEC] + [now]
            if len(recent) >= limit: _LOCKED_UNTIL[key] = now + LOCKOUT_SEC; _FAILURES.pop(key, None)
            else: _FAILURES[key] = recent

def _clear_failures(uname: str, ip: str = "") -> None:
    with _RATE_LOCK:
        if ip: _FAILURES.pop("p:" + ip + ":" + uname, None); _LOCKED_UNTIL.pop("p:" + ip + ":" + uname, None)
        else:
            suf = ":" + uname
            for d in (_FAILURES, _LOCKED_UNTIL):
                for k in [x for x in d if x.startswith("p:") and x.endswith(suf)]: d.pop(k, None)

def authenticate(username: str, password: str, client_ip: str = "") -> dict:
    ensure_initialized()
    ip = _norm_ip(client_ip)
    try: uname = validate_username(username)
    except ValueError: _record_failure("_invalid", ip); raise PermissionError("用户名或密码错误")
    _check_rate_limit(uname, ip)
    with _db() as conn: row = conn.execute("SELECT * FROM users WHERE username=?", (uname,)).fetchone()
    if row is None:
        verify_password(password or "x", _DUMMY_HASH); _record_failure(uname, ip)
        raise PermissionError("用户名或密码错误")
    if not verify_password(password, row["password_hash"]):
        _record_failure(uname, ip); raise PermissionError("用户名或密码错误")
    if row["disabled"]: raise PermissionError("账号已被禁用")
    _clear_failures(uname, ip)
    return _user_dict(row)

def change_own_password(username: str, old_password: str, new_password: str) -> None:
    uname, new_hash = validate_username(username), hash_password(new_password)
    with _db() as conn:
        row = conn.execute("SELECT * FROM users WHERE username=?", (uname,)).fetchone()
        if row is None or not verify_password(old_password, row["password_hash"]): raise PermissionError("当前密码错误")
        conn.execute("UPDATE users SET password_hash=?, token_version=token_version+1, updated_at=? WHERE username=?", (new_hash, time.time(), uname))
    _clear_failures(uname)

def admin_reset_password(username: str, new_password: str) -> None:
    uname, new_hash = validate_username(username), hash_password(new_password)
    with _db() as conn:
        cur = conn.execute("UPDATE users SET password_hash=?, token_version=token_version+1, updated_at=? WHERE username=?", (new_hash, time.time(), uname))
        if cur.rowcount == 0: raise KeyError("用户不存在: " + uname)
    _clear_failures(uname)

def update_user(username: str, *, role: Optional[str] = None, disabled: Optional[bool] = None, cu_limit=_UNSET, reset_cu_used: bool = False) -> dict:
    uname = validate_username(username)
    if role is not None and role not in VALID_ROLES: raise ValueError("不支持的角色: " + str(role))
    limit_val = _validate_cu_limit(cu_limit) if cu_limit is not _UNSET else _UNSET
    with _db() as conn:
        row = conn.execute("SELECT * FROM users WHERE username=?", (uname,)).fetchone()
        if row is None: raise KeyError("用户不存在: " + uname)
        next_role, next_dis = (row["role"] if role is None else role), (bool(row["disabled"]) if disabled is None else bool(disabled))
        if row["role"] == "admin" and not row["disabled"] and (next_role != "admin" or next_dis) and _active_admin_count(conn, exclude=uname) == 0:
            raise ValueError("至少保留一名启用的管理员")
        bump = int(next_dis != bool(row["disabled"]) or next_role != row["role"])
        next_used, next_limit = (0.0 if reset_cu_used else float(row["cu_used"])), (row["cu_limit"] if limit_val is _UNSET else limit_val)
        conn.execute("UPDATE users SET role=?, disabled=?, cu_used=?, cu_limit=?, token_version=token_version+?, updated_at=? WHERE username=?",
                     (next_role, int(next_dis), next_used, next_limit, bump, time.time(), uname))
        return _user_dict(conn.execute("SELECT * FROM users WHERE username=?", (uname,)).fetchone())

def delete_user(username: str, actor: str = "") -> None:
    uname = validate_username(username)
    if actor and uname == actor.strip().lower(): raise ValueError("不能删除当前登录账号")
    with _db() as conn:
        row = conn.execute("SELECT * FROM users WHERE username=?", (uname,)).fetchone()
        if row is None: raise KeyError("用户不存在: " + uname)
        if row["role"] == "admin" and not row["disabled"] and _active_admin_count(conn, exclude=uname) == 0: raise ValueError("至少保留一名启用的管理员")
        conn.execute("DELETE FROM users WHERE username=?", (uname,))

def _csrf_hex(sec: bytes, session_token: str) -> str: return hmac.new(sec, ("csrf:" + session_token).encode("utf-8"), hashlib.sha256).hexdigest()[:32]
def csrf_for_session(session_token: str) -> str:
    with _db() as conn: return _csrf_hex(_cookie_secret(conn), session_token)

def issue_session(username: str, ttl_sec: int = DEFAULT_SESSION_TTL) -> tuple:
    uname, ttl = validate_username(username), int(os.environ.get("CRYO_SESSION_TTL_SEC") or ttl_sec)
    with _db() as conn:
        row = conn.execute("SELECT * FROM users WHERE username=? AND disabled=0", (uname,)).fetchone()
        if row is None: raise PermissionError("账号不存在或已禁用")
        sec = _cookie_secret(conn)
    payload = "%s:%d:%d:%s" % (uname, int(time.time()) + max(60, ttl), int(row["token_version"]), secrets.token_hex(12))
    tok = payload + ":" + hmac.new(sec, payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return tok, _csrf_hex(sec, tok)

def revoke_session(session_token: str) -> None:
    parts = str(session_token or "").split(":")
    if len(parts) != 5: return
    try: exp = int(parts[1])
    except ValueError: return
    th = hashlib.sha256(session_token.encode("utf-8")).hexdigest()
    with _db() as conn:
        conn.execute("DELETE FROM revoked_sessions WHERE expires_at <= ?", (int(time.time()),))
        conn.execute("INSERT OR REPLACE INTO revoked_sessions(token_hash, expires_at) VALUES(?, ?)", (th, exp))

def verify_session(session_token: str) -> Optional[dict]:
    parts = str(session_token or "").split(":")
    if len(parts) != 5: return None
    uname, exp_s, ver_s, nonce, sig = parts
    try: exp, ver = int(exp_s), int(ver_s)
    except ValueError: return None
    if exp <= int(time.time()) or not nonce: return None
    payload = "%s:%d:%d:%s" % (uname, exp, ver, nonce)
    th = hashlib.sha256(session_token.encode("utf-8")).hexdigest()
    with _db() as conn:
        sec = _cookie_secret(conn)
        if not hmac.compare_digest(sig, hmac.new(sec, payload.encode("utf-8"), hashlib.sha256).hexdigest()): return None
        if conn.execute("SELECT 1 FROM revoked_sessions WHERE token_hash=?", (th,)).fetchone() is not None: return None
        row = conn.execute("SELECT * FROM users WHERE username=?", (uname,)).fetchone()
    if row is None or row["disabled"] or int(row["token_version"]) != ver: return None
    return dict(_user_dict(row), csrf_token=_csrf_hex(sec, session_token))

def compute_app_rate(gpu: str, live_total_rate: Optional[float], active_gpus: List[str]) -> float:
    weight = config.FALLBACK_RATES_UNVERIFIED.get(gpu, 2.0)
    if not live_total_rate or live_total_rate <= 0: return float(weight)
    if len(active_gpus) <= 1: return float(live_total_rate)
    total_w = sum(config.FALLBACK_RATES_UNVERIFIED.get(g, 2.0) for g in active_gpus) or weight
    return float(live_total_rate) * (weight / total_w)

def check_can_start(username: str) -> dict:
    uname = validate_username(username)
    with _db() as conn:
        row = conn.execute("SELECT * FROM users WHERE username=?", (uname,)).fetchone()
    if row is None or row["disabled"]: raise PermissionError("账号不存在或已禁用")
    used, limit = float(row["cu_used"]), (float(row["cu_limit"]) if row["cu_limit"] is not None else None)
    if limit is not None and used >= limit:
        raise PermissionError("已达个人 CU 配额上限 (%.2f / %.2f CU)" % (used, limit))
    return _user_dict(row)

def begin_cu_session(app_name: str, username: str, gpu: str) -> int:
    if not username: return 0
    now = time.time()
    with _db() as conn:
        if conn.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone() is None: return 0
        conn.execute("UPDATE cu_sessions SET ended_at=?, end_reason='superseded' WHERE app_name=? AND ended_at IS NULL", (now, app_name))
        cur = conn.execute("INSERT INTO cu_sessions(app_name, username, gpu, started_at, updated_at, cu_burned) VALUES(?,?,?,?,?,0.0)",
                           (app_name, username, gpu, now, now))
        return int(cur.lastrowid or 0)

def record_cu_delta(session_id: int, delta_cu: float, now: Optional[float] = None) -> Optional[dict]:
    if session_id <= 0 or delta_cu < 0: return None
    ts = float(time.time() if now is None else now)
    with _db() as conn:
        sess = conn.execute("SELECT username FROM cu_sessions WHERE id=? AND ended_at IS NULL", (session_id,)).fetchone()
        if sess is None: return None
        uname = sess["username"]
        conn.execute("UPDATE cu_sessions SET cu_burned=cu_burned+?, updated_at=? WHERE id=?", (float(delta_cu), ts, session_id))
        conn.execute("UPDATE users SET cu_used=cu_used+?, updated_at=? WHERE username=?", (float(delta_cu), ts, uname))
        row = conn.execute("SELECT * FROM users WHERE username=?", (uname,)).fetchone()
    if row is None: return None
    info = _user_dict(row)
    return dict(info, over_quota=(info["cu_limit"] is not None and info["cu_used"] >= info["cu_limit"]))

def end_cu_session(session_id: int, reason: str = "stopped") -> None:
    if session_id <= 0: return
    now = time.time()
    with _db() as conn:
        conn.execute("UPDATE cu_sessions SET ended_at=?, updated_at=?, end_reason=? WHERE id=? AND ended_at IS NULL",
                     (now, now, str(reason or "stopped")[:64], session_id))

def list_users() -> List[dict]:
    ensure_initialized()
    with _db() as conn:
        return [_user_dict(r) for r in conn.execute("SELECT * FROM users ORDER BY role ASC, username ASC").fetchall()]

def list_cu_sessions(limit: int = 30, username: Optional[str] = None) -> List[dict]:
    cap = max(1, min(200, int(limit)))
    with _db() as conn:
        rows = (conn.execute("SELECT * FROM cu_sessions WHERE username=? ORDER BY id DESC LIMIT ?", (validate_username(username), cap)).fetchall()
                if username else conn.execute("SELECT * FROM cu_sessions ORDER BY id DESC LIMIT ?", (cap,)).fetchall())
    return [{"id": int(r["id"]), "app_name": r["app_name"], "username": r["username"], "gpu": r["gpu"],
             "started_at": float(r["started_at"]), "updated_at": float(r["updated_at"]),
             "ended_at": float(r["ended_at"]) if r["ended_at"] is not None else None,
             "cu_burned": round(float(r["cu_burned"]), 4), "end_reason": r["end_reason"]} for r in rows]
