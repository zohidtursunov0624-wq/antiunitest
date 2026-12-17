import base64
import json
import mimetypes
import os
import re
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler
from typing import Any, Dict, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from database import (
    DB_LOCK,
    create_session,
    ensure_db_ready,
    get_db,
    get_featured_promo,
    get_leaderboard,
    get_settings,
    get_user_by_token,
    hash_password,
    save_deck_with_topics,
    update_settings,
    verify_password,
)
from parser import parse_baza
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
from ai_explain import batch_generate, generate_for_card, get_keys
from telegram_bot import handle_telegram_webhook, notify_admins_new_receipt
from topic_engine import categorize_cards_into_topics

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PUBLIC_DIR = os.path.join(REPO_ROOT, "public")


def _clean_phone(raw: str) -> str:
    s = raw.strip()
    if s.lower() == "admin":
        return "admin"
    digits = re.sub(r"[^\d+]", "", s)
    return digits or s


class PlatformRequestHandler(BaseHTTPRequestHandler):
    server_version = "AntiUniTest/1.0"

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
        if length > 25 * 1024 * 1024:
            raise ValueError("Fayl hajmi juda katta (maksimum 25 MB).")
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
            ctype = "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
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
<html lang="uz"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{provider} — Test To'lov Oynasi</title>
<style>
  body {{ font-family: system-ui, sans-serif; background: #0b1120; color: #f8fafc; display: flex; align-items: center; justify-content: center; min-height: 100vh; margin: 0; padding: 16px; }}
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

        self._send_json(404, {"ok": False, "error": "API manzili topilmadi."})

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

        if path == "/api/baza/preview":
            if not user:
                self._send_json(401, {"ok": False, "error": "Baza yuklash uchun avval tizimga kiring (3 soniya oladi)."})
                return
            filename = str(body.get("filename") or "baza.txt")
            b64 = body.get("content_base64")
            raw_text = body.get("raw_text")
            topic_mode = str(body.get("topic_mode") or "auto")
            chunk_size = int(body.get("chunk_size") or 30)
            assume_first = bool(body.get("assume_first"))

            file_bytes = None
            if b64:
                if "," in b64 and str(b64).startswith("data:"):
                    b64 = str(b64).split(",", 1)[1]
                file_bytes = base64.b64decode(b64)

            parsed = parse_baza(
                filename=filename,
                file_bytes=file_bytes,
                raw_text=raw_text,
                assume_first_if_unmarked=assume_first,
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
            if not user:
                self._send_json(401, {"ok": False, "error": "Avval tizimga kiring."})
                return
            title = str(body.get("title") or "Mening bazam").strip()
            subject = str(body.get("subject") or "Umumiy").strip()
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
            )
            self._send_json(200, {"ok": True, "deck": saved})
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
            db = get_db()
            try:
                crow = db.fetchone("SELECT id, deck_id, position FROM cards WHERE id = ?", (cid,))
            finally:
                db.close()
            if not crow:
                self._send_json(404, {"ok": False, "error": "Savol topilmadi."})
                return
            cfg = get_settings(include_secrets=False)
            demo_limit = max(1, int(cfg.get("free_demo_limit") or 15))
            has_full = bool(user.get("is_paid") or user.get("is_admin"))
            if not has_full and int(crow["position"]) > demo_limit:
                self._send_json(403, {"ok": False, "error": "Bu savol Premium uchun."})
                return
            try:
                result = generate_for_card(cid)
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
                if not get_keys():
                    self._send_json(400, {"ok": False, "error": "GEMINI_API_KEYS sozlanmagan."})
                    return
                res = batch_generate(did, per_call=3)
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
    # PATCH & DELETE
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

        self._send_json(404, {"ok": False, "error": "Manzil topilmadi."})

    def _route_api_delete(self, path: str) -> None:
        user = self._current_user()
        if not user:
            self._send_json(401, {"ok": False, "error": "Avval tizimga kiring."})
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
                    db.execute("DELETE FROM decks WHERE id = ?", (did,))
                    db.commit()
                finally:
                    db.close()
            self._send_json(200, {"ok": True})
            return

        self._send_json(404, {"ok": False, "error": "Manzil topilmadi."})

    # ------------------------------------------------------------------
    # Data query helpers
    # ------------------------------------------------------------------
    def _handle_list_decks(self, user: Optional[Dict[str, Any]]) -> None:
        db = get_db()
        try:
            pub_rows = db.fetchall("SELECT * FROM decks WHERE is_public = 1 ORDER BY created_at DESC")
            my_rows = []
            progress_map: Dict[int, Dict[str, int]] = {}
            if user:
                my_rows = db.fetchall(
                    "SELECT * FROM decks WHERE owner_id = ? AND is_public = 0 ORDER BY created_at DESC",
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
        has_full_access = bool(user and (user.get("is_paid") or user.get("is_admin")))

        db = get_db()
        try:
            deck = db.fetchone("SELECT * FROM decks WHERE id = ?", (deck_id,))
            if not deck:
                self._send_json(404, {"ok": False, "error": "Baza topilmadi."})
                return

            is_owner = bool(user and user["id"] == deck["owner_id"])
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
                "SELECT id, topic_id, position, question, correct_json, wrong_json, note, explain_json FROM cards WHERE deck_id = ? ORDER BY position ASC",
                (deck_id,),
            )

            cards_out = []
            locked_count = 0
            for idx, cr in enumerate(card_rows):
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
                            "locked": True,
                            "srs": {"box": -1, "star": False, "err": 0, "due": 0},
                        }
                    )
                else:
                    cards_out.append(
                        {
                            "id": cr["id"],
                            "topic_id": cr["topic_id"],
                            "pos": cr["position"],
                            "q": cr["question"],
                            "c": json.loads(cr["correct_json"]),
                            "w": json.loads(cr["wrong_json"]),
                            "n": cr["note"],
                            "x": (json.loads(cr["explain_json"]) if cr.get("explain_json") else None),
                            "locked": False,
                            "srs": srs_by_card.get(cr["id"], {"box": -1, "star": False, "err": 0, "due": 0}),
                        }
                    )

            deck["can_edit"] = bool(is_owner or (user and user.get("is_admin")))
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

            pay_requests = db.fetchall(
                """
                SELECT pr.id, pr.user_id, u.full_name, u.phone, pr.amount_uzs, pr.promo_code, pr.sender_note,
                       pr.receipt_data_url, pr.status, pr.admin_note, pr.created_at, pr.reviewed_at
                FROM payment_requests pr
                JOIN users u ON u.id = pr.user_id
                ORDER BY CASE WHEN pr.status = 'pending' THEN 0 ELSE 1 END, pr.id DESC
                LIMIT 100
                """
            )
            pending_cnt = sum(1 for r in pay_requests if r["status"] == "pending")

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
