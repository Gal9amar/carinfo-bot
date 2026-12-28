"""
Turso database layer.
All tables are created on first run via init_db().

Transport: Turso HTTP pipeline (POST /v2/pipeline) via httpx when a remote
Turso URL + token are configured — true async, no GIL held across the
round-trip, and execute_batch() sends many statements in one request.
libsql-experimental remains the fallback (local file DBs, tests, and any
HTTP transport failure), so callers keep the same execute() interface.
Set DB_TRANSPORT=libsql to force the old path.
"""

import os
import time
import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
import libsql_experimental as libsql

_URL   = os.environ.get("TURSO_DATABASE_URL", "")
_TOKEN = os.environ.get("TURSO_AUTH_TOKEN", "")

# One libsql connection per worker thread: queries run off the event loop and
# independent requests (asyncio.gather) overlap their Turso round-trips.
_POOL_SIZE = 6
_executor  = ThreadPoolExecutor(max_workers=_POOL_SIZE, thread_name_prefix="db")
_local     = threading.local()


def _get_conn():
    conn = getattr(_local, "conn", None)
    if conn is None:
        # isolation_level=None = autocommit. With the default ("DEFERRED") the libsql binding sends BEGIN before every
        # INSERT/UPDATE/DELETE and COMMIT after it: 3 network round trips per write instead of 1. Every statement is
        # already committed right after it runs (see _run), so single-statement semantics are unchanged.
        try:
            conn = libsql.connect(database=_URL, auth_token=_TOKEN, isolation_level=None)
        except TypeError:           # an old binding without the parameter
            conn = libsql.connect(database=_URL, auth_token=_TOKEN)
        _local.conn = conn
    return conn


def _reset_conn():
    _local.conn = None


class _Result:
    """Wraps libsql cursor to match the interface used in users.py."""
    def __init__(self, rows, columns):
        self.rows    = rows
        self.columns = [type("Col", (), {"name": c})() for c in columns]


# ── Turso HTTP pipeline transport ──────────────────────────────────────────

import base64 as _base64
import logging as _logging

_log = _logging.getLogger(__name__)


def _http_base() -> str:
    """https:// base for the pipeline API, or '' when HTTP transport is off."""
    if os.environ.get("DB_TRANSPORT", "").lower() == "libsql":
        return ""
    url = (_URL or "").strip()
    if not url or not _TOKEN:
        return ""
    if url.startswith("libsql://"):
        url = "https://" + url[len("libsql://"):]
    elif url.startswith("wss://"):
        url = "https://" + url[len("wss://"):]
    if not url.startswith("https://"):
        return ""
    return url.rstrip("/")


_HTTP_BASE = _http_base()
_http_client = None


def _get_http_client():
    global _http_client
    if _http_client is None:
        import httpx
        _http_client = httpx.AsyncClient(
            base_url=_HTTP_BASE,
            headers={"Authorization": f"Bearer {_TOKEN}"},
            timeout=httpx.Timeout(30.0, connect=10.0),
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )
    return _http_client


def _encode_value(v) -> dict:
    if v is None:
        return {"type": "null"}
    if isinstance(v, bool):
        return {"type": "integer", "value": str(int(v))}
    if isinstance(v, int):
        return {"type": "integer", "value": str(v)}
    if isinstance(v, float):
        return {"type": "float", "value": v}
    if isinstance(v, (bytes, bytearray)):
        return {"type": "blob", "base64": _base64.b64encode(bytes(v)).decode()}
    return {"type": "text", "value": str(v)}


def _decode_value(v: dict):
    t = v.get("type")
    if t == "null":
        return None
    if t == "integer":
        return int(v["value"])
    if t == "float":
        return float(v["value"])
    if t == "blob":
        return _base64.b64decode(v.get("base64", ""))
    return v.get("value")


class _TransportError(Exception):
    """HTTP transport failed (network/5xx/auth): caller may fall back to libsql."""


