import base64
import hashlib
import io
import json
import os
import re
import secrets
import sqlite3
import struct
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

DB_LOCK = threading.RLock()
_PG_LOCAL = threading.local()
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

MEDIA_URL_RE = re.compile(r"/api/media/(\d+)")


def _open_new_pg_conn() -> Tuple[Any, bool]:
    import psycopg2

    dsn = PG_URL
    if dsn.startswith("postgres://"):
        dsn = "postgresql://" + dsn[len("postgres://") :]

    is_pooler = "-pooler." in dsn
    if is_pooler:
        conn = psycopg2.connect(dsn, connect_timeout=10)
        with conn.cursor() as cur:
            cur.execute("SET LOCAL search_path TO antiunitest, public;")
    else:
        conn = psycopg2.connect(
            dsn,
            connect_timeout=10,
            options="-c search_path=antiunitest,public",
        )
    return conn, is_pooler


class DBAdapter:
    """
    Unified database wrapper supporting BOTH:
    - PostgreSQL (Neon Serverless Postgres isolated in schema `antiunitest`, cached per worker thread)
    - SQLite (local development & fallback)
    """

    def __init__(self) -> None:
        self.is_pg = bool(PG_URL)
        self._is_pooler = False
        if self.is_pg:
            import psycopg2
            import psycopg2.extras

            self._cur_factory = psycopg2.extras.RealDictCursor
            conn = getattr(_PG_LOCAL, "conn", None)
            is_pooler = getattr(_PG_LOCAL, "is_pooler", False)
            last_used = getattr(_PG_LOCAL, "last_used", 0.0)
            now = time.time()

            need_fresh = conn is None or getattr(conn, "closed", 1) != 0
            if not need_fresh and (now - last_used > 15.0):
                try:
                    with conn.cursor() as cur:
                        cur.execute("SELECT 1;")
                    conn.rollback()
                except Exception:
                    try:
                        conn.close()
                    except Exception:
                        pass
                    need_fresh = True

            if need_fresh:
                conn, is_pooler = _open_new_pg_conn()
                _PG_LOCAL.conn = conn
                _PG_LOCAL.is_pooler = is_pooler
            elif is_pooler:
                try:
                    with conn.cursor() as cur:
                        cur.execute("SET LOCAL search_path TO antiunitest, public;")
                except Exception:
                    try:
                        conn.close()
                    except Exception:
                        pass
                    conn, is_pooler = _open_new_pg_conn()
                    _PG_LOCAL.conn = conn
                    _PG_LOCAL.is_pooler = is_pooler

            _PG_LOCAL.last_used = now
            self._conn = conn
            self._is_pooler = is_pooler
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

    def _reconnect_pg(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass
        conn, is_pooler = _open_new_pg_conn()
        _PG_LOCAL.conn = conn
        _PG_LOCAL.is_pooler = is_pooler
        _PG_LOCAL.last_used = time.time()
        self._conn = conn
        self._is_pooler = is_pooler

    def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
        if self.is_pg:
            import psycopg2

            try:
                cur = self._conn.cursor(cursor_factory=self._cur_factory)
                if params:
                    cur.execute(self._adapt_sql(sql, True), tuple(params))
                else:
                    cur.execute(sql)
                _PG_LOCAL.last_used = time.time()
                return cur
            except (psycopg2.OperationalError, psycopg2.InterfaceError):
                self._reconnect_pg()
                cur = self._conn.cursor(cursor_factory=self._cur_factory)
                if params:
                    cur.execute(self._adapt_sql(sql, True), tuple(params))
                else:
                    cur.execute(sql)
                _PG_LOCAL.last_used = time.time()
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
            _PG_LOCAL.last_used = time.time()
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
            _PG_LOCAL.last_used = time.time()
        else:
            self._conn.executemany(sql, seq_of_params)

    def commit(self) -> None:
        self._conn.commit()
        if self.is_pg:
            _PG_LOCAL.last_used = time.time()

    def close(self) -> None:
        if self.is_pg:
            try:
                if getattr(self._conn, "closed", 1) == 0:
                    # Rollback any open/aborted read or failed transaction so pooled socket stays clean
                    self._conn.rollback()
                    _PG_LOCAL.last_used = time.time()
            except Exception:
                try:
                    self._conn.close()
                except Exception:
                    pass
                _PG_LOCAL.conn = None
            return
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
        tg_id TEXT NOT NULL DEFAULT '',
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
        group_name TEXT NOT NULL DEFAULT '',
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
        note TEXT NOT NULL DEFAULT '',
        explain_json TEXT NOT NULL DEFAULT '',
        image_url TEXT NOT NULL DEFAULT '',
        occlusion_json TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS media_files (
        id {PK},
        owner_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        deck_id INTEGER REFERENCES decks(id) ON DELETE CASCADE,
        mime_type TEXT NOT NULL DEFAULT 'image/jpeg',
        content_hash TEXT NOT NULL DEFAULT '',
        data_b64 TEXT NOT NULL,
        width INTEGER NOT NULL DEFAULT 0,
        height INTEGER NOT NULL DEFAULT 0,
        byte_size INTEGER NOT NULL DEFAULT 0,
        created_at BIGINT NOT NULL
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
        due_step BIGINT NOT NULL DEFAULT 0,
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
        discount_percent INTEGER NOT NULL DEFAULT 100,
        is_featured INTEGER NOT NULL DEFAULT 0,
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
        promo_code TEXT NOT NULL DEFAULT '',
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
    "CREATE INDEX IF NOT EXISTS idx_media_deck ON media_files(deck_id)",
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

            # Migrations: AI cache, Image tests, Occlusion, Telegram auth, Discount Promos, BIGINT due_step
            if db.is_pg:
                db.execute("ALTER TABLE decks ADD COLUMN IF NOT EXISTS group_name TEXT NOT NULL DEFAULT ''")
                db.execute("CREATE INDEX IF NOT EXISTS idx_decks_group ON decks(group_name)")
                db.execute("ALTER TABLE cards ADD COLUMN IF NOT EXISTS explain_json TEXT NOT NULL DEFAULT ''")
                db.execute("ALTER TABLE cards ADD COLUMN IF NOT EXISTS image_url TEXT NOT NULL DEFAULT ''")
                db.execute("ALTER TABLE cards ADD COLUMN IF NOT EXISTS occlusion_json TEXT NOT NULL DEFAULT ''")
                db.execute("ALTER TABLE media_files ADD COLUMN IF NOT EXISTS content_hash TEXT NOT NULL DEFAULT ''")
                db.execute("CREATE INDEX IF NOT EXISTS idx_media_hash ON media_files(content_hash)")
                db.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS tg_id TEXT NOT NULL DEFAULT ''")
                db.execute("ALTER TABLE promo_codes ADD COLUMN IF NOT EXISTS discount_percent INTEGER NOT NULL DEFAULT 100")
                db.execute("ALTER TABLE promo_codes ADD COLUMN IF NOT EXISTS is_featured INTEGER NOT NULL DEFAULT 0")
                db.execute("ALTER TABLE payment_requests ADD COLUMN IF NOT EXISTS promo_code TEXT NOT NULL DEFAULT ''")
                db.execute("ALTER TABLE srs_progress ALTER COLUMN due_step TYPE BIGINT")
            else:
                cols_d = [r["name"] for r in db.fetchall("PRAGMA table_info(decks)")]
                if "group_name" not in cols_d:
                    db.execute("ALTER TABLE decks ADD COLUMN group_name TEXT NOT NULL DEFAULT ''")
                db.execute("CREATE INDEX IF NOT EXISTS idx_decks_group ON decks(group_name)")

                cols_c = [r["name"] for r in db.fetchall("PRAGMA table_info(cards)")]
                if "explain_json" not in cols_c:
                    db.execute("ALTER TABLE cards ADD COLUMN explain_json TEXT NOT NULL DEFAULT ''")
                if "image_url" not in cols_c:
                    db.execute("ALTER TABLE cards ADD COLUMN image_url TEXT NOT NULL DEFAULT ''")
                if "occlusion_json" not in cols_c:
                    db.execute("ALTER TABLE cards ADD COLUMN occlusion_json TEXT NOT NULL DEFAULT ''")

                cols_u = [r["name"] for r in db.fetchall("PRAGMA table_info(users)")]
                if "tg_id" not in cols_u:
                    db.execute("ALTER TABLE users ADD COLUMN tg_id TEXT NOT NULL DEFAULT ''")

                cols_m = [r["name"] for r in db.fetchall("PRAGMA table_info(media_files)")]
                if "content_hash" not in cols_m:
                    db.execute("ALTER TABLE media_files ADD COLUMN content_hash TEXT NOT NULL DEFAULT ''")
                db.execute("CREATE INDEX IF NOT EXISTS idx_media_hash ON media_files(content_hash)")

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


# ------------------------------------------------------------------
# Image Optimization, Cross-Platform EMF Raster Extraction & Deduplication
# ------------------------------------------------------------------
def extract_raster_from_emf(raw: bytes) -> Optional[bytes]:
    """
    Extracts embedded DIB/BMP (`EMR_STRETCHDIBITS` / `EMR_BITBLT` / `EMR_STRETCHBLT`)
    or PNG/JPEG stream from Windows Enhanced Metafile (.emf) diagrams in Word .docx files.
    Works 100% cross-platform on Linux (Vercel Serverless) and Windows!
    """
    if not raw or len(raw) < 88:
        return None

    best_bmp: Optional[bytes] = None
    pos = 0
    limit = len(raw)
    try:
        while pos + 8 <= limit:
            rtype, rsize = struct.unpack_from("<II", raw, pos)
            if rsize < 8 or pos + rsize > limit:
                break
            off_bmi = cb_bmi = off_bits = cb_bits = 0
            if rtype == 81 and rsize >= 80:  # EMR_STRETCHDIBITS
                off_bmi, cb_bmi, off_bits, cb_bits = struct.unpack_from("<IIII", raw, pos + 48)
            elif rtype in (76, 77) and rsize >= 100:  # EMR_BITBLT / EMR_STRETCHBLT
                off_bmi, cb_bmi, off_bits, cb_bits = struct.unpack_from("<IIII", raw, pos + 84)

            if cb_bmi > 0 and cb_bits > 0 and off_bmi + cb_bmi <= rsize and off_bits + cb_bits <= rsize:
                bmi = raw[pos + off_bmi : pos + off_bmi + cb_bmi]
                bits = raw[pos + off_bits : pos + off_bits + cb_bits]
                bf_size = 14 + len(bmi) + len(bits)
                bf_off_bits = 14 + len(bmi)
                bmp = struct.pack("<2sIHHI", b"BM", bf_size, 0, 0, bf_off_bits) + bmi + bits
                if best_bmp is None or len(bmp) > len(best_bmp):
                    best_bmp = bmp

            if rtype == 14:  # EMR_EOF
                break
            pos += rsize
    except Exception:
        pass

    if best_bmp:
        return best_bmp

    # Fallback: check for embedded PNG inside GDI+ comment records
    png_idx = raw.find(b"\x89PNG\r\n\x1a\n")
    if png_idx != -1:
        iend = raw.find(b"IEND", png_idx)
        if iend != -1 and iend + 8 <= limit:
            return raw[png_idx : iend + 8]
    return None


def _is_emf_bytes(raw: bytes, mime_hint: str = "") -> bool:
    if "emf" in (mime_hint or "").lower():
        return True
    return len(raw) > 44 and raw[:4] == b"\x01\x00\x00\x00" and raw[40:44] == b" EMF"


def optimize_image_bytes(
    raw_bytes: bytes,
    mime_hint: str = "image/jpeg",
    max_dim: int = 1280,
    quality: int = 82,
) -> Tuple[bytes, str, int, int]:
    """
    Normalizes EXIF orientation (important for iPhone camera photos!), decodes Word .emf diagrams,
    resizes down to max_dim, and compresses into JPEG. Falls back gracefully without PIL.
    """
    if not raw_bytes:
        raise ValueError("Bo'sh rasm fayli.")
    mime_clean = (mime_hint or "image/jpeg").lower().split(";")[0].strip()
    if mime_clean == "image/svg+xml":
        return raw_bytes, "image/svg+xml", 0, 0

    working_bytes = raw_bytes
    if _is_emf_bytes(raw_bytes, mime_clean):
        extracted = extract_raster_from_emf(raw_bytes)
        if extracted:
            working_bytes = extracted
            mime_clean = "image/bmp"

    try:
        from PIL import Image, ImageOps

        with Image.open(io.BytesIO(working_bytes)) as im:
            im = ImageOps.exif_transpose(im)
            w, h = im.size
            if w > max_dim or h > max_dim:
                if w >= h:
                    new_w = max_dim
                    new_h = max(1, round(h * max_dim / w))
                else:
                    new_h = max_dim
                    new_w = max(1, round(w * max_dim / h))
                resample = getattr(Image, "Resampling", Image).LANCZOS
                im = im.resize((new_w, new_h), resample)
                w, h = im.size

            has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
            out = io.BytesIO()
            if has_alpha:
                rgba = im.convert("RGBA")
                white_bg = Image.new("RGB", rgba.size, (255, 255, 255))
                white_bg.paste(rgba, mask=rgba.split()[3])
                white_bg.save(out, format="JPEG", quality=quality, optimize=True)
            else:
                rgb = im.convert("RGB")
                rgb.save(out, format="JPEG", quality=quality, optimize=True)
            return out.getvalue(), "image/jpeg", w, h
    except Exception:
        if mime_clean not in ("image/jpeg", "image/png", "image/webp", "image/gif"):
            mime_clean = "image/jpeg"
        return working_bytes, mime_clean, 0, 0


def save_media_bytes(
    raw_bytes: bytes,
    mime_type: str = "image/jpeg",
    owner_id: Optional[int] = None,
    deck_id: Optional[int] = None,
    optimize: bool = True,
    max_dim: int = 1280,
) -> Dict[str, Any]:
    if not raw_bytes:
        raise ValueError("Rasm ma'lumoti bo'sh.")
    if len(raw_bytes) > 10 * 1024 * 1024:
        raise ValueError("Rasm hajmi juda katta (maksimum 10 MB).")

    raw_hash = hashlib.sha256(raw_bytes).hexdigest()

    # Fast SHA-256 deduplication BEFORE re-encoding: if this exact image already exists, reuse it!
    with DB_LOCK:
        db = get_db()
        try:
            existing = db.fetchone(
                "SELECT id, mime_type, width, height, byte_size FROM media_files WHERE content_hash = ? LIMIT 1",
                (raw_hash,),
            )
            if existing:
                if deck_id:
                    db.execute(
                        "UPDATE media_files SET deck_id = ? WHERE id = ? AND deck_id IS NULL",
                        (deck_id, existing["id"]),
                    )
                    db.commit()
                return {
                    "id": int(existing["id"]),
                    "url": f"/api/media/{existing['id']}",
                    "mime_type": existing["mime_type"],
                    "width": int(existing["width"] or 0),
                    "height": int(existing["height"] or 0),
                    "byte_size": int(existing["byte_size"] or 0),
                    "deduped": True,
                }
        finally:
            db.close()

    if optimize:
        final_bytes, final_mime, w, h = optimize_image_bytes(raw_bytes, mime_hint=mime_type, max_dim=max_dim)
    else:
        final_bytes, final_mime, w, h = raw_bytes, mime_type or "image/jpeg", 0, 0

    opt_hash = hashlib.sha256(final_bytes).hexdigest()
    b64 = base64.b64encode(final_bytes).decode("ascii")
    now = int(time.time())
    with DB_LOCK:
        db = get_db()
        try:
            existing_opt = db.fetchone(
                "SELECT id, mime_type, width, height, byte_size FROM media_files WHERE content_hash = ? LIMIT 1",
                (opt_hash,),
            )
            if existing_opt:
                if deck_id:
                    db.execute(
                        "UPDATE media_files SET deck_id = ? WHERE id = ? AND deck_id IS NULL",
                        (deck_id, existing_opt["id"]),
                    )
                    db.commit()
                return {
                    "id": int(existing_opt["id"]),
                    "url": f"/api/media/{existing_opt['id']}",
                    "mime_type": existing_opt["mime_type"],
                    "width": int(existing_opt["width"] or 0),
                    "height": int(existing_opt["height"] or 0),
                    "byte_size": int(existing_opt["byte_size"] or 0),
                    "deduped": True,
                }

            # Opportunistically clean up unattached orphan media older than 24 hours
            db.execute("DELETE FROM media_files WHERE deck_id IS NULL AND created_at < ?", (now - 86400,))
            mid = db.insert_id(
                """
                INSERT INTO media_files (owner_id, deck_id, mime_type, content_hash, data_b64, width, height, byte_size, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (owner_id, deck_id, final_mime, raw_hash, b64, w, h, len(final_bytes), now),
            )
            db.commit()
        finally:
            db.close()

    return {
        "id": mid,
        "url": f"/api/media/{mid}",
        "mime_type": final_mime,
        "width": w,
        "height": h,
        "byte_size": len(final_bytes),
        "deduped": False,
    }


def parse_data_url(data_url: str) -> Tuple[bytes, str]:
    s = (data_url or "").strip()
    if not s:
        raise ValueError("Rasm tanlanmagan.")
    mime = "image/jpeg"
    if s.startswith("data:"):
        header, b64_part = s.split(",", 1)
        m = re.match(r"^data:([^;]+)", header, re.IGNORECASE)
        if m:
            mime = m.group(1).lower()
    else:
        b64_part = s
    raw = base64.b64decode(b64_part)
    return raw, mime


def save_media_data_url(
    data_url: str,
    owner_id: Optional[int] = None,
    deck_id: Optional[int] = None,
    max_dim: int = 1280,
) -> Dict[str, Any]:
    raw, mime = parse_data_url(data_url)
    return save_media_bytes(raw, mime_type=mime, owner_id=owner_id, deck_id=deck_id, optimize=True, max_dim=max_dim)


def get_media_file(media_id: int) -> Optional[Dict[str, Any]]:
    db = get_db()
    try:
        return db.fetchone(
            "SELECT id, mime_type, data_b64, width, height, byte_size, created_at FROM media_files WHERE id = ?",
            (media_id,),
        )
    finally:
        db.close()


def _collect_media_ids_from_card(card: Dict[str, Any]) -> List[int]:
    ids: List[int] = []
    chunks = [
        str(card.get("img") or card.get("image_url") or ""),
        str(card.get("q") or card.get("question") or ""),
    ]
    for opt in card.get("c") or []:
        chunks.append(str(opt))
    for opt in card.get("w") or []:
        chunks.append(str(opt))
    for ch in chunks:
        for m in MEDIA_URL_RE.finditer(ch):
            mid = int(m.group(1))
            if mid not in ids:
                ids.append(mid)
    return ids


# ------------------------------------------------------------------
# Promos, Settings, Sessions, Decks & Leaderboard
# ------------------------------------------------------------------
def get_featured_promo(base_price_uzs: int) -> Optional[Dict[str, Any]]:
    db = get_db()
    try:
        row = db.fetchone(
            """
            SELECT code, max_uses, used_count, discount_percent
            FROM promo_codes
            WHERE is_active = 1 AND is_featured = 1 AND used_count < max_uses
            ORDER BY discount_percent DESC, id ASC LIMIT 1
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
            data.pop("tg_bot_token", None)
            data.pop("tg_admin_chat_ids", None)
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
            SELECT u.id, u.phone, u.full_name, u.is_paid, u.paid_at, u.is_admin, u.tg_id, u.created_at
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token = ? AND s.expires_at > ?
            """,
            (token, now),
        )
    finally:
        db.close()


def recalculate_deck_counts(db: DBAdapter, deck_id: int) -> None:
    topics = db.fetchall("SELECT id FROM topics WHERE deck_id = ? ORDER BY position ASC, id ASC", (deck_id,))
    total_cards = 0
    for idx, t in enumerate(topics, start=1):
        cnt_row = db.fetchone("SELECT COUNT(*) AS c FROM cards WHERE topic_id = ?", (t["id"],))
        c_cnt = int(cnt_row["c"]) if cnt_row else 0
        total_cards += c_cnt
        db.execute("UPDATE topics SET position = ?, card_count = ? WHERE id = ?", (idx, c_cnt, t["id"]))
    db.execute(
        "UPDATE decks SET total_cards = ?, total_topics = ? WHERE id = ?",
        (total_cards, len(topics), deck_id),
    )


def save_deck_with_topics(
    owner_id: int,
    title: str,
    subject: str,
    description: str,
    is_public: bool,
    source_format: str,
    topics_payload: List[Dict[str, Any]],
    group_name: str = "",
) -> Dict[str, Any]:
    now = int(time.time())
    share_code = secrets.token_urlsafe(7)
    total_cards = sum(len(t.get("cards", [])) for t in topics_payload)
    total_topics = len(topics_payload)
    clean_title = title.strip() or "Yangi baza"
    clean_subject = subject.strip() or "Umumiy"
    clean_group = group_name.strip()

    with DB_LOCK:
        db = get_db()
        try:
            deck_id = db.insert_id(
                """
                INSERT INTO decks (owner_id, title, subject, group_name, description, is_public, share_code, source_format, total_cards, total_topics, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    owner_id,
                    clean_title,
                    clean_subject,
                    clean_group,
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
            linked_media_ids: List[int] = []

            for t_idx, topic in enumerate(topics_payload, start=1):
                t_cards = topic.get("cards", [])
                topic_id = db.insert_id(
                    "INSERT INTO topics (deck_id, position, title, card_count) VALUES (?, ?, ?, ?)",
                    (deck_id, t_idx, topic.get("title", f"{t_idx}-mavzu"), len(t_cards)),
                )
                card_rows = []
                for card in t_cards:
                    img_url = str(card.get("img") or card.get("image_url") or "").strip()
                    occl_raw = card.get("occlusions") or card.get("occlusion") or []
                    occl_str = json.dumps(occl_raw, ensure_ascii=False) if occl_raw else ""
                    exp_raw = card.get("x") or card.get("explain") or None
                    exp_str = json.dumps(exp_raw, ensure_ascii=False) if isinstance(exp_raw, dict) and exp_raw.get("why") else ""
                    for mid in _collect_media_ids_from_card(card):
                        if mid not in linked_media_ids:
                            linked_media_ids.append(mid)
                    card_rows.append(
                        (
                            deck_id,
                            topic_id,
                            global_pos,
                            str(card.get("q") or "").strip(),
                            json.dumps(card.get("c") or [], ensure_ascii=False),
                            json.dumps(card.get("w") or [], ensure_ascii=False),
                            str(card.get("n") or ""),
                            exp_str,
                            img_url,
                            occl_str,
                        )
                    )
                    global_pos += 1
                db.executemany(
                    """
                    INSERT INTO cards (deck_id, topic_id, position, question, correct_json, wrong_json, note, explain_json, image_url, occlusion_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    card_rows,
                )

            for mid in linked_media_ids:
                db.execute(
                    "UPDATE media_files SET deck_id = ? WHERE id = ? AND (deck_id IS NULL OR owner_id = ?)",
                    (deck_id, mid, owner_id),
                )

            db.commit()
            return {
                "id": deck_id,
                "title": clean_title,
                "subject": clean_subject,
                "group_name": clean_group,
                "share_code": share_code,
                "total_cards": total_cards,
                "total_topics": total_topics,
            }
        finally:
            db.close()


def append_topics_to_deck(
    deck_id: int,
    actor_id: int,
    topics_payload: List[Dict[str, Any]],
    is_admin: bool = False,
) -> Dict[str, Any]:
    """Appends extra parsed topics/cards into an existing deck while preserving existing topics and SRS state."""
    with DB_LOCK:
        db = get_db()
        try:
            deck = db.fetchone("SELECT id, owner_id, total_cards, total_topics FROM decks WHERE id = ?", (deck_id,))
            if not deck:
                raise LookupError("Baza topilmadi.")
            if deck["owner_id"] != actor_id and not is_admin:
                raise PermissionError("Ruxsat yo'q.")

            max_t = db.fetchone("SELECT COALESCE(MAX(position), 0) AS mp FROM topics WHERE deck_id = ?", (deck_id,))
            max_c = db.fetchone("SELECT COALESCE(MAX(position), 0) AS mp FROM cards WHERE deck_id = ?", (deck_id,))
            t_pos = int(max_t["mp"] or 0) + 1
            global_pos = int(max_c["mp"] or 0) + 1
            linked_media_ids: List[int] = []
            added_cards = 0

            for topic in topics_payload:
                t_cards = topic.get("cards") or []
                if not t_cards:
                    continue
                topic_id = db.insert_id(
                    "INSERT INTO topics (deck_id, position, title, card_count) VALUES (?, ?, ?, ?)",
                    (deck_id, t_pos, str(topic.get("title") or f"{t_pos}-mavzu").strip(), len(t_cards)),
                )
                t_pos += 1
                card_rows = []
                for card in t_cards:
                    img_url = str(card.get("img") or card.get("image_url") or "").strip()
                    occl_raw = card.get("occlusions") or card.get("occlusion") or []
                    occl_str = json.dumps(occl_raw, ensure_ascii=False) if occl_raw else ""
                    exp_raw = card.get("x") or card.get("explain") or None
                    exp_str = json.dumps(exp_raw, ensure_ascii=False) if isinstance(exp_raw, dict) and exp_raw.get("why") else ""
                    for mid in _collect_media_ids_from_card(card):
                        if mid not in linked_media_ids:
                            linked_media_ids.append(mid)
                    card_rows.append(
                        (
                            deck_id,
                            topic_id,
                            global_pos,
                            str(card.get("q") or "").strip(),
                            json.dumps(card.get("c") or [], ensure_ascii=False),
                            json.dumps(card.get("w") or [], ensure_ascii=False),
                            str(card.get("n") or ""),
                            exp_str,
                            img_url,
                            occl_str,
                        )
                    )
                    global_pos += 1
                    added_cards += 1
                db.executemany(
                    """
                    INSERT INTO cards (deck_id, topic_id, position, question, correct_json, wrong_json, note, explain_json, image_url, occlusion_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    card_rows,
                )

            for mid in linked_media_ids:
                db.execute(
                    "UPDATE media_files SET deck_id = ? WHERE id = ? AND (deck_id IS NULL OR owner_id = ?)",
                    (deck_id, mid, actor_id),
                )

            recalculate_deck_counts(db, deck_id)
            updated = db.fetchone("SELECT total_cards, total_topics FROM decks WHERE id = ?", (deck_id,))
            db.commit()
            return {
                "deck_id": deck_id,
                "added_cards": added_cards,
                "total_cards": int(updated["total_cards"] or 0),
                "total_topics": int(updated["total_topics"] or 0),
            }
        finally:
            db.close()


def merge_decks_into_one(
    actor_id: int,
    deck_ids: List[int],
    title: str,
    subject: str = "",
    group_name: str = "",
    description: str = "",
    is_public: bool = False,
    delete_originals: bool = False,
    is_admin: bool = False,
    is_paid: bool = False,
) -> Dict[str, Any]:
    """
    Combines 2+ decks (e.g. Gistologiya + Anatomiya + Biokimyo -> '2-kurs') into one unified deck,
    preserving chapters, embedded media, occlusions, AI explanations, and the user's SRS progress.
    """
    unique_ids: List[int] = []
    for raw_id in deck_ids:
        did = int(raw_id)
        if did > 0 and did not in unique_ids:
            unique_ids.append(did)
    if len(unique_ids) < 2:
        raise ValueError("Birlashtirish uchun kamida 2 ta baza tanlang.")

    now = int(time.time())
    share_code = secrets.token_urlsafe(7)

    with DB_LOCK:
        db = get_db()
        try:
            src_decks: List[Dict[str, Any]] = []
            for did in unique_ids:
                drow = db.fetchone("SELECT * FROM decks WHERE id = ?", (did,))
                if not drow:
                    raise LookupError(f"#{did} baza topilmadi.")
                is_owner = drow["owner_id"] == actor_id
                if not drow["is_public"] and not is_owner and not is_admin:
                    raise PermissionError(f"'{drow['title']}' bazasini o'qish ruxsati yo'q.")
                if not is_owner and not is_paid and not is_admin:
                    raise PermissionError("Umumiy bazalarni birlashtirish uchun Premium faol bo'lishi kerak.")
                if delete_originals and not is_owner and not is_admin:
                    raise PermissionError(f"'{drow['title']}' bazasini o'chirish faqat muallifga ruxsat etilgan.")
                src_decks.append(drow)

            clean_title = title.strip() or " + ".join(d["title"] for d in src_decks)[:120]
            clean_subject = subject.strip() or (group_name.strip() or "Birlashtirilgan kurs")
            clean_group = group_name.strip()
            clean_desc = description.strip() or ("Birlashtirilgan fanlar: " + ", ".join(d["title"] for d in src_decks))

            new_deck_id = db.insert_id(
                """
                INSERT INTO decks (owner_id, title, subject, group_name, description, is_public, share_code, source_format, total_cards, total_topics, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?)
                """,
                (
                    actor_id,
                    clean_title,
                    clean_subject,
                    clean_group,
                    clean_desc,
                    1 if (is_public and is_admin) else 0,
                    share_code,
                    "Birlashtirilgan",
                    now,
                ),
            )

            t_pos = 1
            global_pos = 1
            srs_copies: List[Tuple[int, int, int, int, int, int, int, int]] = []

            for drow in src_decks:
                src_topics = db.fetchall(
                    "SELECT * FROM topics WHERE deck_id = ? ORDER BY position ASC, id ASC",
                    (drow["id"],),
                )
                multi_topics = len(src_topics) > 1
                srs_rows = db.fetchall(
                    "SELECT card_id, box, starred, errors, due_step, updated_at FROM srs_progress WHERE user_id = ? AND deck_id = ?",
                    (actor_id, drow["id"]),
                )
                srs_map = {r["card_id"]: r for r in srs_rows}

                for st in src_topics:
                    scards = db.fetchall(
                        """
                        SELECT id, question, correct_json, wrong_json, note, explain_json, image_url, occlusion_json
                        FROM cards
                        WHERE topic_id = ?
                        ORDER BY position ASC, id ASC
                        """,
                        (st["id"],),
                    )
                    if not scards:
                        continue
                    raw_t_title = (st.get("title") or "").strip()
                    src_label = (drow.get("title") or "Baza").strip()
                    if not multi_topics and raw_t_title.lower() in ("umumiy", "1-mavzu", "barcha savollar", ""):
                        merged_t_title = src_label
                    elif raw_t_title.lower().startswith(src_label.lower()):
                        merged_t_title = raw_t_title
                    else:
                        merged_t_title = f"{src_label} · {raw_t_title}"

                    new_topic_id = db.insert_id(
                        "INSERT INTO topics (deck_id, position, title, card_count) VALUES (?, ?, ?, ?)",
                        (new_deck_id, t_pos, merged_t_title, len(scards)),
                    )
                    t_pos += 1

                    for sc in scards:
                        new_card_id = db.insert_id(
                            """
                            INSERT INTO cards (deck_id, topic_id, position, question, correct_json, wrong_json, note, explain_json, image_url, occlusion_json)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                new_deck_id,
                                new_topic_id,
                                global_pos,
                                sc["question"],
                                sc["correct_json"],
                                sc["wrong_json"],
                                sc["note"],
                                sc.get("explain_json") or "",
                                sc.get("image_url") or "",
                                sc.get("occlusion_json") or "",
                            ),
                        )
                        global_pos += 1
                        old_srs = srs_map.get(sc["id"])
                        if old_srs:
                            srs_copies.append(
                                (
                                    actor_id,
                                    new_card_id,
                                    new_deck_id,
                                    int(old_srs["box"]),
                                    int(old_srs["starred"]),
                                    int(old_srs["errors"]),
                                    int(old_srs["due_step"]),
                                    int(old_srs["updated_at"]),
                                )
                            )

            if srs_copies:
                db.executemany(
                    """
                    INSERT INTO srs_progress (user_id, card_id, deck_id, box, starred, errors, due_step, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    srs_copies,
                )

            if delete_originals:
                # Re-attach media blobs to merged deck BEFORE deleting source decks so ON DELETE CASCADE won't drop images!
                for did in unique_ids:
                    db.execute("UPDATE media_files SET deck_id = ? WHERE deck_id = ?", (new_deck_id, did))
                for did in unique_ids:
                    db.execute("DELETE FROM decks WHERE id = ?", (did,))

            recalculate_deck_counts(db, new_deck_id)
            created = db.fetchone("SELECT * FROM decks WHERE id = ?", (new_deck_id,))
            db.commit()
            return created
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
