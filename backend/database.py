import hashlib
import json
import os
import secrets
import sqlite3
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional, Sequence

DB_LOCK = threading.RLock()
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PG_URL = (
    os.environ.get("AUT_DATABASE_URL_UNPOOLED")
    or os.environ.get("AUT_POSTGRES_URL_NON_POOLING")
    or os.environ.get("DATABASE_URL_UNPOOLED")
    or os.environ.get("POSTGRES_URL_NON_POOLING")
    or os.environ.get("AUT_POSTGRES_URL")
    or os.environ.get("AUT_DATABASE_URL")
    or os.environ.get("POSTGRES_URL")
    or os.environ.get("DATABASE_URL")
    or ""
)

IS_EPHEMERAL_TMP = False
_cand_data_dir = os.path.join(BASE_DIR, "data")
try:
    if os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        raise OSError("Serverless read-only task root")
    os.makedirs(_cand_data_dir, exist_ok=True)
    _probe = os.path.join(_cand_data_dir, ".wtest")
    with open(_probe, "w", encoding="utf-8") as _pf:
        _pf.write("1")
    os.remove(_probe)
    DATA_DIR = _cand_data_dir
except OSError:
    IS_EPHEMERAL_TMP = True
    DATA_DIR = os.path.join(tempfile.gettempdir(), "antiunitest_data")
    os.makedirs(DATA_DIR, exist_ok=True)

SQLITE_PATH = os.environ.get("BAZA_DB_PATH", os.path.join(DATA_DIR, "antiunitest.db"))

_DB_INITIALIZED = False

DEFAULT_SETTINGS = {
    "platform_name": "AntiUniTest",
    "platform_subtitle": "Har qanday OTM test bazasini mavzulashtirib, Anki va Reyting bilan yodlash platformasi",
    "price_uzs": "24990",
    "free_demo_limit": "15",
    "card_number": "9860 1201 1250 9787",
    "card_holder": "Zohidjon Tursunov",
    "support_telegram": "https://t.me/testappzohidbot",
    "payment_test_mode": "false",
    "click_service_id": "",
    "click_merchant_id": "",
    "click_secret_key": "",
    "payme_merchant_id": "",
    "payme_secret_key": "",
}


