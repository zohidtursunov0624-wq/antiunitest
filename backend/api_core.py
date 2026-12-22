import base64
import gzip
import json
import mimetypes
import os
import re
import secrets
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ai_explain import batch_generate, extract_cards_from_image, generate_for_card, get_keys
from database import (
    DB_LOCK,
    MEDIA_URL_RE,
    append_topics_to_deck,
    create_session,
    ensure_db_ready,
    get_db,
    get_featured_promo,
    get_leaderboard,
    get_media_file,
    get_settings,
    get_user_by_token,
    hash_password,
    merge_decks_into_one,
    recalculate_deck_counts,
    save_deck_with_topics,
    save_media_bytes,
    save_media_data_url,
    update_settings,
    verify_password,
)
from parser import IMG_TOKEN_RE, parse_baza
from payments import (
    build_checkout_urls,
    complete_sandbox_payment,
    handle_click_webhook,
    handle_payme_rpc,
    redeem_promo_code,
    review_payment_receipt,
    submit_payment_receipt,
)
from seed_data import seed_initial_public_deck
from telegram_bot import (
    handle_telegram_webhook,
    notify_admins_new_receipt,
    verify_telegram_webapp_init_data,
)
from topic_engine import categorize_cards_into_topics

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PUBLIC_DIR = os.path.join(REPO_ROOT, "public")


def _clean_phone(raw: str) -> str:
    s = raw.strip()
    if s.lower() == "admin":
        return "admin"
    if s.startswith("tg_") or s.startswith("@"):
        return s.lower()
    digits = re.sub(r"[^\d+]", "", s)
    return digits or s