async def _pipeline(statements: list[tuple[str, tuple]]) -> list[_Result]:
    """Run statements in ONE HTTP request. Raises _TransportError for transport
    failures and RuntimeError (with the server message) for SQL errors."""
    requests = [
        {"type": "execute",
         "stmt": {"sql": sql, "args": [_encode_value(a) for a in args]}}
        for sql, args in statements
    ]
    requests.append({"type": "close"})
    try:
        resp = await _get_http_client().post("/v2/pipeline", json={"requests": requests})
    except Exception as e:
        raise _TransportError(f"{type(e).__name__}: {e}") from e
    if resp.status_code != 200:
        raise _TransportError(f"HTTP {resp.status_code}")
    try:
        payload = resp.json()
        results = payload["results"]
    except Exception as e:
        raise _TransportError(f"bad pipeline response: {e}") from e
    out: list[_Result] = []
    for item in results[:len(statements)]:
        if item.get("type") == "error":
            err = item.get("error") or {}
            raise RuntimeError(err.get("message") or "SQL error")
        result = (item.get("response") or {}).get("result") or {}
        cols = [c.get("name", "") for c in result.get("cols", [])]
        rows = [tuple(_decode_value(v) for v in row) for row in result.get("rows", [])]
        out.append(_Result(rows, cols))
    if len(out) != len(statements):
        raise _TransportError("pipeline returned fewer results than statements")
    return out


async def execute_batch(statements: list[tuple[str, list | tuple]]) -> list[_Result]:
    """Many statements, one round-trip (HTTP pipeline; sequential libsql fallback)."""
    norm = [(sql, tuple(args or ())) for sql, args in statements]
    if _HTTP_BASE:
        try:
            return await _pipeline(norm)
        except _TransportError as e:
            _log.warning("Turso HTTP batch failed (%s); falling back to libsql", e)
    return [await execute(sql, list(args)) for sql, args in norm]


def _schema_signature() -> str:
    """Hash of init_db's own source (+ admin id): changes whenever the schema/seed code changes."""
    import hashlib
    import inspect
    src = inspect.getsource(_init_core) + os.environ.get("ADMIN_TELEGRAM_ID", "")
    return hashlib.sha1(src.encode("utf-8")).hexdigest()


async def init_db() -> None:
    """Create/migrate the core schema, then the per-module tables.

    The core part is ~220 sequential Turso round trips (25-110 s from Render) and used to run on the event loop at
    every start, freezing the bot. It now runs only when `_init_core`'s source changed (signature stored in
    bot_settings.schema_sig), and then on a worker thread. The per-module inits always run (they also fill caches)."""
    sig = _schema_signature()
    try:
        r = await execute("SELECT value FROM bot_settings WHERE key='schema_sig'")
        current = bool(r.rows) and r.rows[0][0] == sig
    except Exception:
        current = False          # first run / table missing
    if not current:
        await asyncio.get_running_loop().run_in_executor(_executor, _init_core)
        await execute(
            "INSERT INTO bot_settings (key, value) VALUES ('schema_sig', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", [sig],
        )
    await _init_modules()