class DBAdapter:
    """
    Unified database wrapper supporting BOTH:
    - PostgreSQL (Neon Serverless Postgres isolated in schema `antiunitest`)
    - SQLite (local development & fallback)
    """

    def __init__(self) -> None:
        self.is_pg = bool(PG_URL)
        if self.is_pg:
            import psycopg2
            import psycopg2.extras

            dsn = PG_URL
            if dsn.startswith("postgres://"):
                dsn = "postgresql://" + dsn[len("postgres://") :]

            is_pooler = "-pooler." in dsn
            if is_pooler:
                self._conn = psycopg2.connect(dsn, connect_timeout=10)
                with self._conn.cursor() as cur:
                    # Keep inside current transaction (do NOT commit here so PgBouncer preserves search_path!)
                    cur.execute("SET LOCAL search_path TO antiunitest, public;")
            else:
                self._conn = psycopg2.connect(
                    dsn,
                    connect_timeout=10,
                    options="-c search_path=antiunitest,public",
                )
            self._cur_factory = psycopg2.extras.RealDictCursor
        else:
            self._conn = sqlite3.connect(SQLITE_PATH, check_same_thread=False, timeout=30.0)
            self._conn.row_factory = sqlite3.Row
            if not IS_EPHEMERAL_TMP:
                try:
                    self._conn.execute("PRAGMA journal_mode=WAL;")
                except Exception:
                    pass
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._cur_factory = None

    def _adapt_sql(self, sql: str, has_params: bool = True) -> str:
        if self.is_pg and has_params:
            return sql.replace("%", "%%").replace("?", "%s")
        return sql

    def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
        if self.is_pg:
            cur = self._conn.cursor(cursor_factory=self._cur_factory)
            if params:
                cur.execute(self._adapt_sql(sql, True), tuple(params))
            else:
                cur.execute(sql)
            return cur
        return self._conn.execute(sql, tuple(params))

    def fetchone(self, sql: str, params: Sequence[Any] = ()) -> Optional[Dict[str, Any]]:
        cur = self.execute(sql, params)
        row = cur.fetchone()
        return dict(row) if row else None

    def fetchall(self, sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
        cur = self.execute(sql, params)
        return [dict(r) for r in cur.fetchall()]

    def insert_id(self, sql: str, params: Sequence[Any] = ()) -> int:
        if self.is_pg:
            q = self._adapt_sql(sql.rstrip().rstrip(";"), bool(params)) + " RETURNING id"
            cur = self._conn.cursor(cursor_factory=self._cur_factory)
            if params:
                cur.execute(q, tuple(params))
            else:
                cur.execute(q)
            row = cur.fetchone()
            return int(row["id"])
        cur = self._conn.execute(sql, tuple(params))
        return int(cur.lastrowid)

    def executemany(self, sql: str, seq_of_params: Sequence[Sequence[Any]]) -> None:
        if not seq_of_params:
            return
        if self.is_pg:
            import psycopg2.extras

            q = self._adapt_sql(sql, True)
            cur = self._conn.cursor()
            psycopg2.extras.execute_batch(cur, q, seq_of_params, page_size=200)
        else:
            self._conn.executemany(sql, seq_of_params)

    def commit(self) -> None:
        self._conn.commit()

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass


def get_db() -> DBAdapter:
    return DBAdapter()


def hash_password(password: str, salt: Optional[str] = None) -> str:
    if not salt:
        salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"{salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, hex_hash = stored.split("$", 1)
        return secrets.compare_digest(hash_password(password, salt), f"{salt}${hex_hash}")
    except ValueError:
        return False


SCHEMA_TABLES_COMMON = [
    """
    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS users (
        id {PK},
        phone TEXT NOT NULL UNIQUE,
        full_name TEXT NOT NULL,
        password_hash TEXT NOT NULL,
        is_paid INTEGER NOT NULL DEFAULT 0,
        paid_at BIGINT,
        is_admin INTEGER NOT NULL DEFAULT 0,
        created_at BIGINT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS sessions (
        token TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        expires_at BIGINT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS decks (
        id {PK},
        owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        subject TEXT NOT NULL DEFAULT 'Umumiy',
        description TEXT NOT NULL DEFAULT '',
        is_public INTEGER NOT NULL DEFAULT 0,
        share_code TEXT NOT NULL UNIQUE,
        source_format TEXT NOT NULL DEFAULT 'auto',
        total_cards INTEGER NOT NULL DEFAULT 0,
        total_topics INTEGER NOT NULL DEFAULT 0,
        created_at BIGINT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS topics (
        id {PK},
        deck_id INTEGER NOT NULL REFERENCES decks(id) ON DELETE CASCADE,
        position INTEGER NOT NULL,
        title TEXT NOT NULL,
        card_count INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS cards (
        id {PK},
        deck_id INTEGER NOT NULL REFERENCES decks(id) ON DELETE CASCADE,
        topic_id INTEGER NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
        position INTEGER NOT NULL,
        question TEXT NOT NULL,
        correct_json TEXT NOT NULL,
        wrong_json TEXT NOT NULL,
        note TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS srs_progress (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        card_id INTEGER NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
        deck_id INTEGER NOT NULL REFERENCES decks(id) ON DELETE CASCADE,
        box INTEGER NOT NULL DEFAULT -1,
        starred INTEGER NOT NULL DEFAULT 0,
        errors INTEGER NOT NULL DEFAULT 0,
        due_step INTEGER NOT NULL DEFAULT 0,
        updated_at BIGINT NOT NULL,
        PRIMARY KEY (user_id, card_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS promo_codes (
        id {PK},
        code TEXT NOT NULL UNIQUE,
        max_uses INTEGER NOT NULL DEFAULT 1,
        used_count INTEGER NOT NULL DEFAULT 0,
        is_active INTEGER NOT NULL DEFAULT 1,
        created_at BIGINT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS transactions (
        id {PK},
        provider TEXT NOT NULL,
        external_id TEXT NOT NULL,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        amount_tiyin BIGINT NOT NULL,
        state INTEGER NOT NULL DEFAULT 1,
        create_time BIGINT NOT NULL,
        perform_time BIGINT NOT NULL DEFAULT 0,
        cancel_time BIGINT NOT NULL DEFAULT 0,
        reason INTEGER,
        raw_json TEXT NOT NULL DEFAULT '{}'
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS payment_requests (
        id {PK},
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        amount_uzs INTEGER NOT NULL,
        sender_note TEXT NOT NULL DEFAULT '',
        receipt_data_url TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        admin_note TEXT NOT NULL DEFAULT '',
        created_at BIGINT NOT NULL,
        reviewed_at BIGINT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_cards_deck ON cards(deck_id, position)",
    "CREATE INDEX IF NOT EXISTS idx_topics_deck ON topics(deck_id, position)",
    "CREATE INDEX IF NOT EXISTS idx_srs_user_deck ON srs_progress(user_id, deck_id)",
    "CREATE INDEX IF NOT EXISTS idx_srs_box ON srs_progress(box, user_id)",
    "CREATE INDEX IF NOT EXISTS idx_tx_ext ON transactions(provider, external_id)",
    "CREATE INDEX IF NOT EXISTS idx_payreq_status ON payment_requests(status, created_at)",
]


def ensure_db_ready() -> None:
    global _DB_INITIALIZED
    if _DB_INITIALIZED:
        return
    with DB_LOCK:
        if _DB_INITIALIZED:
            return
        db = get_db()
        try:
            if db.is_pg:
                db.execute("CREATE SCHEMA IF NOT EXISTS antiunitest;")
                db.execute("SET search_path TO antiunitest, public;")
            pk_type = "SERIAL PRIMARY KEY" if db.is_pg else "INTEGER PRIMARY KEY AUTOINCREMENT"
            for stmt in SCHEMA_TABLES_COMMON:
                db.execute(stmt.replace("{PK}", pk_type))

            # Migrations: AI explanation cache + Discount Promo Codes
            if db.is_pg:
                db.execute("ALTER TABLE cards ADD COLUMN IF NOT EXISTS explain_json TEXT NOT NULL DEFAULT ''")
                db.execute("ALTER TABLE promo_codes ADD COLUMN IF NOT EXISTS discount_percent INTEGER NOT NULL DEFAULT 100")
                db.execute("ALTER TABLE promo_codes ADD COLUMN IF NOT EXISTS is_featured INTEGER NOT NULL DEFAULT 0")
                db.execute("ALTER TABLE payment_requests ADD COLUMN IF NOT EXISTS promo_code TEXT NOT NULL DEFAULT ''")
            else:
                cols_c = [r["name"] for r in db.fetchall("PRAGMA table_info(cards)")]
                if "explain_json" not in cols_c:
                    db.execute("ALTER TABLE cards ADD COLUMN explain_json TEXT NOT NULL DEFAULT ''")
                cols_p = [r["name"] for r in db.fetchall("PRAGMA table_info(promo_codes)")]
                if "discount_percent" not in cols_p:
                    db.execute("ALTER TABLE promo_codes ADD COLUMN discount_percent INTEGER NOT NULL DEFAULT 100")
                if "is_featured" not in cols_p:
                    db.execute("ALTER TABLE promo_codes ADD COLUMN is_featured INTEGER NOT NULL DEFAULT 0")
                cols_pr = [r["name"] for r in db.fetchall("PRAGMA table_info(payment_requests)")]
                if "promo_code" not in cols_pr:
                    db.execute("ALTER TABLE payment_requests ADD COLUMN promo_code TEXT NOT NULL DEFAULT ''")

            for k, v in DEFAULT_SETTINGS.items():
                db.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO NOTHING",
                    (k, v),
                )

            # Seed initial 'First 15 students 50% discount' promo (START50) if promo_codes table is empty
            p_cnt = db.fetchone("SELECT COUNT(*) AS c FROM promo_codes")
            if p_cnt and int(p_cnt["c"]) == 0:
                db.execute(
                    """
                    INSERT INTO promo_codes (code, max_uses, used_count, discount_percent, is_featured, is_active, created_at)
                    VALUES ('START50', 15, 0, 50, 1, 1, ?)
                    ON CONFLICT(code) DO NOTHING
                    """,
                    (int(time.time()),),
                )

            admin = db.fetchone("SELECT id FROM users WHERE is_admin = 1 LIMIT 1")
            if not admin:
                now = int(time.time())
                admin_phone = os.environ.get("ADMIN_PHONE", "admin")
                admin_pass = os.environ.get("ADMIN_PASSWORD", "admin123")
                db.execute(
                    """
                    INSERT INTO users (phone, full_name, password_hash, is_paid, paid_at, is_admin, created_at)
                    VALUES (?, ?, ?, 1, ?, 1, ?)
                    ON CONFLICT(phone) DO NOTHING
                    """,
                    (admin_phone, "Zohidjon Tursunov (Admin)", hash_password(admin_pass), now, now),
                )
            db.commit()
            _DB_INITIALIZED = True
        finally:
            db.close()


def get_featured_promo(base_price_uzs: int) -> Optional[Dict[str, Any]]:
    db = get_db()
    try:
        row = db.fetchone(
            """
            SELECT code, max_uses, used_count, discount_percent
            FROM promo_codes
            WHERE is_active = 1 AND is_featured = 1 AND used_count < max_uses
            ORDER BY id DESC LIMIT 1
            """
        )
        if not row:
            return None
        pct = max(1, min(100, int(row["discount_percent"] or 50)))
        final_p = round(base_price_uzs * (100 - pct) / 100)
        rem = max(0, int(row["max_uses"]) - int(row["used_count"]))
        return {
            "code": row["code"],
            "discount_percent": pct,
            "max_uses": int(row["max_uses"]),
            "used_count": int(row["used_count"]),
            "remaining": rem,
            "original_price_uzs": base_price_uzs,
            "final_price_uzs": final_p,
        }
    finally:
        db.close()


def get_settings(include_secrets: bool = False) -> Dict[str, str]:
    db = get_db()
    try:
        rows = db.fetchall("SELECT key, value FROM settings")
        data = {r["key"]: r["value"] for r in rows}
        for k, v in DEFAULT_SETTINGS.items():
            data.setdefault(k, v)
        for env_map_key, setting_key in [
            ("CLICK_SERVICE_ID", "click_service_id"),
            ("CLICK_MERCHANT_ID", "click_merchant_id"),
            ("CLICK_SECRET_KEY", "click_secret_key"),
            ("PAYME_MERCHANT_ID", "payme_merchant_id"),
            ("PAYME_SECRET_KEY", "payme_secret_key"),
            ("PRICE_UZS", "price_uzs"),
            ("PAYMENT_TEST_MODE", "payment_test_mode"),
        ]:
            if os.environ.get(env_map_key):
                data[setting_key] = os.environ[env_map_key]

        if not include_secrets:
            data.pop("click_secret_key", None)
            data.pop("payme_secret_key", None)
        return data
    finally:
        db.close()


def update_settings(updates: Dict[str, Any]) -> None:
    with DB_LOCK:
        db = get_db()
        try:
            for k, v in updates.items():
                if k in DEFAULT_SETTINGS and v is not None:
                    db.execute(
                        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (k, str(v).strip()),
                    )
            db.commit()
        finally:
            db.close()


def create_session(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    expires = int(time.time()) + 30 * 86400
    with DB_LOCK:
        db = get_db()
        try:
            db.execute(
                "INSERT INTO sessions (token, user_id, expires_at) VALUES (?, ?, ?)",
                (token, user_id, expires),
            )
            db.commit()
        finally:
            db.close()
    return token


def get_user_by_token(token: Optional[str]) -> Optional[Dict[str, Any]]:
    if not token:
        return None
    db = get_db()
    try:
        now = int(time.time())
        return db.fetchone(
            """
            SELECT u.id, u.phone, u.full_name, u.is_paid, u.paid_at, u.is_admin, u.created_at
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token = ? AND s.expires_at > ?
            """,
            (token, now),
        )
    finally:
        db.close()


def save_deck_with_topics(
    owner_id: int,
    title: str,
    subject: str,
    description: str,
    is_public: bool,
    source_format: str,
    topics_payload: List[Dict[str, Any]],
) -> Dict[str, Any]:
    now = int(time.time())
    share_code = secrets.token_urlsafe(7)
    total_cards = sum(len(t.get("cards", [])) for t in topics_payload)
    total_topics = len(topics_payload)

    with DB_LOCK:
        db = get_db()
        try:
            deck_id = db.insert_id(
                """
                INSERT INTO decks (owner_id, title, subject, description, is_public, share_code, source_format, total_cards, total_topics, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    owner_id,
                    title.strip() or "Yangi baza",
                    subject.strip() or "Umumiy",
                    description.strip(),
                    1 if is_public else 0,
                    share_code,
                    source_format,
                    total_cards,
                    total_topics,
                    now,
                ),
            )
            global_pos = 1

            for t_idx, topic in enumerate(topics_payload, start=1):
                t_cards = topic.get("cards", [])
                topic_id = db.insert_id(
                    "INSERT INTO topics (deck_id, position, title, card_count) VALUES (?, ?, ?, ?)",
                    (deck_id, t_idx, topic.get("title", f"{t_idx}-mavzu"), len(t_cards)),
                )
                card_rows = []
                for card in t_cards:
                    card_rows.append(
                        (
                            deck_id,
                            topic_id,
                            global_pos,
                            card["q"],
                            json.dumps(card["c"], ensure_ascii=False),
                            json.dumps(card["w"], ensure_ascii=False),
                            card.get("n", ""),
                        )
                    )
                    global_pos += 1
                db.executemany(
                    """
                    INSERT INTO cards (deck_id, topic_id, position, question, correct_json, wrong_json, note)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    card_rows,
                )

            db.commit()
            return {
                "id": deck_id,
                "title": title,
                "subject": subject,
                "share_code": share_code,
                "total_cards": total_cards,
                "total_topics": total_topics,
            }
        finally:
            db.close()


def get_leaderboard(deck_id: Optional[int] = None, current_user_id: Optional[int] = None) -> Dict[str, Any]:
    db = get_db()
    try:
        if deck_id:
            rows = db.fetchall(
                """
                SELECT u.id, u.full_name, u.is_paid, u.is_admin,
                       SUM(CASE WHEN sp.box >= 3 THEN 1 ELSE 0 END) AS mastered,
                       SUM(CASE WHEN sp.box >= 0 AND sp.box < 3 THEN 1 ELSE 0 END) AS learning,
                       COUNT(DISTINCT sp.deck_id) AS decks_studied
                FROM users u
                JOIN srs_progress sp ON sp.user_id = u.id
                WHERE sp.deck_id = ? AND sp.box >= 0
                GROUP BY u.id, u.full_name, u.is_paid, u.is_admin
                ORDER BY mastered DESC, learning DESC, u.id ASC
                LIMIT 50
                """,
                (deck_id,),
            )
        else:
            rows = db.fetchall(
                """
                SELECT u.id, u.full_name, u.is_paid, u.is_admin,
                       COALESCE(SUM(CASE WHEN sp.box >= 3 THEN 1 ELSE 0 END), 0) AS mastered,
                       COALESCE(SUM(CASE WHEN sp.box >= 0 AND sp.box < 3 THEN 1 ELSE 0 END), 0) AS learning,
                       COUNT(DISTINCT CASE WHEN sp.box >= 0 THEN sp.deck_id END) AS decks_studied
                FROM users u
                LEFT JOIN srs_progress sp ON sp.user_id = u.id
                WHERE u.is_admin = 0 OR EXISTS (SELECT 1 FROM srs_progress s2 WHERE s2.user_id = u.id AND s2.box >= 0)
                GROUP BY u.id, u.full_name, u.is_paid, u.is_admin
                HAVING COALESCE(SUM(CASE WHEN sp.box >= 0 THEN 1 ELSE 0 END), 0) > 0
                ORDER BY mastered DESC, learning DESC, u.id ASC
                LIMIT 100
                """
            )

        leaders = []
        my_rank_entry = None
        for idx, r in enumerate(rows, start=1):
            mast = int(r["mastered"] or 0)
            lrn = int(r["learning"] or 0)
            xp = mast * 10 + lrn * 3
            item = {
                "rank": idx,
                "user_id": r["id"],
                "full_name": r["full_name"],
                "is_paid": bool(r["is_paid"]),
                "mastered": mast,
                "learning": lrn,
                "decks_studied": int(r["decks_studied"] or 0),
                "xp": xp,
                "is_me": bool(current_user_id and r["id"] == current_user_id),
            }
            if item["is_me"]:
                my_rank_entry = item
            leaders.append(item)

        return {"leaders": leaders, "my_rank": my_rank_entry}
    finally:
        db.close()
