from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiosqlite

from .config import settings

DAY_TZ = timezone(timedelta(hours=settings.day_tz_offset))


SCHEMA = """
-- Keep claimed slots even after deletion, cancellation or expiration.
CREATE TABLE IF NOT EXISTS mega_gifts (
    user_id INTEGER PRIMARY KEY,
    granted_at TEXT NOT NULL,
    lifetime INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY,
    username      TEXT,
    first_name    TEXT NOT NULL DEFAULT '',
    last_name     TEXT,
    created_at    TEXT NOT NULL,
    last_seen_at  TEXT NOT NULL,
    is_blocked    INTEGER NOT NULL DEFAULT 0,
    block_reason  TEXT,
    sub_plan      TEXT,
    sub_until     TEXT,
    solves_total  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_users_username ON users(username);

CREATE TABLE IF NOT EXISTS usage_daily (
    user_id INTEGER NOT NULL,
    day     TEXT NOT NULL,
    count   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, day)
);

CREATE TABLE IF NOT EXISTS solves (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    kind        TEXT NOT NULL,
    model       TEXT,
    ok          INTEGER NOT NULL DEFAULT 1,
    error       TEXT,
    duration_ms INTEGER,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_solves_created ON solves(created_at);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS payments (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    charge_id  TEXT NOT NULL UNIQUE,
    user_id    INTEGER NOT NULL,
    stars      INTEGER NOT NULL,
    plan       TEXT NOT NULL,
    days       INTEGER,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_payments_user ON payments(user_id);

-- Preserve historical credits and payment records without creating new wallets.
DROP TRIGGER IF EXISTS init_wallet;
DROP TRIGGER IF EXISTS credit_wallet;

CREATE TABLE IF NOT EXISTS billed_requests (
    user_id INTEGER NOT NULL,
    chat_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    paid INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, chat_id, message_id)
);
CREATE INDEX IF NOT EXISTS daily_free_requests ON billed_requests(user_id,paid,created_at);
DROP TRIGGER IF EXISTS debit_wallet;
"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def today_key() -> str:
    return datetime.now(DAY_TZ).date().isoformat()


def day_start_iso() -> str:
    start = datetime.now(DAY_TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    return iso(start)


def has_mega(user: dict | None) -> bool:
    if not user or user.get("sub_plan") != "mega" or not user.get("sub_until"):
        return False
    try:
        until = datetime.fromisoformat(user["sub_until"])
    except ValueError:
        return False
    return until > utcnow()


def is_forever(user: dict | None) -> bool:
    """Подписка «навсегда» хранится как дата через 100 лет."""
    if not user or not user.get("sub_until"):
        return False
    try:
        until = datetime.fromisoformat(user["sub_until"])
    except ValueError:
        return False
    return until.year >= utcnow().year + 50


def mega_until(current_until: str | None, days: int | None, now: datetime | None = None) -> datetime:
    now = now or utcnow()
    if days is None:
        return now + timedelta(days=36500)
    base = now
    if current_until:
        try:
            until = datetime.fromisoformat(current_until)
            if until > now:
                base = until
        except (TypeError, ValueError):
            pass
    return base + timedelta(days=int(days))


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.conn: aiosqlite.Connection | None = None
        self.revision = 0  # растёт при каждой записи, нужен для авто-бэкапа

    # ---------- lifecycle ----------

    async def connect(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = await aiosqlite.connect(self.path, isolation_level=None)
        self.conn.row_factory = aiosqlite.Row
        await self.conn.execute("PRAGMA journal_mode=WAL")
        await self.conn.executescript(SCHEMA)
        columns = await self.conn.execute_fetchall("PRAGMA table_info(users)")
        if not any(row["name"] == "text_only" for row in columns):
            await self.conn.execute("ALTER TABLE users ADD COLUMN text_only INTEGER NOT NULL DEFAULT 0")
        await self.conn.execute(
            "INSERT OR IGNORE INTO settings(key, value) VALUES('mega_daily_limit', ?)",
            (str(settings.mega_daily_limit),),
        )
        await self.conn.commit()

    async def start_mega_gifts(self) -> None:
        """Install the first-50 campaign on the bot's registration connection."""
        conn = self._conn()
        # The unique claim and the subscription change are one SQLite statement.
        await conn.executescript("""
            CREATE TEMP TRIGGER IF NOT EXISTS apply_first50 AFTER INSERT ON mega_gifts
            WHEN NEW.lifetime=0 BEGIN
                UPDATE users SET sub_plan='mega',
                  sub_until=strftime('%Y-%m-%dT%H:%M:%S+00:00',
                    CASE WHEN sub_plan='mega' AND julianday(sub_until)>julianday(NEW.granted_at)
                    THEN sub_until ELSE NEW.granted_at END, '+90 days')
                WHERE id=NEW.user_id;
            END;
        """)
        claim = """
            INSERT OR IGNORE INTO mega_gifts(user_id,granted_at,lifetime)
            SELECT id,strftime('%Y-%m-%dT%H:%M:%S+00:00','now'),
                   CASE WHEN sub_plan='mega' AND
                     CAST(substr(sub_until,1,4) AS INTEGER)>=strftime('%Y','now')+50
                   THEN 1 ELSE 0 END
            FROM users WHERE first_name<>'' AND id NOT IN (SELECT user_id FROM mega_gifts)
            ORDER BY created_at,id LIMIT (SELECT max(0,50-count(*)) FROM mega_gifts)
        """
        # Admin-created placeholders qualify only when their owner first visits.
        for event, name in (("INSERT", "register"), ("UPDATE OF first_name", "visit")):
            await conn.execute(f"""
                CREATE TEMP TRIGGER IF NOT EXISTS first50_{name} AFTER {event} ON users
                WHEN NEW.first_name<>'' AND (SELECT count(*) FROM mega_gifts)<50
                  AND NOT EXISTS(SELECT 1 FROM mega_gifts WHERE user_id=NEW.id)
                BEGIN {claim}; END
            """)
        await self._write(claim)

    async def close(self) -> None:
        if self.conn is not None:
            await self.conn.close()
            self.conn = None

    def _conn(self) -> aiosqlite.Connection:
        if self.conn is None:
            raise RuntimeError("Database is not connected")
        return self.conn

    # ---------- helpers ----------

    async def _fetchone(self, sql: str, params: tuple = ()) -> dict | None:
        cur = await self._conn().execute(sql, params)
        row = await cur.fetchone()
        await cur.close()
        return dict(row) if row is not None else None

    async def _fetchall(self, sql: str, params: tuple = ()) -> list[dict]:
        cur = await self._conn().execute(sql, params)
        rows = await cur.fetchall()
        await cur.close()
        return [dict(r) for r in rows]

    async def _scalar(self, sql: str, params: tuple = ()) -> int:
        row = await self._fetchone(sql, params)
        if not row:
            return 0
        return int(next(iter(row.values())) or 0)

    async def _write(self, sql: str, params: tuple = ()) -> None:
        conn = self._conn()
        await conn.execute(sql, params)
        await conn.commit()
        self.revision += 1

    # ---------- settings ----------

    async def get_setting(self, key: str) -> str | None:
        row = await self._fetchone("SELECT value FROM settings WHERE key = ?", (key,))
        return row["value"] if row else None

    async def set_setting(self, key: str, value: str) -> None:
        await self._write(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    async def free_limit(self) -> int:
        return 20

    async def mega_limit(self) -> int:
        raw = await self.get_setting("mega_daily_limit")
        try:
            return int(raw) if raw is not None else settings.mega_daily_limit
        except ValueError:
            return settings.mega_daily_limit

    # ---------- users ----------

    async def set_text_only(self, uid: int, enabled: bool) -> None:
        await self._write("UPDATE users SET text_only=? WHERE id=?", (int(enabled), uid))

    async def get_user(self, user_id: int) -> dict | None:
        return await self._fetchone(
            "SELECT u.*,(SELECT granted_at FROM mega_gifts WHERE user_id=u.id AND lifetime=0) AS gift_date,MAX(0,20-(SELECT COUNT(*) FROM billed_requests "
            "WHERE user_id=u.id AND paid=0 AND created_at>=?)) AS free_left "
            "FROM users u WHERE u.id=?",
            (day_start_iso(), int(user_id)),
        )

    async def debit_request(self, uid: int, chat_id: int, message_id: int) -> bool:
        """Recheck the daily quota atomically, including answers crossing midnight."""
        cur = await self._conn().execute(
            "INSERT INTO billed_requests(user_id,chat_id,message_id,paid,created_at) "
            "SELECT ?,?,?,0,? WHERE (SELECT COUNT(*) FROM billed_requests "
            "WHERE user_id=? AND paid=0 AND created_at>=?) < 20 "
            "ON CONFLICT(user_id,chat_id,message_id) DO NOTHING",
            (uid, chat_id, message_id, iso(utcnow()), uid, day_start_iso()),
        )
        self.revision += cur.rowcount
        return cur.rowcount == 1

    async def upsert_user(
        self,
        user_id: int,
        username: str | None,
        first_name: str | None,
        last_name: str | None,
    ) -> dict:
        now = iso(utcnow())
        await self._write(
            """
            INSERT INTO users(id, username, first_name, last_name, created_at, last_seen_at)
            VALUES(?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                username     = excluded.username,
                first_name   = excluded.first_name,
                last_name    = excluded.last_name,
                last_seen_at = excluded.last_seen_at
            """,
            (int(user_id), username, first_name or "", last_name, now, now),
        )
        user = await self.get_user(user_id)
        if user is None:  # pragma: no cover - defensive
            raise RuntimeError("failed to upsert user")
        return user

    async def ensure_user(self, user_id: int) -> dict:
        """Возвращает пользователя, создавая заглушку для ID, который ещё не писал боту."""
        uid = int(user_id)
        user = await self.get_user(uid)
        if user is not None:
            return user
        now = iso(utcnow())
        await self._write(
            "INSERT OR IGNORE INTO users"
            "(id, username, first_name, last_name, created_at, last_seen_at) "
            "VALUES(?, NULL, '', NULL, ?, ?)",
            (uid, now, now),
        )
        user = await self.get_user(uid)
        if user is None:  # pragma: no cover - defensive
            raise RuntimeError("failed to create user")
        return user

    async def find_users(self, query: str, limit: int = 10) -> list[dict]:
        q = (query or "").strip().lstrip("@")
        if not q:
            return []
        like = f"%{q}%"
        return await self._fetchall(
            """
            SELECT * FROM users
            WHERE CAST(id AS TEXT) = ?1
               OR username LIKE ?2
               OR first_name LIKE ?2
               OR last_name LIKE ?2
            ORDER BY (CAST(id AS TEXT) = ?1) DESC, last_seen_at DESC
            LIMIT ?3
            """,
            (q, like, limit),
        )

    async def set_blocked(
        self, user_id: int, blocked: bool, reason: str | None = "admin"
    ) -> dict | None:
        await self._write(
            "UPDATE users SET is_blocked = ?, block_reason = ? WHERE id = ?",
            (1 if blocked else 0, reason if blocked else None, int(user_id)),
        )
        return await self.get_user(user_id)

    async def delete_user(self, user_id: int) -> bool:
        uid = int(user_id)
        conn = self._conn()
        await conn.execute("DELETE FROM usage_daily WHERE user_id = ?", (uid,))
        await conn.execute("DELETE FROM solves WHERE user_id = ?", (uid,))
        cur = await conn.execute("DELETE FROM users WHERE id = ?", (uid,))
        await conn.commit()
        self.revision += 1
        return (cur.rowcount or 0) > 0

    # ---------- subscriptions ----------

    async def grant_mega(self, user_id: int, days: int | None) -> dict | None:
        user = await self.get_user(user_id)
        if user is None:
            return None
        until = mega_until(user.get("sub_until"), days)
        await self._write(
            "UPDATE users SET sub_plan = 'mega', sub_until = ? WHERE id = ?",
            (iso(until), int(user_id)),
        )
        return await self.get_user(user_id)

    async def apply_payment(
        self,
        charge_id: str,
        user_id: int,
        stars: int,
        plan: str,
        days: int | None,
    ) -> tuple[bool, dict | None]:
        """Начисляет Mega по платежу. Повторный charge_id не продлевает подписку."""
        uid = int(user_id)
        await self.ensure_user(uid)
        async with aiosqlite.connect(self.path, timeout=10) as conn:
            cur = await conn.execute(
                "INSERT INTO payments(charge_id,user_id,stars,plan,days,created_at) VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(charge_id) DO NOTHING",
                (charge_id, uid, int(stars), plan, days, iso(utcnow())),
            )
            if cur.rowcount == 0:
                return False, await self.get_user(uid)
            row = await (await conn.execute("SELECT sub_until FROM users WHERE id=?", (uid,))).fetchone()
            until = mega_until(row[0], days)
            await conn.execute("UPDATE users SET sub_plan='mega', sub_until=? WHERE id=?", (iso(until), uid))
            await conn.commit()
        self.revision += 1
        return True, await self.get_user(uid)

    async def payment_stats(self) -> dict:
        row = await self._fetchone(
            "SELECT COUNT(*) AS count, COALESCE(SUM(stars), 0) AS stars FROM payments"
        )
        return {
            "payments": int(row["count"]) if row else 0,
            "stars": int(row["stars"]) if row else 0,
        }

    async def revoke_mega(self, user_id: int) -> dict | None:
        await self._write(
            "UPDATE users SET sub_plan = NULL, sub_until = NULL WHERE id = ?",
            (int(user_id),),
        )
        return await self.get_user(user_id)

    # ---------- usage ----------

    async def usage_today(self, user_id: int) -> int:
        row = await self._fetchone(
            "SELECT count FROM usage_daily WHERE user_id = ? AND day = ?",
            (int(user_id), today_key()),
        )
        return int(row["count"]) if row else 0

    async def usage_inc(self, user_id: int) -> None:
        await self._write(
            "INSERT INTO usage_daily(user_id, day, count) VALUES(?, ?, 1) "
            "ON CONFLICT(user_id, day) DO UPDATE SET count = count + 1",
            (int(user_id), today_key()),
        )

    async def inc_solves(self, user_id: int) -> None:
        await self._write(
            "UPDATE users SET solves_total = solves_total + 1 WHERE id = ?",
            (int(user_id),),
        )

    async def log_solve(
        self,
        user_id: int,
        kind: str,
        model: str,
        ok: bool,
        error: str | None,
        duration_ms: int,
    ) -> None:
        await self._write(
            "INSERT INTO solves(user_id, kind, model, ok, error, duration_ms, created_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?)",
            (int(user_id), kind, model, 1 if ok else 0, error, int(duration_ms), iso(utcnow())),
        )

    # ---------- admin ----------

    async def list_blocked(self, offset: int = 0, limit: int = 8) -> tuple[list[dict], int]:
        rows = await self._fetchall(
            "SELECT * FROM users WHERE is_blocked = 1 ORDER BY last_seen_at DESC LIMIT ? OFFSET ?",
            (limit, offset),
        )
        total = await self._scalar("SELECT COUNT(*) FROM users WHERE is_blocked = 1")
        return rows, total

    async def list_users(self, offset: int = 0, limit: int = 8) -> tuple[list[dict], int]:
        rows = await self._fetchall(
            "SELECT * FROM users ORDER BY last_seen_at DESC LIMIT ? OFFSET ?",
            (limit, offset),
        )
        total = await self._scalar("SELECT COUNT(*) FROM users")
        return rows, total

    async def all_user_ids(self) -> list[int]:
        rows = await self._fetchall("SELECT id FROM users WHERE is_blocked = 0")
        return [int(r["id"]) for r in rows]

    async def backup_bytes(self) -> bytes:
        """Take a consistent snapshot while polling continues."""
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(":memory:")) as snapshot:
            await self._conn().backup(snapshot)
            return snapshot.serialize()

    async def stats(self) -> dict:
        day = day_start_iso()
        payments = await self.payment_stats()
        return {
            "total": await self._scalar("SELECT COUNT(*) FROM users"),
            "new_today": await self._scalar(
                "SELECT COUNT(*) FROM users WHERE created_at >= ?", (day,)
            ),
            "active_today": await self._scalar(
                "SELECT COUNT(*) FROM users WHERE last_seen_at >= ?", (day,)
            ),
            "mega": await self._scalar(
                "SELECT COUNT(*) FROM users WHERE sub_plan = 'mega' AND sub_until > ?",
                (iso(utcnow()),),
            ),
            "blocked": await self._scalar("SELECT COUNT(*) FROM users WHERE is_blocked = 1"),
            "solves_today": await self._scalar(
                "SELECT COUNT(*) FROM solves WHERE ok = 1 AND created_at >= ?", (day,)
            ),
            "solves_total": await self._scalar("SELECT COUNT(*) FROM solves WHERE ok = 1"),
            "payments": payments["payments"],
            "stars": payments["stars"],
        }