def _init_core() -> None:
    conn = _get_conn()
    statements = [
        """
        CREATE TABLE IF NOT EXISTS users (
            user_id        INTEGER PRIMARY KEY,
            username       TEXT DEFAULT '',
            full_name      TEXT DEFAULT '',
            searches_done  INTEGER DEFAULT 0,
            searches_quota INTEGER DEFAULT 20,
            first_seen     TEXT DEFAULT (datetime('now')),
            last_seen      TEXT DEFAULT (datetime('now')),
            last_plate     TEXT DEFAULT '',
            blocked        INTEGER DEFAULT 0,
            quota_expires  TEXT DEFAULT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS codes (
            code        TEXT PRIMARY KEY,
            searches    INTEGER DEFAULT 0,
            unlimited   INTEGER DEFAULT 0,
            single_use  INTEGER DEFAULT 1,
            expires     TEXT,
            used_by     INTEGER,
            used_at     TEXT,
            created     TEXT DEFAULT (datetime('now'))
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS grants (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id     INTEGER NOT NULL,
            granted_by  INTEGER NOT NULL,
            searches    INTEGER NOT NULL,
            note        TEXT DEFAULT '',
            granted_at  TEXT DEFAULT (datetime('now'))
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS user_codes (
            user_id INTEGER NOT NULL,
            code    TEXT NOT NULL,
            PRIMARY KEY (user_id, code)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS search_history (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id     INTEGER NOT NULL,
            plate       TEXT NOT NULL,
            searched_at TEXT DEFAULT (datetime('now'))
        )
        """,
    ]
    migrations = [
        "ALTER TABLE users ADD COLUMN quota_expires TEXT DEFAULT NULL",
        "ALTER TABLE users ADD COLUMN channel TEXT DEFAULT 'telegram'",
        """CREATE TABLE IF NOT EXISTS pending_payments (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            ref         TEXT NOT NULL UNIQUE,
            phone       TEXT NOT NULL,
            searches    INTEGER NOT NULL,
            price       INTEGER NOT NULL,
            label       TEXT NOT NULL,
            created_at  TEXT DEFAULT (datetime('now'))
        )""",
        "ALTER TABLE packages ADD COLUMN image_url TEXT DEFAULT ''",
        "ALTER TABLE packages ADD COLUMN display_order INTEGER DEFAULT 0",
        """CREATE TABLE IF NOT EXISTS tickets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    username    TEXT    DEFAULT '',
    full_name   TEXT    DEFAULT '',
    subject     TEXT    NOT NULL,
    message     TEXT    NOT NULL,
    status      TEXT    DEFAULT 'open',
    created_at  TEXT    DEFAULT (datetime('now')),
    updated_at  TEXT    DEFAULT (datetime('now'))
)""",
        """CREATE TABLE IF NOT EXISTS ticket_replies (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id   INTEGER NOT NULL,
    sender_id   INTEGER NOT NULL,
    sender_name TEXT    DEFAULT '',
    is_admin    INTEGER DEFAULT 0,
    message     TEXT    NOT NULL,
    created_at  TEXT    DEFAULT (datetime('now'))
)""",
        "ALTER TABLE tickets ADD COLUMN image_url TEXT DEFAULT ''",
        "ALTER TABLE ticket_replies ADD COLUMN image_url TEXT DEFAULT ''",
        """CREATE TABLE IF NOT EXISTS activity_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type  TEXT    NOT NULL,
    user_id     INTEGER DEFAULT 0,
    username    TEXT    DEFAULT '',
    description TEXT    NOT NULL,
    created_at  TEXT    DEFAULT (datetime('now'))
)""",
        "ALTER TABLE users ADD COLUMN referred_by INTEGER DEFAULT NULL",
        "ALTER TABLE users ADD COLUMN consent_version INTEGER DEFAULT 0",
        "ALTER TABLE users ADD COLUMN consent_at TEXT DEFAULT NULL",
        """CREATE TABLE IF NOT EXISTS referrals (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    referrer_id INTEGER NOT NULL,
    referee_id  INTEGER NOT NULL,
    bonus       INTEGER NOT NULL DEFAULT 10,
    joined_at   TEXT    DEFAULT (datetime('now'))
)""",
        "ALTER TABLE referrals ADD COLUMN bonus_days INTEGER DEFAULT 0",
        """CREATE TABLE IF NOT EXISTS user_groups (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE,
    created_at TEXT DEFAULT (datetime('now'))
)""",
        """CREATE TABLE IF NOT EXISTS user_group_members (
    group_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    PRIMARY KEY (group_id, user_id)
)""",
        """CREATE TABLE IF NOT EXISTS broadcast_history (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    message   TEXT    NOT NULL,
    has_image INTEGER DEFAULT 0,
    sent      INTEGER DEFAULT 0,
    failed    INTEGER DEFAULT 0,
    sent_at   TEXT    DEFAULT (datetime('now'))
)""",
    ]
    migrations.append("""CREATE TABLE IF NOT EXISTS yad2_watches (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    make       TEXT NOT NULL,
    model      TEXT NOT NULL DEFAULT '',
    year       INTEGER,
    seen_ids   TEXT DEFAULT '[]',
    active     INTEGER DEFAULT 1,
    created_at TEXT DEFAULT (datetime('now'))
)""")
    migrations.append("ALTER TABLE users ADD COLUMN member_id INTEGER DEFAULT NULL")
    migrations.append("ALTER TABLE pending_payments ADD COLUMN paypal_order_id TEXT DEFAULT ''")
    migrations.append("ALTER TABLE pending_payments ADD COLUMN duration_months INTEGER DEFAULT 1")
    migrations.append("ALTER TABLE paypal_transactions ADD COLUMN duration_months INTEGER DEFAULT 1")
    migrations.append("""CREATE TABLE IF NOT EXISTS paypal_transactions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ref             TEXT NOT NULL,
    paypal_order_id TEXT DEFAULT '',
    user_id         INTEGER NOT NULL,
    amount          REAL NOT NULL,
    currency        TEXT DEFAULT 'ILS',
    label           TEXT NOT NULL,
    searches        INTEGER NOT NULL,
    status          TEXT DEFAULT 'created',
    error           TEXT DEFAULT '',
    created_at      TEXT DEFAULT (datetime('now')),
    updated_at      TEXT DEFAULT (datetime('now'))
)""")
    migrations.append("ALTER TABLE users ADD COLUMN watch_quota INTEGER DEFAULT NULL")
    migrations.append("""CREATE TABLE IF NOT EXISTS sent_messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    kind       TEXT NOT NULL DEFAULT 'system',
    text       TEXT NOT NULL,
    sent_at    TEXT DEFAULT (datetime('now'))
)""")
    migrations.append("""CREATE TABLE IF NOT EXISTS payment_methods (
    id                       INTEGER PRIMARY KEY AUTOINCREMENT,
    name                     TEXT NOT NULL,
    logo_url                 TEXT NOT NULL DEFAULT '',
    payment_url              TEXT NOT NULL DEFAULT '',
    active                   INTEGER NOT NULL DEFAULT 1,
    display_order            INTEGER NOT NULL DEFAULT 0,
    requires_manual_approval INTEGER NOT NULL DEFAULT 1,
    created_at               TEXT DEFAULT (datetime('now'))
)""")
    migrations.append("ALTER TABLE payment_methods ADD COLUMN requires_manual_approval INTEGER NOT NULL DEFAULT 1")
    migrations.append("""CREATE TABLE IF NOT EXISTS vehicle_notes (
    user_id    INTEGER NOT NULL,
    plate      TEXT NOT NULL,
    note       TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (user_id, plate)
)""")
    migrations.append("ALTER TABLE users ADD COLUMN broadcast_consent INTEGER DEFAULT 1")
    migrations.append("ALTER TABLE users ADD COLUMN plan_id INTEGER DEFAULT NULL")  # subscription plan (packages.id) of a live subscription
    migrations.append("ALTER TABLE codes ADD COLUMN plan_id INTEGER DEFAULT NULL")
    migrations.append("ALTER TABLE pending_payments ADD COLUMN product_id INTEGER DEFAULT NULL")
    migrations.append("ALTER TABLE paypal_transactions ADD COLUMN product_id INTEGER DEFAULT NULL")
    migrations.append("ALTER TABLE paypal_transactions ADD COLUMN delivery_type TEXT DEFAULT NULL")
    migrations.append("ALTER TABLE paypal_transactions ADD COLUMN delivery_content TEXT DEFAULT ''")
    migrations.append("ALTER TABLE paypal_transactions ADD COLUMN package_type TEXT DEFAULT 'searches'")
    migrations.append("ALTER TABLE pending_payments ADD COLUMN product_quantity INTEGER DEFAULT 1")
    migrations.append("ALTER TABLE paypal_transactions ADD COLUMN product_quantity INTEGER DEFAULT 1")
    for _c in ("make", "model", "year", "color"):   # vehicle summary stored with each lookup (history list)
        migrations.append(f"ALTER TABLE search_history ADD COLUMN {_c} TEXT DEFAULT ''")
    # (the first duration_months ALTER above runs before the table exists on a fresh DB — repeat it here)
    migrations.append("ALTER TABLE paypal_transactions ADD COLUMN duration_months INTEGER DEFAULT 1")
    migrations.append("""CREATE TABLE IF NOT EXISTS owned_vehicles (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL,
    plate          TEXT NOT NULL,
    vehicle_data   TEXT NOT NULL DEFAULT '{}',
    purchase_price REAL NOT NULL,
    purchase_km    INTEGER,
    purchase_date  TEXT NOT NULL DEFAULT (datetime('now')),
    status         TEXT NOT NULL DEFAULT 'owned',
    sale_price     REAL,
    sale_date      TEXT
)""")
    migrations.append("ALTER TABLE owned_vehicles ADD COLUMN expenses REAL NOT NULL DEFAULT 0")
    migrations.append("ALTER TABLE owned_vehicles ADD COLUMN notes TEXT NOT NULL DEFAULT ''")
    migrations.append("""CREATE TABLE IF NOT EXISTS owned_vehicle_expenses (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    owned_vehicle_id INTEGER NOT NULL,
    description      TEXT NOT NULL DEFAULT '',
    amount           REAL NOT NULL,
    created_at       TEXT NOT NULL DEFAULT (datetime('now'))
)""")
    migrations.append("""CREATE TABLE IF NOT EXISTS scheduled_broadcasts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    message    TEXT NOT NULL,
    image_b64  TEXT NOT NULL DEFAULT '',
    send_at    TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'pending',
    sent       INTEGER NOT NULL DEFAULT 0,
    failed     INTEGER NOT NULL DEFAULT 0,
    created_by INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    claimed_at TEXT,
    claim_token TEXT,
    sent_at    TEXT
)""")
    migrations.append("""CREATE TABLE IF NOT EXISTS test_reminders (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL,
    plate        TEXT NOT NULL,
    label        TEXT NOT NULL DEFAULT '',
    tokef_dt     TEXT NOT NULL,
    notified     INTEGER,
    last_refresh TEXT,
    active       INTEGER NOT NULL DEFAULT 1,
    source       TEXT NOT NULL DEFAULT 'manual',
    created_at   TEXT NOT NULL DEFAULT (datetime('now'))
)""")
    for sql in statements:
        conn.execute(sql)
    for sql in migrations:
        try:
            conn.execute(sql)
        except Exception:
            pass
    conn.commit()

    indexes = [
        "CREATE INDEX IF NOT EXISTS idx_ugm_user   ON user_group_members(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_ugm_group  ON user_group_members(group_id)",
        "CREATE INDEX IF NOT EXISTS idx_sh_user    ON search_history(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_users_exp  ON users(quota_expires) WHERE quota_expires IS NOT NULL",
        "CREATE INDEX IF NOT EXISTS idx_ov_user    ON owned_vehicles(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_ove_owned  ON owned_vehicle_expenses(owned_vehicle_id)",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_ov_active_unique ON owned_vehicles(user_id, plate) WHERE status='owned'",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_tr_user_plate ON test_reminders(user_id, plate)",
        "CREATE INDEX IF NOT EXISTS idx_sb_status_time ON scheduled_broadcasts(status, send_at)",
        "CREATE INDEX IF NOT EXISTS idx_yw_user    ON yad2_watches(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_tickets_user ON tickets(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_tr_ticket  ON ticket_replies(ticket_id)",
    ]
    for sql in indexes:
        try:
            conn.execute(sql)
        except Exception:
            pass
    conn.commit()

    conn.execute("""
        CREATE TABLE IF NOT EXISTS bot_settings (
            key   TEXT PRIMARY KEY,
            value TEXT NOT NULL DEFAULT ''
        )
    """)
    conn.execute(
        "INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('maintenance', '0')"
    )
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('rich_messages_enabled', '0')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('test_reminders_enabled', '0')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('test_reminders_garage_sync', '0')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('mirror_enabled', '0')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('mirror_miniapp', '1')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('referral_bonus', '10')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('referral_bonus_premium_days', '7')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('welcome_premium_days', '7')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('welcome_plan_id', '0')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('promo_plan_id', '0')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('promo_searches', '0')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('promo_duration_days', '30')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('promo_is_subscriber', '0')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('promo_label', '')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('promo_start', '')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('promo_end', '')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('yad2_market_enabled', '0')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('yad2_market_groups', '[]')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('yad2_market_public', '0')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('yad2_market_public_start', '')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('yad2_market_public_end', '')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('yad2_market_public_label', '')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('yad2_watch_enabled', '0')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('yad2_watch_groups', '[]')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('yad2_watch_public', '0')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('yad2_watch_public_start', '')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('yad2_watch_public_end', '')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('yad2_watch_public_label', '')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('yad2_watch_max', '2')")
    conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('order_sequence', '0')")
    conn.commit()

    # Backfill member_id for existing users that don't have one yet
    rows = conn.execute(
        "SELECT user_id FROM users WHERE member_id IS NULL ORDER BY first_seen ASC, user_id ASC"
    ).fetchall()
    if rows:
        max_row = conn.execute("SELECT COALESCE(MAX(member_id), 0) FROM users").fetchone()
        next_id = (max_row[0] or 0) + 1
        for (uid,) in rows:
            conn.execute("UPDATE users SET member_id=? WHERE user_id=?", (next_id, uid))
            next_id += 1
        conn.commit()

    # Seed the "מנהלים" group and add admin as member
    admin_id = int(os.environ.get("ADMIN_TELEGRAM_ID", "0"))
    if admin_id:
        conn.execute("INSERT OR IGNORE INTO user_groups (name) VALUES ('מנהלים')")
        r = conn.execute("SELECT id FROM user_groups WHERE name='מנהלים'").fetchone()
        if r:
            conn.execute("INSERT OR IGNORE INTO user_group_members (group_id, user_id) VALUES (?, ?)", (r[0], admin_id))
    # Seed the "מנויים" group (members managed automatically)
    conn.execute("INSERT OR IGNORE INTO user_groups (name) VALUES ('מנויים')")
    conn.commit()