def _sanitize_occlusions(raw: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: List[Dict[str, Any]] = []
    for idx, item in enumerate(raw[:24], start=1):
        if not isinstance(item, dict):
            continue
        try:
            x = max(0.0, min(0.98, round(float(item.get("x", 0)), 4)))
            y = max(0.0, min(0.98, round(float(item.get("y", 0)), 4)))
            w = max(0.02, min(1.0 - x, round(float(item.get("w", 0.15)), 4)))
            h = max(0.02, min(1.0 - y, round(float(item.get("h", 0.1)), 4)))
            label = str(item.get("label") or str(idx)).strip()[:24]
            out.append({"id": str(item.get("id") or f"m{idx}"), "x": x, "y": y, "w": w, "h": h, "label": label})
        except (TypeError, ValueError):
            continue
    return out


class PlatformRequestHandler(BaseHTTPRequestHandler):
    server_version = "AntiUniTest/2.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stdout.write(f"[{self.log_date_time_string()}] {fmt % args}\n")

    def _boot(self) -> None:
        ensure_db_ready()
        seed_initial_public_deck()

    def _normalized_path_and_query(self) -> tuple[str, Dict[str, Any]]:
        parsed_url = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed_url.query)
        path = parsed_url.path
        if "__path" in query:
            sub = (query.get("__path") or [""])[0].lstrip("/")
            path = "/api/" + sub
        return path, query

    def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
        data = json.dumps(
            payload,
            ensure_ascii=False,
            default=lambda x: int(x) if hasattr(x, "__int__") else str(x),
        ).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE, OPTIONS")
        self.end_headers()
        self.wfile.write(data)

    def _send_html(self, status: int, html: str) -> None:
        data = html.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_body_bytes(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return b""
        if length > 12 * 1024 * 1024:
            raise ValueError("Fayl hajmi juda katta (maksimum 12 MB).")
        return self.rfile.read(length)

    def _read_json_or_form(self) -> Dict[str, Any]:
        raw = self._read_body_bytes()
        if not raw:
            return {}
        ctype = (self.headers.get("Content-Type") or "").lower()
        if "application/x-www-form-urlencoded" in ctype:
            parsed = urllib.parse.parse_qs(raw.decode("utf-8", errors="replace"), keep_blank_values=True)
            return {k: v[0] if len(v) == 1 else v for k, v in parsed.items()}
        try:
            return json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            parsed = urllib.parse.parse_qs(raw.decode("utf-8", errors="replace"), keep_blank_values=True)
            return {k: v[0] if len(v) == 1 else v for k, v in parsed.items()}

    def _current_user(self) -> Optional[Dict[str, Any]]:
        auth = self.headers.get("Authorization") or ""
        if auth.startswith("Bearer "):
            return get_user_by_token(auth[7:].strip())
        return None

    def _require_pro_upload(self, user: Optional[Dict[str, Any]], login_msg: str = "Baza yuklash uchun avval tizimga kiring.") -> bool:
        if not user:
            self._send_json(401, {"ok": False, "error": login_msg})
            return False
        if not user.get("is_paid") and not user.get("is_admin"):
            self._send_json(
                403,
                {
                    "ok": False,
                    "code": "PRO_REQUIRED",
                    "error": "💎 Baza yuklash faqat PRO obunasi borlar uchun ochiq! Davom etish uchun PRO obunani faollashtiring.",
                },
            )
            return False
        return True

    def _base_url(self) -> str:
        proto = self.headers.get("X-Forwarded-Proto") or ("https" if os.environ.get("VERCEL") else "http")
        host = self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "localhost:8000"
        return f"{proto}://{host}"

    # ------------------------------------------------------------------
    # HTTP verbs
    # ------------------------------------------------------------------
    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE, OPTIONS")
        self.end_headers()

    def do_GET(self) -> None:
        try:
            self._boot()
            path, query = self._normalized_path_and_query()
            if path.startswith("/api/"):
                self._route_api_get(path, query)
                return
            self._serve_static(path)
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": f"Server xatosi: {exc}"})

    def do_POST(self) -> None:
        try:
            self._boot()
            path, _ = self._normalized_path_and_query()
            self._route_api_post(path)
        except ValueError as ve:
            self._send_json(400, {"ok": False, "error": str(ve)})
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": f"Server xatosi: {exc}"})

    def do_PATCH(self) -> None:
        try:
            self._boot()
            path, _ = self._normalized_path_and_query()
            self._route_api_patch(path)
        except ValueError as ve:
            self._send_json(400, {"ok": False, "error": str(ve)})
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": str(exc)})

    def do_DELETE(self) -> None:
        try:
            self._boot()
            path, _ = self._normalized_path_and_query()
            self._route_api_delete(path)
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": str(exc)})

    def _serve_static(self, path: str) -> None:
        rel = path.lstrip("/")
        if not rel or rel == "index.html":
            target = os.path.join(PUBLIC_DIR, "index.html")
        else:
            target = os.path.normpath(os.path.join(PUBLIC_DIR, rel))
            if not target.startswith(PUBLIC_DIR) or not os.path.isfile(target):
                target = os.path.join(PUBLIC_DIR, "index.html")

        if not os.path.isfile(target):
            self._send_html(404, "<h1>404 Topilmadi</h1>")
            return

        ctype, _ = mimetypes.guess_type(target)
        if not ctype:
            if target.endswith(".webmanifest"):
                ctype = "application/manifest+json"
            else:
                ctype = "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json", "application/manifest+json"):
            ctype += "; charset=utf-8"

        with open(target, "rb") as f:
            content = f.read()

        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(content)

    # ------------------------------------------------------------------
    # GET routes
    # ------------------------------------------------------------------
    def _route_api_get(self, path: str, query: Dict[str, Any]) -> None:
        # Fast immutable media endpoint (no session lookup needed for public/cached card images)
        m_media = re.match(r"^/api/media/(\d+)$", path)
        if m_media:
            self._handle_serve_media(int(m_media.group(1)))
            return

        user = self._current_user()

        if path == "/api/config":
            cfg = get_settings(include_secrets=False)
            base_price = int(cfg.get("price_uzs") or 24990)
            pending_cnt = 0
            if user and user.get("is_admin"):
                db = get_db()
                try:
                    pending_cnt = int(db.fetchone("SELECT COUNT(*) AS c FROM payment_requests WHERE status = 'pending'")["c"])
                finally:
                    db.close()
            self._send_json(
                200,
                {
                    "ok": True,
                    "settings": cfg,
                    "user": user,
                    "pending_receipts_count": pending_cnt,
                    "featured_promo": get_featured_promo(base_price),
                    "ai_vision_enabled": bool(get_keys()),
                },
            )
            return

        if path == "/api/payments/my-status":
            if not user:
                self._send_json(401, {"ok": False})
                return
            db = get_db()
            try:
                latest_req = db.fetchone(
                    "SELECT id, status, admin_note, created_at FROM payment_requests WHERE user_id = ? ORDER BY id DESC LIMIT 1",
                    (user["id"],),
                )
            finally:
                db.close()
            self._send_json(
                200,
                {
                    "ok": True,
                    "is_paid": bool(user.get("is_paid") or user.get("is_admin")),
                    "latest_request": latest_req,
                },
            )
            return

        if path == "/api/leaderboard":
            deck_param = (query.get("deck_id") or [""])[0].strip()
            did = int(deck_param) if deck_param.isdigit() and int(deck_param) > 0 else None
            lb = get_leaderboard(deck_id=did, current_user_id=user["id"] if user else None)
            self._send_json(200, {"ok": True, **lb})
            return

        if path == "/api/decks":
            self._handle_list_decks(user)
            return

        if path == "/api/decks/shared":
            code = (query.get("code") or [""])[0].strip()
            db = get_db()
            try:
                row = db.fetchone("SELECT id FROM decks WHERE share_code = ?", (code,))
                if not row:
                    self._send_json(404, {"ok": False, "error": "Ulashilgan baza topilmadi."})
                    return
                deck_id = row["id"]
            finally:
                db.close()
            self._handle_get_deck(deck_id, user, via_share=True)
            return

        m_deck = re.match(r"^/api/decks/(\d+)$", path)
        if m_deck:
            self._handle_get_deck(int(m_deck.group(1)), user, via_share=False)
            return

        if path == "/api/payments/checkout":
            if not user:
                self._send_json(401, {"ok": False, "error": "Avval tizimga kiring."})
                return
            urls = build_checkout_urls(user, self._base_url())
            self._send_json(200, {"ok": True, **urls})
            return

        if path == "/api/payments/sandbox-ui":
            provider = (query.get("provider") or ["click"])[0].upper()
            uid = (query.get("user_id") or ["0"])[0]
            cfg = get_settings(include_secrets=False)
            if cfg.get("payment_test_mode", "true").lower() != "true":
                self._send_html(403, "<h3>Test rejimi o'chirilgan.</h3>")
                return
            price = int(cfg.get("price_uzs") or 24990)
            html = f"""<!DOCTYPE html>
<html lang="uz"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>{provider} — Test To'lov Oynasi</title>
<style>
  body {{ font-family: -apple-system, system-ui, sans-serif; background: #0b1120; color: #f8fafc; display: flex; align-items: center; justify-content: center; min-height: 100dvh; margin: 0; padding: 16px; }}
  .box {{ background: #17223b; border: 1px solid #283655; border-radius: 18px; max-width: 420px; width: 100%; padding: 28px; text-align: center; box-shadow: 0 15px 40px rgba(0,0,0,0.4); }}
  .tag {{ display: inline-block; background: #3b82f6; color: #fff; font-weight: 700; font-size: 12px; padding: 4px 12px; border-radius: 99px; margin-bottom: 12px; }}
  .price {{ font-size: 30px; font-weight: 900; color: #10b981; margin: 14px 0; }}
  .btn {{ width: 100%; padding: 14px; border: none; border-radius: 12px; font-weight: 700; font-size: 15px; cursor: pointer; margin-top: 10px; }}
  .btn-ok {{ background: #10b981; color: #fff; }}
  .btn-cancel {{ background: #283655; color: #cbd5e1; }}
  p {{ font-size: 13px; color: #94a3b8; line-height: 1.5; }}
</style></head>
<body><div class="box">
  <span class="tag">{provider} SANDBOX (TEST REJIMI)</span>
  <h2 style="margin:6px 0">{cfg.get('platform_name', 'AntiUniTest')} — To'liq kirish</h2>
  <p>Admin panelda <b>Test rejimi</b> yoqilgan. Rasmiy Click/Payme kalitlarini ulaganingizda bu oyna o'rniga rasmiy to'lov sahifasi ochiladi.</p>
  <div class="price">{price:,} so'm</div>
  <form method="POST" action="/api/payments/sandbox-complete">
    <input type="hidden" name="user_id" value="{uid}" />
    <input type="hidden" name="provider" value="{provider.lower()}" />
    <button type="submit" class="btn btn-ok">✓ To'lovni tasdiqlash (Simulyatsiya)</button>
  </form>
  <button onclick="window.location.href='/'" class="btn btn-cancel">Bekor qilish</button>
</div></body></html>"""
            self._send_html(200, html)
            return

        if path == "/api/admin/overview":
            if not user or not user.get("is_admin"):
                self._send_json(403, {"ok": False, "error": "Faqat Admin uchun ruxsat etilgan."})
                return
            self._handle_admin_overview()
            return

        m_rec = re.match(r"^/api/admin/receipts/(\d+)$", path)
        if m_rec:
            if not user or not user.get("is_admin"):
                self._send_json(403, {"ok": False, "error": "Faqat Admin uchun ruxsat etilgan."})
                return
            rid = int(m_rec.group(1))
            db = get_db()
            try:
                row = db.fetchone("SELECT id, receipt_data_url FROM payment_requests WHERE id = ?", (rid,))
            finally:
                db.close()
            if not row:
                self._send_json(404, {"ok": False, "error": "Chek topilmadi."})
                return
            self._send_json(200, {"ok": True, "id": row["id"], "receipt_data_url": row["receipt_data_url"]})
            return

        self._send_json(404, {"ok": False, "error": "API manzili topilmadi."})

    def _handle_serve_media(self, media_id: int) -> None:
        item = get_media_file(media_id)
        if not item or not item.get("data_b64"):
            self._send_json(404, {"ok": False, "error": "Rasm topilmadi."})
            return

        etag = f'"m-{item["id"]}-{item.get("created_at") or 0}"'
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
            self.end_headers()
            return

        raw = base64.b64decode(item["data_b64"])
        mime = item.get("mime_type") or "image/jpeg"
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(raw)

    # ------------------------------------------------------------------
    # POST routes
    # ------------------------------------------------------------------
    def _route_api_post(self, path: str) -> None:
        if path == "/api/payments/click/prepare":
            params = self._read_json_or_form()
            self._send_json(200, handle_click_webhook(params, expected_action=0))
            return

        if path == "/api/payments/click/complete":
            params = self._read_json_or_form()
            self._send_json(200, handle_click_webhook(params, expected_action=1))
            return

        if path == "/api/telegram/webhook":
            expected_secret = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()
            if expected_secret:
                got_secret = (self.headers.get("X-Telegram-Bot-Api-Secret-Token") or "").strip()
                if not secrets.compare_digest(got_secret, expected_secret):
                    self._send_json(403, {"ok": False})
                    return
            upd = self._read_json_or_form()
            res = handle_telegram_webhook(upd, site_url=self._base_url())
            self._send_json(200, res)
            return

        if path == "/api/payments/payme":
            body = self._read_json_or_form()
            auth_hdr = self.headers.get("Authorization") or ""
            self._send_json(200, handle_payme_rpc(auth_hdr, body))
            return

        if path == "/api/payments/sandbox-complete":
            params = self._read_json_or_form()
            uid = int(params.get("user_id") or 0)
            prov = str(params.get("provider") or "click")
            complete_sandbox_payment(uid, prov)
            self.send_response(302)
            self.send_header("Location", "/?paid=1")
            self.end_headers()
            return

        body = self._read_json_or_form()
        user = self._current_user()

        if path == "/api/auth/telegram":
            init_data = str(body.get("init_data") or "")
            tg_user = verify_telegram_webapp_init_data(init_data)
            if not tg_user:
                self._send_json(401, {"ok": False, "error": "Telegram ma'lumotlari tasdiqlanmadi."})
                return
            tg_id_str = str(tg_user["id"])
            fname = str(tg_user.get("first_name") or "").strip()
            lname = str(tg_user.get("last_name") or "").strip()
            full_name = f"{fname} {lname}".strip() or f"Talaba {tg_id_str[-4:]}"
            uname = str(tg_user.get("username") or "").strip()
            phone_key = f"@{uname.lower()}" if uname else f"tg_{tg_id_str}"
            now = int(time.time())

            with DB_LOCK:
                db = get_db()
                try:
                    existing = db.fetchone(
                        "SELECT id FROM users WHERE tg_id = ? OR phone = ? LIMIT 1",
                        (tg_id_str, phone_key),
                    )
                    if existing:
                        uid = int(existing["id"])
                        db.execute("UPDATE users SET tg_id = ? WHERE id = ?", (tg_id_str, uid))
                    else:
                        uid = db.insert_id(
                            """
                            INSERT INTO users (phone, full_name, password_hash, is_paid, is_admin, tg_id, created_at)
                            VALUES (?, ?, ?, 0, 0, ?, ?)
                            """,
                            (phone_key, full_name, hash_password(secrets.token_urlsafe(16)), tg_id_str, now),
                        )
                    db.commit()
                finally:
                    db.close()

            token = create_session(uid)
            self._send_json(200, {"ok": True, "token": token, "user": get_user_by_token(token)})
            return

        if path == "/api/auth/register":
            phone = _clean_phone(str(body.get("phone") or ""))
            full_name = str(body.get("full_name") or "").strip()
            password = str(body.get("password") or "")
            if len(phone) < 4:
                self._send_json(400, {"ok": False, "error": "Telefon raqam yoki loginni to'g'ri kiriting."})
                return
            if len(password) < 4:
                self._send_json(400, {"ok": False, "error": "Parol kamida 4 ta belgidan iborat bo'lsin."})
                return
            if not full_name:
                full_name = phone

            now = int(time.time())
            with DB_LOCK:
                db = get_db()
                try:
                    exists = db.fetchone("SELECT id FROM users WHERE phone = ?", (phone,))
                    if exists:
                        self._send_json(400, {"ok": False, "error": "Bu telefon raqam / login allaqachon ro'yxatdan o'tgan."})
                        return
                    uid = db.insert_id(
                        """
                        INSERT INTO users (phone, full_name, password_hash, is_paid, is_admin, created_at)
                        VALUES (?, ?, ?, 0, 0, ?)
                        """,
                        (phone, full_name, hash_password(password), now),
                    )
                    db.commit()
                finally:
                    db.close()

            token = create_session(uid)
            self._send_json(200, {"ok": True, "token": token, "user": get_user_by_token(token)})
            return

        if path == "/api/auth/login":
            phone = _clean_phone(str(body.get("phone") or ""))
            password = str(body.get("password") or "")
            db = get_db()
            try:
                row = db.fetchone("SELECT * FROM users WHERE phone = ?", (phone,))
            finally:
                db.close()

            if not row or not verify_password(password, row["password_hash"]):
                self._send_json(401, {"ok": False, "error": "Login (telefon) yoki parol noto'g'ri."})
                return

            token = create_session(row["id"])
            self._send_json(200, {"ok": True, "token": token, "user": get_user_by_token(token)})
            return

        if path == "/api/auth/logout":
            auth = self.headers.get("Authorization") or ""
            if auth.startswith("Bearer "):
                tok = auth[7:].strip()
                with DB_LOCK:
                    db = get_db()
                    try:
                        db.execute("DELETE FROM sessions WHERE token = ?", (tok,))
                        db.commit()
                    finally:
                        db.close()
            self._send_json(200, {"ok": True})
            return

        if path == "/api/media/upload":
            if not self._require_pro_upload(user, "Rasm yuklash uchun tizimga kiring."):
                return
            data_url = str(body.get("data_url") or "")
            deck_id_raw = body.get("deck_id")
            deck_id = int(deck_id_raw) if str(deck_id_raw or "").isdigit() and int(deck_id_raw) > 0 else None
            if deck_id:
                db = get_db()
                try:
                    drow = db.fetchone("SELECT owner_id FROM decks WHERE id = ?", (deck_id,))
                    if not drow or (drow["owner_id"] != user["id"] and not user.get("is_admin")):
                        deck_id = None
                finally:
                    db.close()
            media = save_media_data_url(data_url, owner_id=user["id"], deck_id=deck_id, max_dim=1280)
            self._send_json(200, {"ok": True, "media": media})
            return

        if path == "/api/baza/vision-parse":
            if not self._require_pro_upload(user, "Rasmdan test chiqarish uchun tizimga kiring."):
                return
            data_url = str(body.get("data_url") or "")
            mode = str(body.get("mode") or "auto")
            hint = str(body.get("hint") or "")
            media = save_media_data_url(data_url, owner_id=user["id"], deck_id=None, max_dim=1280)
            if not get_keys():
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "ai_used": False,
                        "media": media,
                        "cards": [
                            {
                                "q": hint.strip() or "Rasmda nima tasvirlangan?",
                                "c": ["To'g'ri javobni kiriting"],
                                "w": ["Variant 2", "Variant 3", "Variant 4"],
                                "img": media["url"],
                            }
                        ],
                    },
                )
                return
            stored = get_media_file(media["id"])
            try:
                cards = extract_cards_from_image(
                    data_b64=stored["data_b64"],
                    mime_type=stored["mime_type"],
                    media_url=media["url"],
                    user_hint=hint,
                    mode=mode,
                )
            except Exception as exc:
                self._send_json(503, {"ok": False, "media": media, "error": f"AI tahlilda xatolik: {exc}"})
                return
            if not cards:
                self._send_json(
                    400,
                    {
                        "ok": False,
                        "media": media,
                        "error": "Rasmdan savol ajratib bo'lmadi. Yozuvlar aniqroq rasm yuklang yoki 'Qo'lda rasmli kartochka' rejimidan foydalaning.",
                    },
                )
                return
            self._send_json(200, {"ok": True, "ai_used": True, "media": media, "cards": cards})
            return

        if path == "/api/baza/preview":
            if not self._require_pro_upload(user, "Baza yuklash uchun avval tizimga kiring (3 soniya oladi)."):
                return
            filename = str(body.get("filename") or "baza.txt")
            b64 = body.get("content_base64")
            raw_text = body.get("raw_text")
            doc_xml_str = body.get("document_xml")
            doc_xml_gz_b64 = body.get("document_xml_gz_b64")
            rels_xml_str = body.get("rels_xml")
            media_map = body.get("media_map") if isinstance(body.get("media_map"), dict) else None
            pdf_lines = body.get("pdf_lines") if isinstance(body.get("pdf_lines"), list) else None
            pdf_lines_gz_b64 = body.get("pdf_lines_gz_b64")
            topic_mode = str(body.get("topic_mode") or "auto")
            chunk_size = int(body.get("chunk_size") or 30)
            assume_first = bool(body.get("assume_first"))
            allow_open = bool(body.get("allow_open_questions"))

            if pdf_lines_gz_b64 and pdf_lines is None:
                pdf_lines = json.loads(gzip.decompress(base64.b64decode(str(pdf_lines_gz_b64))).decode("utf-8"))

            doc_xml_bytes = None
            if doc_xml_gz_b64:
                doc_xml_bytes = gzip.decompress(base64.b64decode(str(doc_xml_gz_b64)))
            elif doc_xml_str:
                doc_xml_bytes = str(doc_xml_str).encode("utf-8")

            rels_xml_bytes = str(rels_xml_str).encode("utf-8") if rels_xml_str else None

            file_bytes = None
            if b64 and not doc_xml_bytes and pdf_lines is None:
                if "," in str(b64) and str(b64).startswith("data:"):
                    b64 = str(b64).split(",", 1)[1]
                file_bytes = base64.b64decode(b64)

            def _docx_img_saver(raw_img: bytes, mime_type: str) -> str:
                saved = save_media_bytes(raw_img, mime_type=mime_type, owner_id=user["id"], deck_id=None, max_dim=1200)
                return saved["url"]

            parsed = parse_baza(
                filename=filename,
                file_bytes=file_bytes,
                raw_text=raw_text,
                assume_first_if_unmarked=assume_first,
                allow_open_questions=allow_open,
                image_saver=_docx_img_saver,
                document_xml=doc_xml_bytes,
                rels_xml=rels_xml_bytes,
                media_map=media_map,
                pdf_lines=pdf_lines,
            )
            if not parsed.get("ok"):
                self._send_json(400, parsed)
                return

            topics = categorize_cards_into_topics(parsed["cards"], mode=topic_mode, chunk_size=chunk_size)
            self._send_json(
                200,
                {
                    "ok": True,
                    "format": parsed["format"],
                    "stats": parsed["stats"],
                    "topics": topics,
                },
            )
            return

        if path == "/api/baza/save":
            if not self._require_pro_upload(user, "Avval tizimga kiring."):
                return
            title = str(body.get("title") or "Mening bazam").strip()
            subject = str(body.get("subject") or "Umumiy").strip()
            group_name = str(body.get("group_name") or "").strip()
            description = str(body.get("description") or "").strip()
            source_format = str(body.get("format") or "auto")
            want_public = bool(body.get("is_public")) and bool(user.get("is_admin"))
            topics_payload = body.get("topics") or []

            if not topics_payload or not isinstance(topics_payload, list):
                self._send_json(400, {"ok": False, "error": "Saqlash uchun savollar topilmadi."})
                return

            saved = save_deck_with_topics(
                owner_id=user["id"],
                title=title,
                subject=subject,
                description=description,
                is_public=want_public,
                source_format=source_format,
                topics_payload=topics_payload,
                group_name=group_name,
            )
            self._send_json(200, {"ok": True, "deck": saved})
            return

        if path == "/api/decks/bulk-group":
            if not user:
                self._send_json(401, {"ok": False, "error": "Avval tizimga kiring."})
                return
            raw_ids = body.get("deck_ids") or []
            deck_ids = [int(x) for x in raw_ids if str(x).isdigit() and int(x) > 0]
            group_name = str(body.get("group_name") or "").strip()
            if not deck_ids:
                self._send_json(400, {"ok": False, "error": "Kamida bitta baza tanlang."})
                return
            updated_cnt = 0
            with DB_LOCK:
                db = get_db()
                try:
                    for did in deck_ids:
                        drow = db.fetchone("SELECT id, owner_id FROM decks WHERE id = ?", (did,))
                        if drow and (drow["owner_id"] == user["id"] or user.get("is_admin")):
                            db.execute("UPDATE decks SET group_name = ? WHERE id = ?", (group_name, did))
                            updated_cnt += 1
                    db.commit()
                finally:
                    db.close()
            self._send_json(200, {"ok": True, "updated": updated_cnt, "group_name": group_name})
            return

        if path == "/api/decks/rename-group":
            if not user:
                self._send_json(401, {"ok": False, "error": "Avval tizimga kiring."})
                return
            old_group = str(body.get("old_group") or "").strip()
            new_group = str(body.get("new_group") or "").strip()
            if not old_group:
                self._send_json(400, {"ok": False, "error": "Eski guruh nomini kiriting."})
                return
            with DB_LOCK:
                db = get_db()
                try:
                    if user.get("is_admin"):
                        db.execute("UPDATE decks SET group_name = ? WHERE group_name = ?", (new_group, old_group))
                    else:
                        db.execute(
                            "UPDATE decks SET group_name = ? WHERE group_name = ? AND owner_id = ?",
                            (new_group, old_group, user["id"]),
                        )
                    db.commit()
                finally:
                    db.close()
            self._send_json(200, {"ok": True, "group_name": new_group})
            return

        if path == "/api/decks/merge":
            if not user:
                self._send_json(401, {"ok": False, "error": "Avval tizimga kiring."})
                return
            raw_ids = body.get("deck_ids") or []
            deck_ids = [int(x) for x in raw_ids if str(x).isdigit() and int(x) > 0]
            try:
                merged = merge_decks_into_one(
                    actor_id=user["id"],
                    deck_ids=deck_ids,
                    title=str(body.get("title") or "").strip(),
                    subject=str(body.get("subject") or "").strip(),
                    group_name=str(body.get("group_name") or "").strip(),
                    description=str(body.get("description") or "").strip(),
                    is_public=bool(body.get("is_public")),
                    delete_originals=bool(body.get("delete_originals")),
                    is_admin=bool(user.get("is_admin")),
                    is_paid=bool(user.get("is_paid")),
                )
            except LookupError as le:
                self._send_json(404, {"ok": False, "error": str(le)})
                return
            except PermissionError as pe:
                self._send_json(403, {"ok": False, "error": str(pe)})
                return
            self._send_json(200, {"ok": True, "deck": merged})
            return

        m_append = re.match(r"^/api/decks/(\d+)/append$", path)
        if m_append:
            if not self._require_pro_upload(user, "Avval tizimga kiring."):
                return
            did = int(m_append.group(1))
            topics_payload = body.get("topics") or []
            if not topics_payload or not isinstance(topics_payload, list):
                self._send_json(400, {"ok": False, "error": "Qo'shish uchun savollar topilmadi."})
                return
            try:
                res = append_topics_to_deck(did, user["id"], topics_payload, is_admin=bool(user.get("is_admin")))
            except LookupError as le:
                self._send_json(404, {"ok": False, "error": str(le)})
                return
            except PermissionError as pe:
                self._send_json(403, {"ok": False, "error": str(pe)})
                return
            self._send_json(200, {"ok": True, **res})
            return

        m_add_cards = re.match(r"^/api/decks/(\d+)/cards$", path)
        if m_add_cards:
            if not self._require_pro_upload(user, "Avval tizimga kiring."):
                return
            self._handle_add_cards_to_deck(int(m_add_cards.group(1)), user, body)
            return

        m_deck_exp = re.match(r"^/api/decks/(\d+)/explain-batch$", path)
        if m_deck_exp:
            if not user:
                self._send_json(401, {"ok": False, "error": "Avval tizimga kiring."})
                return
            did = int(m_deck_exp.group(1))
            topic_id = int(body.get("topic_id") or 0)
            if not get_keys():
                self._send_json(400, {"ok": False, "error": "GEMINI_API_KEYS sozlanmagan."})
                return
            db = get_db()
            try:
                drow = db.fetchone("SELECT id, owner_id FROM decks WHERE id = ?", (did,))
            finally:
                db.close()
            if not drow:
                self._send_json(404, {"ok": False, "error": "Baza topilmadi."})
                return
            is_owner = int(drow["owner_id"]) == int(user["id"])
            if not user.get("is_admin") and not (is_owner and user.get("is_paid")):
                self._send_json(403, {"ok": False, "error": "Ommaviy AI logika yaratish Admin yoki Premium baza muallifi uchun ochiq."})
                return
            res = batch_generate(did, per_call=4, topic_id=topic_id)
            self._send_json(200, {"ok": True, **res})
            return

        if path == "/api/srs/update":
            if not user:
                self._send_json(401, {"ok": False, "error": "Avval tizimga kiring."})
                return
            card_id = int(body.get("card_id") or 0)
            deck_id = int(body.get("deck_id") or 0)
            box = int(body.get("box") if body.get("box") is not None else -1)
            starred = 1 if body.get("starred") else 0
            errors = int(body.get("errors") or 0)
            due_step = int(body.get("due_step") or 0)

            with DB_LOCK:
                db = get_db()
                try:
                    db.execute(
                        """
                        INSERT INTO srs_progress (user_id, card_id, deck_id, box, starred, errors, due_step, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(user_id, card_id) DO UPDATE SET
                            box = excluded.box,
                            starred = excluded.starred,
                            errors = excluded.errors,
                            due_step = excluded.due_step,
                            updated_at = excluded.updated_at
                        """,
                        (user["id"], card_id, deck_id, box, starred, errors, due_step, int(time.time())),
                    )
                    db.commit()
                finally:
                    db.close()
            self._send_json(200, {"ok": True})
            return

        if path == "/api/srs/sync":
            if not user:
                self._send_json(401, {"ok": False, "error": "Avval tizimga kiring."})
                return
            items = body.get("items") or []
            if not isinstance(items, list):
                items = []
            now = int(time.time())
            rows = []
            for it in items[:500]:
                if not isinstance(it, dict):
                    continue
                cid = int(it.get("card_id") or 0)
                did = int(it.get("deck_id") or 0)
                if cid <= 0 or did <= 0:
                    continue
                rows.append(
                    (
                        user["id"],
                        cid,
                        did,
                        int(it.get("box") if it.get("box") is not None else -1),
                        1 if it.get("starred") else 0,
                        int(it.get("errors") or 0),
                        int(it.get("due_step") or 0),
                        now,
                    )
                )
            if rows:
                with DB_LOCK:
                    db = get_db()
                    try:
                        db.executemany(
                            """
                            INSERT INTO srs_progress (user_id, card_id, deck_id, box, starred, errors, due_step, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(user_id, card_id) DO NOTHING
                            """,
                            rows,
                        )
                        db.commit()
                    except Exception:
                        pass
                    finally:
                        db.close()
            self._send_json(200, {"ok": True, "synced": len(rows)})
            return

        if path == "/api/srs/reset":
            if not user:
                self._send_json(401, {"ok": False, "error": "Avval tizimga kiring."})
                return
            deck_id = int(body.get("deck_id") or 0)
            with DB_LOCK:
                db = get_db()
                try:
                    db.execute("DELETE FROM srs_progress WHERE user_id = ? AND deck_id = ?", (user["id"], deck_id))
                    db.commit()
                finally:
                    db.close()
            self._send_json(200, {"ok": True})
            return

        if path == "/api/payments/promo":
            if not user:
                self._send_json(401, {"ok": False, "error": "Avval tizimga kiring."})
                return
            code = str(body.get("code") or "")
            res = redeem_promo_code(user["id"], code)
            self._send_json(200 if res.get("ok") else 400, res)
            return

        if path == "/api/cards/explain":
            if not user:
                self._send_json(401, {"ok": False, "error": "Tushuntirishni ko'rish uchun tizimga kiring."})
                return
            cid = int(body.get("card_id") or 0)
            force = bool(body.get("force")) and bool(user.get("is_admin"))
            db = get_db()
            try:
                crow = db.fetchone(
                    "SELECT c.id, c.deck_id, c.position, d.owner_id FROM cards c JOIN decks d ON d.id = c.deck_id WHERE c.id = ?",
                    (cid,),
                )
            finally:
                db.close()
            if not crow:
                self._send_json(404, {"ok": False, "error": "Savol topilmadi."})
                return
            if bool(body.get("force")) and int(crow["owner_id"]) == int(user["id"]):
                force = True
            cfg = get_settings(include_secrets=False)
            demo_limit = max(1, int(cfg.get("free_demo_limit") or 15))
            has_full = bool(user.get("is_paid") or user.get("is_admin") or int(crow["owner_id"]) == int(user["id"]))
            if not has_full and int(crow["position"]) > demo_limit:
                self._send_json(403, {"ok": False, "error": "Bu savol Premium uchun."})
                return
            try:
                result = generate_for_card(cid, force=force)
            except Exception as exc:
                self._send_json(503, {"ok": False, "error": f"AI hozir band, birozdan keyin urinib ko'ring ({exc})"})
                return
            self._send_json(200, {"ok": True, "x": result})
            return

        if path == "/api/payments/receipt":
            if not user:
                self._send_json(401, {"ok": False, "error": "Avval tizimga kiring."})
                return
            receipt_b64 = str(body.get("receipt_data_url") or "")
            note = str(body.get("sender_note") or "")
            promo_code = str(body.get("promo_code") or "")
            ok, msg, req_id = submit_payment_receipt(user["id"], receipt_b64, note, promo_code)
            if ok and req_id:
                try:
                    notify_admins_new_receipt(req_id)
                except Exception:
                    pass
            self._send_json(200 if ok else 400, {"ok": ok, "message": msg})
            return

        if path.startswith("/api/admin/"):
            if not user or not user.get("is_admin"):
                self._send_json(403, {"ok": False, "error": "Faqat Admin uchun ruxsat etilgan."})
                return

            if path == "/api/admin/explain/batch":
                did = int(body.get("deck_id") or 0)
                topic_id = int(body.get("topic_id") or 0)
                if not get_keys():
                    self._send_json(400, {"ok": False, "error": "GEMINI_API_KEYS sozlanmagan."})
                    return
                res = batch_generate(did, per_call=4, topic_id=topic_id)
                self._send_json(200, {"ok": True, **res})
                return

            if path == "/api/admin/receipts/review":
                req_id = int(body.get("request_id") or 0)
                action = str(body.get("action") or "approve")
                admin_note = str(body.get("admin_note") or "")
                ok, msg = review_payment_receipt(req_id, action, admin_note)
                self._send_json(200 if ok else 400, {"ok": ok, "message": msg})
                return

            if path == "/api/admin/settings":
                new_admin_pass = str(body.get("new_admin_password") or "").strip()
                if new_admin_pass:
                    if len(new_admin_pass) < 6:
                        self._send_json(400, {"ok": False, "error": "Yangi Admin paroli kamida 6 ta belgidan iborat bo'lsin."})
                        return
                    with DB_LOCK:
                        db = get_db()
                        try:
                            db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(new_admin_pass), user["id"]))
                            db.commit()
                        finally:
                            db.close()
                update_settings(body)
                self._send_json(200, {"ok": True, "settings": get_settings(include_secrets=True)})
                return

            if path == "/api/admin/users/toggle-paid":
                target_id = int(body.get("user_id") or 0)
                new_paid = 1 if body.get("is_paid") else 0
                now = int(time.time()) if new_paid else None
                with DB_LOCK:
                    db = get_db()
                    try:
                        db.execute("UPDATE users SET is_paid = ?, paid_at = ? WHERE id = ?", (new_paid, now, target_id))
                        db.commit()
                    finally:
                        db.close()
                self._send_json(200, {"ok": True})
                return

            if path == "/api/admin/promos/create":
                code = str(body.get("code") or "").strip().upper()
                max_uses = max(1, int(body.get("max_uses") or 15))
                discount_percent = max(1, min(100, int(body.get("discount_percent") or 50)))
                is_featured = 1 if body.get("is_featured") else 0
                if len(code) < 3:
                    self._send_json(400, {"ok": False, "error": "Promo-kod kamida 3 ta belgidan iborat bo'lsin."})
                    return
                with DB_LOCK:
                    db = get_db()
                    try:
                        if is_featured:
                            db.execute("UPDATE promo_codes SET is_featured = 0 WHERE is_featured = 1")
                        db.execute(
                            """
                            INSERT INTO promo_codes (code, max_uses, used_count, discount_percent, is_featured, is_active, created_at)
                            VALUES (?, ?, 0, ?, ?, 1, ?)
                            """,
                            (code, max_uses, discount_percent, is_featured, int(time.time())),
                        )
                        db.commit()
                    except Exception:
                        self._send_json(400, {"ok": False, "error": "Bu promo-kod allaqachon mavjud."})
                        return
                    finally:
                        db.close()
                self._send_json(200, {"ok": True})
                return

            if path == "/api/admin/promos/toggle-featured":
                pid = int(body.get("id") or 0)
                make_feat = 1 if body.get("is_featured") else 0
                with DB_LOCK:
                    db = get_db()
                    try:
                        if make_feat:
                            db.execute("UPDATE promo_codes SET is_featured = 0 WHERE is_featured = 1")
                        db.execute("UPDATE promo_codes SET is_featured = ? WHERE id = ?", (make_feat, pid))
                        db.commit()
                    finally:
                        db.close()
                self._send_json(200, {"ok": True})
                return

            if path == "/api/admin/promos/delete":
                pid = int(body.get("id") or 0)
                with DB_LOCK:
                    db = get_db()
                    try:
                        db.execute("DELETE FROM promo_codes WHERE id = ?", (pid,))
                        db.commit()
                    finally:
                        db.close()
                self._send_json(200, {"ok": True})
                return

        self._send_json(404, {"ok": False, "error": "API manzili topilmadi."})

    # ------------------------------------------------------------------
    # PATCH & DELETE (Topics + Cards + Decks)
    # ------------------------------------------------------------------
    def _route_api_patch(self, path: str) -> None:
        user = self._current_user()
        if not user:
            self._send_json(401, {"ok": False, "error": "Avval tizimga kiring."})
            return
        body = self._read_json_or_form()

        m_topic = re.match(r"^/api/topics/(\d+)$", path)
        if m_topic:
            tid = int(m_topic.group(1))
            new_title = str(body.get("title") or "").strip()
            if not new_title:
                self._send_json(400, {"ok": False, "error": "Mavzu nomini kiriting."})
                return
            with DB_LOCK:
                db = get_db()
                try:
                    row = db.fetchone(
                        "SELECT t.id, d.owner_id FROM topics t JOIN decks d ON d.id = t.deck_id WHERE t.id = ?",
                        (tid,),
                    )
                    if not row:
                        self._send_json(404, {"ok": False, "error": "Mavzu topilmadi."})
                        return
                    if row["owner_id"] != user["id"] and not user.get("is_admin"):
                        self._send_json(403, {"ok": False, "error": "Ruxsat yo'q."})
                        return
                    db.execute("UPDATE topics SET title = ? WHERE id = ?", (new_title, tid))
                    db.commit()
                finally:
                    db.close()
            self._send_json(200, {"ok": True})
            return

        m_deck = re.match(r"^/api/decks/(\d+)$", path)
        if m_deck:
            did = int(m_deck.group(1))
            with DB_LOCK:
                db = get_db()
                try:
                    row = db.fetchone("SELECT * FROM decks WHERE id = ?", (did,))
                    if not row:
                        self._send_json(404, {"ok": False, "error": "Baza topilmadi."})
                        return
                    if row["owner_id"] != user["id"] and not user.get("is_admin"):
                        self._send_json(403, {"ok": False, "error": "Faqat muallif yoki Admin tahrirlay oladi."})
                        return
                    new_title = str(body["title"]).strip() if "title" in body else row["title"]
                    if not new_title:
                        self._send_json(400, {"ok": False, "error": "Baza nomini kiriting."})
                        return
                    new_subject = (str(body["subject"]).strip() or "Umumiy") if "subject" in body else row["subject"]
                    new_group = str(body["group_name"]).strip() if "group_name" in body else (row.get("group_name") or "")
                    new_desc = str(body["description"]).strip() if "description" in body else (row.get("description") or "")
                    new_pub = (1 if body["is_public"] else 0) if ("is_public" in body and user.get("is_admin")) else row["is_public"]
                    db.execute(
                        "UPDATE decks SET title = ?, subject = ?, group_name = ?, description = ?, is_public = ? WHERE id = ?",
                        (new_title, new_subject, new_group, new_desc, new_pub, did),
                    )
                    updated = db.fetchone("SELECT * FROM decks WHERE id = ?", (did,))
                    db.commit()
                finally:
                    db.close()
            self._send_json(200, {"ok": True, "deck": updated})
            return

        m_card = re.match(r"^/api/cards/(\d+)$", path)
        if m_card:
            self._handle_patch_card(int(m_card.group(1)), user, body)
            return

        self._send_json(404, {"ok": False, "error": "Manzil topilmadi."})

    def _route_api_delete(self, path: str) -> None:
        user = self._current_user()
        if not user:
            self._send_json(401, {"ok": False, "error": "Avval tizimga kiring."})
            return

        m_topic = re.match(r"^/api/topics/(\d+)$", path)
        if m_topic:
            tid = int(m_topic.group(1))
            with DB_LOCK:
                db = get_db()
                try:
                    row = db.fetchone(
                        "SELECT t.id, t.deck_id, d.owner_id FROM topics t JOIN decks d ON d.id = t.deck_id WHERE t.id = ?",
                        (tid,),
                    )
                    if not row:
                        self._send_json(404, {"ok": False, "error": "Mavzu topilmadi."})
                        return
                    if row["owner_id"] != user["id"] and not user.get("is_admin"):
                        self._send_json(403, {"ok": False, "error": "Faqat muallif yoki Admin o'chira oladi."})
                        return
                    db.execute("DELETE FROM cards WHERE topic_id = ?", (tid,))
                    db.execute("DELETE FROM topics WHERE id = ?", (tid,))
                    recalculate_deck_counts(db, int(row["deck_id"]))
                    db.commit()
                finally:
                    db.close()
            self._send_json(200, {"ok": True})
            return

        m_deck = re.match(r"^/api/decks/(\d+)$", path)
        if m_deck:
            did = int(m_deck.group(1))
            with DB_LOCK:
                db = get_db()
                try:
                    row = db.fetchone("SELECT owner_id FROM decks WHERE id = ?", (did,))
                    if not row:
                        self._send_json(404, {"ok": False, "error": "Baza topilmadi."})
                        return
                    if row["owner_id"] != user["id"] and not user.get("is_admin"):
                        self._send_json(403, {"ok": False, "error": "Faqat muallif yoki Admin o'chira oladi."})
                        return
                    # Detach any media files still referenced by merged/copied other decks
                    media_rows = db.fetchall("SELECT id FROM media_files WHERE deck_id = ?", (did,))
                    for mr in media_rows:
                        url_token = f"%/api/media/{mr['id']}%"
                        other_ref = db.fetchone(
                            "SELECT id FROM cards WHERE deck_id != ? AND (image_url LIKE ? OR correct_json LIKE ? OR wrong_json LIKE ?) LIMIT 1",
                            (did, url_token, url_token, url_token),
                        )
                        if other_ref:
                            db.execute("UPDATE media_files SET deck_id = NULL WHERE id = ?", (mr["id"],))
                    db.execute("DELETE FROM decks WHERE id = ?", (did,))
                    db.commit()
                finally:
                    db.close()
            self._send_json(200, {"ok": True})
            return

        m_card = re.match(r"^/api/cards/(\d+)$", path)
        if m_card:
            cid = int(m_card.group(1))
            with DB_LOCK:
                db = get_db()
                try:
                    row = db.fetchone(
                        "SELECT c.id, c.deck_id, d.owner_id FROM cards c JOIN decks d ON d.id = c.deck_id WHERE c.id = ?",
                        (cid,),
                    )
                    if not row:
                        self._send_json(404, {"ok": False, "error": "Savol topilmadi."})
                        return
                    if row["owner_id"] != user["id"] and not user.get("is_admin"):
                        self._send_json(403, {"ok": False, "error": "Faqat muallif yoki Admin o'chira oladi."})
                        return
                    db.execute("DELETE FROM cards WHERE id = ?", (cid,))
                    recalculate_deck_counts(db, int(row["deck_id"]))
                    db.commit()
                finally:
                    db.close()
            self._send_json(200, {"ok": True})
            return

        self._send_json(404, {"ok": False, "error": "Manzil topilmadi."})

    def _handle_add_cards_to_deck(self, deck_id: int, user: Dict[str, Any], body: Dict[str, Any]) -> None:
        raw_cards = body.get("cards")
        if not isinstance(raw_cards, list):
            raw_cards = [body]

        valid_cards: List[Dict[str, Any]] = []
        for rc in raw_cards:
            if not isinstance(rc, dict):
                continue
            q = str(rc.get("q") or "").strip()
            c_list = [str(x).strip() for x in (rc.get("c") or []) if str(x).strip()]
            w_list = [str(x).strip() for x in (rc.get("w") or []) if str(x).strip()]
            img = str(rc.get("img") or rc.get("image_url") or "").strip()
            if not q and img:
                q = "Rasmda ko'rsatilgan savolga to'g'ri javobni toping:"
            if not q or not c_list or not w_list:
                continue
            occl = _sanitize_occlusions(rc.get("occlusions"))
            exp_obj = rc.get("x") if isinstance(rc.get("x"), dict) and rc.get("x", {}).get("why") else None
            valid_cards.append(
                {
                    "q": q,
                    "c": c_list,
                    "w": w_list,
                    "n": str(rc.get("n") or "").strip(),
                    "img": img,
                    "occlusions": occl,
                    "x": exp_obj,
                }
            )

        if not valid_cards:
            self._send_json(400, {"ok": False, "error": "Savol, kamida 1 ta to'g'ri javob va noto'g'ri variantlarni kiriting."})
            return

        want_topic_id = int(body.get("topic_id") or 0)
        want_topic_title = str(body.get("topic_title") or "").strip()

        with DB_LOCK:
            db = get_db()
            try:
                deck = db.fetchone("SELECT id, owner_id FROM decks WHERE id = ?", (deck_id,))
                if not deck:
                    self._send_json(404, {"ok": False, "error": "Baza topilmadi."})
                    return
                if deck["owner_id"] != user["id"] and not user.get("is_admin"):
                    self._send_json(403, {"ok": False, "error": "Ushbu bazaga faqat muallif yoki Admin savol qo'sha oladi."})
                    return

                topic_row = None
                if want_topic_id > 0:
                    topic_row = db.fetchone("SELECT id FROM topics WHERE id = ? AND deck_id = ?", (want_topic_id, deck_id))
                if not topic_row and want_topic_title:
                    max_t = db.fetchone("SELECT COALESCE(MAX(position), 0) AS m FROM topics WHERE deck_id = ?", (deck_id,))
                    topic_id = db.insert_id(
                        "INSERT INTO topics (deck_id, position, title, card_count) VALUES (?, ?, ?, 0)",
                        (deck_id, int(max_t["m"]) + 1, want_topic_title),
                    )
                elif topic_row:
                    topic_id = int(topic_row["id"])
                else:
                    first_t = db.fetchone("SELECT id FROM topics WHERE deck_id = ? ORDER BY position ASC LIMIT 1", (deck_id,))
                    if first_t:
                        topic_id = int(first_t["id"])
                    else:
                        topic_id = db.insert_id(
                            "INSERT INTO topics (deck_id, position, title, card_count) VALUES (?, 1, 'Asosiy mavzu', 0)",
                            (deck_id,),
                        )

                max_pos_row = db.fetchone("SELECT COALESCE(MAX(position), 0) AS m FROM cards WHERE deck_id = ?", (deck_id,))
                next_pos = int(max_pos_row["m"]) + 1
                added_ids: List[int] = []

                for vc in valid_cards:
                    occl_str = json.dumps(vc["occlusions"], ensure_ascii=False) if vc["occlusions"] else ""
                    exp_str = json.dumps(vc["x"], ensure_ascii=False) if vc["x"] else ""
                    cid = db.insert_id(
                        """
                        INSERT INTO cards (deck_id, topic_id, position, question, correct_json, wrong_json, note, explain_json, image_url, occlusion_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            deck_id,
                            topic_id,
                            next_pos,
                            vc["q"],
                            json.dumps(vc["c"], ensure_ascii=False),
                            json.dumps(vc["w"], ensure_ascii=False),
                            vc["n"],
                            exp_str,
                            vc["img"],
                            occl_str,
                        ),
                    )
                    added_ids.append(cid)
                    next_pos += 1

                    for m in MEDIA_URL_RE.finditer(vc["img"] + " " + " ".join(vc["c"] + vc["w"])):
                        db.execute(
                            "UPDATE media_files SET deck_id = ? WHERE id = ? AND (deck_id IS NULL OR owner_id = ?)",
                            (deck_id, int(m.group(1)), user["id"]),
                        )

                recalculate_deck_counts(db, deck_id)
                db.commit()
            finally:
                db.close()

        self._send_json(200, {"ok": True, "added_count": len(added_ids), "card_ids": added_ids, "topic_id": topic_id})

    def _handle_patch_card(self, card_id: int, user: Dict[str, Any], body: Dict[str, Any]) -> None:
        with DB_LOCK:
            db = get_db()
            try:
                row = db.fetchone(
                    """
                    SELECT c.*, d.owner_id
                    FROM cards c
                    JOIN decks d ON d.id = c.deck_id
                    WHERE c.id = ?
                    """,
                    (card_id,),
                )
                if not row:
                    self._send_json(404, {"ok": False, "error": "Savol topilmadi."})
                    return
                if row["owner_id"] != user["id"] and not user.get("is_admin"):
                    self._send_json(403, {"ok": False, "error": "Ruxsat yo'q."})
                    return

                new_q = str(body["q"]).strip() if "q" in body else row["question"]
                new_c = (
                    [str(x).strip() for x in (body.get("c") or []) if str(x).strip()]
                    if "c" in body
                    else json.loads(row["correct_json"])
                )
                new_w = (
                    [str(x).strip() for x in (body.get("w") or []) if str(x).strip()]
                    if "w" in body
                    else json.loads(row["wrong_json"])
                )
                new_note = str(body["n"]).strip() if "n" in body else row["note"]
                new_img = str(body["img"]).strip() if "img" in body else (row.get("image_url") or "")
                if "occlusions" in body:
                    occl_list = _sanitize_occlusions(body.get("occlusions"))
                    new_occl = json.dumps(occl_list, ensure_ascii=False) if occl_list else ""
                else:
                    new_occl = row.get("occlusion_json") or ""
                    occl_list = json.loads(new_occl) if new_occl else []

                is_open_qa = (json.loads(row["wrong_json"]) == [])
                if not new_q or not new_c or (not new_w and not is_open_qa):
                    self._send_json(400, {"ok": False, "error": "Savol va javob variantlari bo'sh bo'lmasligi kerak."})
                    return

                clear_exp = bool(body.get("clear_explain")) or (
                    ("q" in body and new_q != row["question"])
                    or ("img" in body and new_img != (row.get("image_url") or ""))
                )
                new_exp = "" if clear_exp else (row.get("explain_json") or "")

                db.execute(
                    """
                    UPDATE cards
                    SET question = ?, correct_json = ?, wrong_json = ?, note = ?, image_url = ?, occlusion_json = ?, explain_json = ?
                    WHERE id = ?
                    """,
                    (
                        new_q,
                        json.dumps(new_c, ensure_ascii=False),
                        json.dumps(new_w, ensure_ascii=False),
                        new_note,
                        new_img,
                        new_occl,
                        new_exp,
                        card_id,
                    ),
                )

                for m in MEDIA_URL_RE.finditer(new_img + " " + " ".join(new_c + new_w)):
                    db.execute(
                        "UPDATE media_files SET deck_id = ? WHERE id = ? AND (deck_id IS NULL OR owner_id = ?)",
                        (row["deck_id"], int(m.group(1)), user["id"]),
                    )
                db.commit()
            finally:
                db.close()

        self._send_json(
            200,
            {
                "ok": True,
                "card": {
                    "id": card_id,
                    "q": new_q,
                    "c": new_c,
                    "w": new_w,
                    "n": new_note,
                    "img": new_img,
                    "occlusions": occl_list,
                    "x": json.loads(new_exp) if new_exp else None,
                },
            },
        )

    # ------------------------------------------------------------------
    # Data query helpers
    # ------------------------------------------------------------------
    def _handle_list_decks(self, user: Optional[Dict[str, Any]]) -> None:
        db = get_db()
        try:
            pub_rows = db.fetchall(
                """
                SELECT d.*,
                       (SELECT COUNT(*) FROM cards c WHERE c.deck_id = d.id AND c.image_url != '') AS image_cards
                FROM decks d
                WHERE d.is_public = 1
                ORDER BY d.created_at DESC
                """
            )
            my_rows = []
            progress_map: Dict[int, Dict[str, int]] = {}
            if user:
                my_rows = db.fetchall(
                    """
                    SELECT d.*,
                           (SELECT COUNT(*) FROM cards c WHERE c.deck_id = d.id AND c.image_url != '') AS image_cards
                    FROM decks d
                    WHERE d.owner_id = ? AND d.is_public = 0
                    ORDER BY d.created_at DESC
                    """,
                    (user["id"],),
                )
                prog_rows = db.fetchall(
                    """
                    SELECT deck_id,
                           SUM(CASE WHEN box >= 3 THEN 1 ELSE 0 END) AS mastered,
                           SUM(CASE WHEN box >= 0 AND box < 3 THEN 1 ELSE 0 END) AS learning
                    FROM srs_progress
                    WHERE user_id = ?
                    GROUP BY deck_id
                    """,
                    (user["id"],),
                )
                for pr in prog_rows:
                    progress_map[pr["deck_id"]] = {
                        "mastered": int(pr["mastered"] or 0),
                        "learning": int(pr["learning"] or 0),
                    }

            def fmt_deck(d: Dict[str, Any]) -> Dict[str, Any]:
                pm = progress_map.get(d["id"], {"mastered": 0, "learning": 0})
                d["mastered_cards"] = pm["mastered"]
                d["learning_cards"] = pm["learning"]
                d["image_cards"] = int(d.get("image_cards") or 0)
                d["can_edit"] = bool(user and (user["id"] == d["owner_id"] or user.get("is_admin")))
                return d

            self._send_json(
                200,
                {
                    "ok": True,
                    "public_decks": [fmt_deck(r) for r in pub_rows],
                    "my_decks": [fmt_deck(r) for r in my_rows],
                },
            )
        finally:
            db.close()

    def _handle_get_deck(self, deck_id: int, user: Optional[Dict[str, Any]], via_share: bool) -> None:
        cfg = get_settings(include_secrets=False)
        demo_limit = max(1, int(cfg.get("free_demo_limit") or 15))

        db = get_db()
        try:
            deck = db.fetchone("SELECT * FROM decks WHERE id = ?", (deck_id,))
            if not deck:
                self._send_json(404, {"ok": False, "error": "Baza topilmadi."})
                return

            is_owner = bool(user and user["id"] == deck["owner_id"])
            has_full_access = bool(is_owner or (user and (user.get("is_paid") or user.get("is_admin"))))

            if not deck["is_public"] and not is_owner and not via_share and not (user and user.get("is_admin")):
                self._send_json(403, {"ok": False, "error": "Bu shaxsiy bazaga kirish ruxsati yo'q."})
                return

            topics = db.fetchall(
                "SELECT id, deck_id, position, title, card_count FROM topics WHERE deck_id = ? ORDER BY position ASC",
                (deck_id,),
            )

            srs_by_card: Dict[int, Dict[str, Any]] = {}
            if user:
                for sr in db.fetchall(
                    "SELECT card_id, box, starred, errors, due_step FROM srs_progress WHERE user_id = ? AND deck_id = ?",
                    (user["id"], deck_id),
                ):
                    srs_by_card[sr["card_id"]] = {
                        "box": sr["box"],
                        "star": bool(sr["starred"]),
                        "err": sr["errors"],
                        "due": sr["due_step"],
                    }

            card_rows = db.fetchall(
                """
                SELECT id, topic_id, position, question, correct_json, wrong_json, note, explain_json, image_url, occlusion_json
                FROM cards
                WHERE deck_id = ?
                ORDER BY position ASC
                """,
                (deck_id,),
            )

            cards_out = []
            locked_count = 0
            image_cards_count = 0
            for idx, cr in enumerate(card_rows):
                img_url = cr.get("image_url") or ""
                if img_url or IMG_TOKEN_RE.search(cr.get("correct_json") or "") or IMG_TOKEN_RE.search(cr.get("wrong_json") or ""):
                    image_cards_count += 1
                is_locked = (not has_full_access) and (idx >= demo_limit)
                if is_locked:
                    locked_count += 1
                    cards_out.append(
                        {
                            "id": cr["id"],
                            "topic_id": cr["topic_id"],
                            "pos": cr["position"],
                            "q": cr["question"],
                            "c": [],
                            "w": [],
                            "n": "",
                            "img": "",
                            "has_img": bool(img_url),
                            "occlusions": [],
                            "locked": True,
                            "srs": {"box": -1, "star": False, "err": 0, "due": 0},
                        }
                    )
                else:
                    occl_raw = cr.get("occlusion_json") or ""
                    try:
                        occl_parsed = json.loads(occl_raw) if occl_raw else []
                    except Exception:
                        occl_parsed = []
                    try:
                        exp_parsed = json.loads(cr["explain_json"]) if cr.get("explain_json") else None
                    except Exception:
                        exp_parsed = None
                    cards_out.append(
                        {
                            "id": cr["id"],
                            "topic_id": cr["topic_id"],
                            "pos": cr["position"],
                            "q": cr["question"],
                            "c": json.loads(cr["correct_json"]),
                            "w": json.loads(cr["wrong_json"]),
                            "n": cr["note"],
                            "img": img_url,
                            "occlusions": occl_parsed,
                            "x": exp_parsed,
                            "locked": False,
                            "srs": srs_by_card.get(cr["id"], {"box": -1, "star": False, "err": 0, "due": 0}),
                        }
                    )

            deck["can_edit"] = bool(is_owner or (user and user.get("is_admin")))
            deck["image_cards"] = image_cards_count
            self._send_json(
                200,
                {
                    "ok": True,
                    "deck": deck,
                    "topics": topics,
                    "cards": cards_out,
                    "has_full_access": has_full_access,
                    "demo_limit": demo_limit,
                    "locked_count": locked_count,
                },
            )
        finally:
            db.close()

    def _handle_admin_overview(self) -> None:
        db = get_db()
        try:
            total_users = int(db.fetchone("SELECT COUNT(*) AS c FROM users")["c"])
            paid_users = int(db.fetchone("SELECT COUNT(*) AS c FROM users WHERE is_paid = 1 AND is_admin = 0")["c"])
            total_decks = int(db.fetchone("SELECT COUNT(*) AS c FROM decks")["c"])
            rev_tiyin = int(
                db.fetchone(
                    "SELECT COALESCE(SUM(amount_tiyin), 0) AS s FROM transactions WHERE state = 2 AND provider NOT LIKE 'promo%'"
                )["s"]
            )

            users = db.fetchall(
                """
                SELECT u.id, u.phone, u.full_name, u.is_paid, u.paid_at, u.is_admin, u.created_at,
                       (SELECT COUNT(*) FROM decks d WHERE d.owner_id = u.id) AS deck_count,
                       (SELECT COUNT(*) FROM srs_progress sp WHERE sp.user_id = u.id AND sp.box >= 3) AS mastered_count
                FROM users u
                ORDER BY u.created_at DESC
                LIMIT 200
                """
            )

            txs = db.fetchall(
                """
                SELECT t.id, t.provider, t.external_id, t.user_id, u.phone, u.full_name,
                       t.amount_tiyin, t.state, t.create_time, t.perform_time
                FROM transactions t
                LEFT JOIN users u ON u.id = t.user_id
                ORDER BY t.id DESC
                LIMIT 100
                """
            )

            promos = db.fetchall("SELECT * FROM promo_codes ORDER BY id DESC")

            # Lazy-load receipts (`receipt_data_url` excluded here to stay well below Vercel 4.5MB limit!)
            pay_requests = db.fetchall(
                """
                SELECT pr.id, pr.user_id, u.full_name, u.phone, pr.amount_uzs, pr.promo_code, pr.sender_note,
                       pr.status, pr.admin_note, pr.created_at, pr.reviewed_at
                FROM payment_requests pr
                JOIN users u ON u.id = pr.user_id
                ORDER BY CASE WHEN pr.status = 'pending' THEN 0 ELSE 1 END, pr.id DESC
                LIMIT 100
                """
            )
            pending_cnt = int(db.fetchone("SELECT COUNT(*) AS c FROM payment_requests WHERE status = 'pending'")["c"])

            self._send_json(
                200,
                {
                    "ok": True,
                    "stats": {
                        "total_users": total_users,
                        "paid_users": paid_users,
                        "total_decks": total_decks,
                        "revenue_uzs": rev_tiyin // 100,
                        "pending_receipts": pending_cnt,
                    },
                    "settings": get_settings(include_secrets=True),
                    "ai_keys": len(get_keys()),
                    "payment_requests": pay_requests,
                    "users": users,
                    "transactions": txs,
                    "promos": promos,
                },
            )
        finally:
            db.close()