async def _init_modules() -> None:
    # independent tables → overlap their round trips on the worker pool instead of ~26 sequential awaits
    from src.packages import init_packages
    from src.admin_grants import init_admin_grants
    from src.products import init_products
    from src.banners import init_banners
    from src.levi import init_levi
    from src.crypto_pay import init_crypto
    from src.plate_watch import init_plate_watch
    from src.price_history import init_price_history
    from src.unreachable import init_unreachable
    await asyncio.gather(init_packages(), init_admin_grants(), init_products(), init_banners(),
                         init_levi(), init_crypto(), init_plate_watch(), init_price_history(), init_unreachable())


async def get_vehicle_note(user_id: int, plate: str) -> str:
    r = await execute(
        "SELECT note FROM vehicle_notes WHERE user_id=? AND plate=?", [user_id, plate]
    )
    return r.rows[0][0] if r.rows else ""


async def save_vehicle_note(user_id: int, plate: str, note: str) -> None:
    await execute(
        "INSERT INTO vehicle_notes (user_id, plate, note, updated_at) VALUES (?, ?, ?, datetime('now')) "
        "ON CONFLICT(user_id, plate) DO UPDATE SET note=excluded.note, updated_at=excluded.updated_at",
        [user_id, plate, note],
    )


_SETTINGS_TTL = 5.0
_settings: dict[str, str] = {}
_settings_at = 0.0
_settings_gen = 0


async def _load_settings() -> dict[str, str]:
    """All bot_settings in ONE query, cached briefly: a request that checks
    a dozen flags used to pay a Turso round-trip for each. Two loops (API and
    bot threads) may race on a refresh; that only costs one extra query."""
    global _settings, _settings_at
    if time.monotonic() - _settings_at < _SETTINGS_TTL:
        return _settings
    gen = _settings_gen
    r = await execute("SELECT key, value FROM bot_settings")
    fresh = {k: (v if v is not None else "") for k, v in r.rows}
    if gen != _settings_gen:    # a write landed while we were reading: don't cache the stale snapshot
        return fresh
    _settings = fresh
    _settings_at = time.monotonic()
    return _settings


async def get_bot_setting(key: str) -> str:
    return (await _load_settings()).get(key, "")


async def set_bot_setting(key: str, value: str) -> None:
    global _settings_at, _settings_gen
    _settings_gen += 1
    await execute(
        "INSERT INTO bot_settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        [key, value],
    )
    _settings_gen += 1
    _settings[key] = value
    _settings_at = 0.0


_CONN_ERRORS = ("502", "bad gateway", "hrana", "connection", "timeout", "stream", "expired", "closed", "broken")


def _run(sql: str, args: tuple) -> _Result:
    # Each worker thread owns its own connection. A stale/expired Turso connection must be dropped by
    # the SAME thread that hit the error (a reset done from another thread would not touch it), so the
    # one retry on a fresh connection happens right here.
    for attempt in range(2):
        conn = _get_conn()
        try:
            cur  = conn.execute(sql, args)
            rows    = cur.fetchall()   # before commit, so INSERT/UPDATE ... RETURNING works
            conn.commit()
            columns = [desc[0] for desc in (cur.description or [])]
            return _Result(rows, columns)
        except Exception as e:
            if attempt == 0 and any(x in str(e).lower() for x in _CONN_ERRORS):
                _reset_conn()
                continue
            raise


_counter_lock = threading.Lock()


def _bump_counter(key: str) -> int:
    with _counter_lock:                      # one process owns the DB: serialise bump+read
        conn = _get_conn()
        conn.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES (?, '0')", (key,))
        conn.execute(
            "UPDATE bot_settings SET value = CAST(COALESCE(NULLIF(value, ''), '0') AS INTEGER) + 1 WHERE key = ?",
            (key,),
        )
        conn.commit()
        return int(conn.execute("SELECT value FROM bot_settings WHERE key = ?", (key,)).fetchall()[0][0])


async def next_counter(key: str) -> int:
    """Atomically increment a bot_settings counter and return the new value (order refs)."""
    loop = asyncio.get_running_loop()
    for attempt in range(5):
        try:
            return await loop.run_in_executor(_executor, _bump_counter, key)
        except Exception as e:
            if "locked" in str(e).lower() and attempt < 4:
                await asyncio.sleep(0.05 * (attempt + 1))
                continue
            raise


async def execute(sql: str, args: list | None = None) -> _Result:
    """Execute via Turso HTTP pipeline when configured; libsql worker-thread
    fallback (local DBs, DB_TRANSPORT=libsql, or HTTP transport failure)."""
    params = tuple(args) if args else ()
    if _HTTP_BASE:
        for attempt in range(3):
            try:
                return (await _pipeline([(sql, params)]))[0]
            except _TransportError as e:
                if attempt < 2:
                    await asyncio.sleep(0.5 * (attempt + 1))
                    continue
                _log.warning("Turso HTTP failed (%s); falling back to libsql", e)
            except RuntimeError as e:
                if "locked" in str(e).lower() and attempt < 2:
                    await asyncio.sleep(0.05 * (attempt + 1))
                    continue
                raise
    loop = asyncio.get_running_loop()
    for attempt in range(5):
        try:
            return await loop.run_in_executor(_executor, _run, sql, params)
        except Exception as e:
            err = str(e).lower()
            if "locked" in err and attempt < 4:   # local file DBs: concurrent writers
                await asyncio.sleep(0.05 * (attempt + 1))
                continue
            if any(x in err for x in _CONN_ERRORS):
                if attempt < 2:
                    await loop.run_in_executor(_executor, _reset_conn)
                    await asyncio.sleep(1.5 * (attempt + 1))
                    continue
            raise
    raise RuntimeError("DB execute failed after 3 attempts")
