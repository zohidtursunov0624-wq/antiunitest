import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

from database import DB_LOCK, get_db, get_featured_promo, get_settings, optimize_image_bytes, update_settings, verify_password
from payments import review_payment_receipt


def get_bot_token() -> str:
    env_tok = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if env_tok:
        return env_tok
    db = get_db()
    try:
        row = db.fetchone("SELECT value FROM settings WHERE key = 'tg_bot_token'")
        return (row["value"] if row else "").strip()
    finally:
        db.close()


def get_admin_chat_ids() -> List[str]:
    cfg_ids: List[str] = []
    env_cid = os.environ.get("TELEGRAM_ADMIN_CHAT_ID", "").strip()
    if env_cid:
        cfg_ids.extend([x.strip() for x in env_cid.split(",") if x.strip()])
    db = get_db()
    try:
        row = db.fetchone("SELECT value FROM settings WHERE key = 'tg_admin_chat_ids'")
        if row and row["value"]:
            for x in row["value"].split(","):
                xs = x.strip()
                if xs and xs not in cfg_ids:
                    cfg_ids.append(xs)
    finally:
        db.close()
    return cfg_ids


def add_admin_chat_id(chat_id: str) -> None:
    ids = get_admin_chat_ids()
    if str(chat_id) not in ids:
        ids.append(str(chat_id))
    with DB_LOCK:
        db = get_db()
        try:
            db.execute(
                "INSERT INTO settings (key, value) VALUES ('tg_admin_chat_ids', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (",".join(ids),),
            )
            db.commit()
        finally:
            db.close()


def tg_api_json(method: str, payload: Dict[str, Any], token: Optional[str] = None) -> Dict[str, Any]:
    bt = token or get_bot_token()
    if not bt:
        return {"ok": False, "description": "No bot token"}
    url = f"https://api.telegram.org/bot{bt}/{method}"
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as he:
        try:
            return json.loads(he.read().decode("utf-8"))
        except Exception:
            return {"ok": False, "description": str(he)}
    except Exception as exc:
        return {"ok": False, "description": str(exc)}


def tg_send_photo_bytes(
    chat_id: str,
    photo_bytes: bytes,
    caption: str,
    reply_markup: Optional[Dict[str, Any]] = None,
    token: Optional[str] = None,
) -> Dict[str, Any]:
    bt = token or get_bot_token()
    if not bt:
        return {"ok": False, "description": "No bot token"}

    boundary = "----AntiUniTestBoundary" + secrets.token_hex(8)
    parts: List[bytes] = []

    def add_field(name: str, val: str) -> None:
        parts.append(f"--{boundary}\r\n".encode())
        parts.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        parts.append(val.encode("utf-8") + b"\r\n")

    add_field("chat_id", str(chat_id))
    add_field("caption", caption)
    add_field("parse_mode", "HTML")
    if reply_markup:
        add_field("reply_markup", json.dumps(reply_markup, ensure_ascii=False))

    parts.append(f"--{boundary}\r\n".encode())
    parts.append(b'Content-Disposition: form-data; name="photo"; filename="receipt.jpg"\r\n')
    parts.append(b"Content-Type: image/jpeg\r\n\r\n")
    parts.append(photo_bytes + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())

    body = b"".join(parts)
    url = f"https://api.telegram.org/bot{bt}/sendPhoto"
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        return {"ok": False, "description": str(exc)}


def _esc_html(s: str) -> str:
    return str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def notify_admins_new_receipt(request_id: int) -> None:
    """
    Sends the payment receipt screenshot + 1-tap Approve/Reject inline buttons
    to all linked Admin Telegram chats.
    """
    bt = get_bot_token()
    admin_ids = get_admin_chat_ids()
    if not bt or not admin_ids:
        return

    db = get_db()
    try:
        req = db.fetchone(
            """
            SELECT pr.id, pr.amount_uzs, pr.promo_code, pr.sender_note, pr.receipt_data_url, u.full_name, u.phone
            FROM payment_requests pr
            JOIN users u ON u.id = pr.user_id
            WHERE pr.id = ?
            """,
            (request_id,),
        )
    finally:
        db.close()

    if not req:
        return

    data_url = req["receipt_data_url"] or ""
    if "," in data_url:
        b64_part = data_url.split(",", 1)[1]
    else:
        b64_part = data_url

    try:
        raw_bytes = base64.b64decode(b64_part)
        img_bytes, _, _, _ = optimize_image_bytes(raw_bytes, max_dim=1100, quality=80)
    except Exception:
        img_bytes = b""

    promo_line = f"🎟 <b>Promo-kod:</b> <code>{_esc_html(req['promo_code'])}</code>\n" if req.get("promo_code") else ""
    caption = (
        f"🆕 <b>Yangi to'lov cheki (#{req['id']})</b>\n\n"
        f"👤 <b>Talaba:</b> {_esc_html(req['full_name'])}\n"
        f"📞 <b>Telefon:</b> <code>{_esc_html(req['phone'])}</code>\n"
        f"💰 <b>Summa:</b> {int(req['amount_uzs']):,} so'm\n"
        f"{promo_line}"
        f"📝 <b>Izoh:</b> {_esc_html(req['sender_note'] or '—')}\n\n"
        f"Chekni tekshirib, pastdagi tugmani bosing:"
    )
    markup = {
        "inline_keyboard": [
            [
                {"text": "✅ Tasdiqlash (Premium yoqish)", "callback_data": f"pay_ok:{req['id']}"},
                {"text": "❌ Rad etish", "callback_data": f"pay_no:{req['id']}"},
            ]
        ]
    }

    for cid in admin_ids:
        if img_bytes:
            tg_send_photo_bytes(cid, img_bytes, caption, reply_markup=markup, token=bt)
        else:
            tg_api_json(
                "sendMessage",
                {"chat_id": cid, "text": caption, "parse_mode": "HTML", "reply_markup": markup},
                token=bt,
            )


def handle_telegram_webhook(update: Dict[str, Any], site_url: str = "https://antiunitest.vercel.app") -> Dict[str, Any]:
    bt = get_bot_token()
    if not bt:
        return {"ok": True}

    # 1. Handle Inline Button Callback (Approve / Reject receipt)
    cb = update.get("callback_query")
    if cb:
        cb_id = cb.get("id")
        data = str(cb.get("data") or "")
        msg = cb.get("message") or {}
        chat_id = str((msg.get("chat") or {}).get("id") or "")
        msg_id = msg.get("message_id")

        if chat_id not in get_admin_chat_ids():
            tg_api_json("answerCallbackQuery", {"callback_query_id": cb_id, "text": "Faqat Admin tasdiqlay oladi!", "show_alert": True}, token=bt)
            return {"ok": True}

        if data.startswith("pay_ok:") or data.startswith("pay_no:"):
            act_code, req_id_str = data.split(":", 1)
            if req_id_str.isdigit():
                req_id = int(req_id_str)
                action = "approve" if act_code == "pay_ok" else "reject"
                ok, res_msg = review_payment_receipt(req_id, action)

                tg_api_json(
                    "answerCallbackQuery",
                    {"callback_query_id": cb_id, "text": res_msg, "show_alert": False},
                    token=bt,
                )

                old_caption = msg.get("caption") or msg.get("text") or ""
                status_line = (
                    "\n\n✅ <b>TASDIQLANDI — Talabaga Premium yoqildi!</b>"
                    if action == "approve"
                    else "\n\n❌ <b>RAD ETILDI</b>"
                )
                if msg.get("photo"):
                    tg_api_json(
                        "editMessageCaption",
                        {
                            "chat_id": chat_id,
                            "message_id": msg_id,
                            "caption": _esc_html(old_caption) + status_line,
                            "parse_mode": "HTML",
                            "reply_markup": {"inline_keyboard": []},
                        },
                        token=bt,
                    )
                else:
                    tg_api_json(
                        "editMessageText",
                        {
                            "chat_id": chat_id,
                            "message_id": msg_id,
                            "text": _esc_html(old_caption) + status_line,
                            "parse_mode": "HTML",
                            "reply_markup": {"inline_keyboard": []},
                        },
                        token=bt,
                    )
        return {"ok": True}

    # 2. Handle Text Commands
    message = update.get("message") or {}
    text = str(message.get("text") or "").strip()
    chat_id = str((message.get("chat") or {}).get("id") or "")
    first_name = (message.get("from") or {}).get("first_name") or "Foydalanuvchi"

    if not text or not chat_id:
        return {"ok": True}

    admin_ids = get_admin_chat_ids()
    is_admin_chat = chat_id in admin_ids

    if text.startswith("/admin"):
        parts = text.split(maxsplit=1)
        provided_pass = parts[1].strip() if len(parts) > 1 else ""
        if is_admin_chat and not provided_pass:
            tg_api_json(
                "sendMessage",
                {
                    "chat_id": chat_id,
                    "text": (
                        f"🛡 Siz allaqachon Admin sifatida ulangansiz! (Chat ID: <code>{chat_id}</code>)\n\n"
                        "Buyruqlar:\n"
                        "• /stat — Platforma statistikasi va tushum\n"
                        "• /pending — Kutilayotgan to'lov cheklarini ko'rish\n"
                        "• /promo KOD 5 — Yangi promo-kod yaratish"
                    ),
                    "parse_mode": "HTML",
                },
                token=bt,
            )
            return {"ok": True}

        if not provided_pass:
            tg_api_json(
                "sendMessage",
                {
                    "chat_id": chat_id,
                    "text": "🔐 Admin sifatida ulanish uchun parolni yozing:\n<code>/admin admin123</code>",
                    "parse_mode": "HTML",
                },
                token=bt,
            )
            return {"ok": True}

        # Verify against admin user in DB
        db = get_db()
        try:
            adm_row = db.fetchone("SELECT password_hash FROM users WHERE is_admin = 1 ORDER BY id ASC LIMIT 1")
        finally:
            db.close()

        env_pass = os.environ.get("ADMIN_PASSWORD", "")
        valid = (adm_row and verify_password(provided_pass, adm_row["password_hash"])) or (
            env_pass and secrets.compare_digest(provided_pass, env_pass)
        )
        if not valid:
            tg_api_json("sendMessage", {"chat_id": chat_id, "text": "❌ Admin paroli noto'g'ri."}, token=bt)
            return {"ok": True}

        add_admin_chat_id(chat_id)
        tg_api_json(
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": (
                    f"✅ <b>Tabriklaymiz, {_esc_html(first_name)}!</b>\n"
                    f"Sizning Telegram hisobingiz (<code>{chat_id}</code>) <b>AntiUniTest Admini</b> sifatida ulandi!\n\n"
                    "📩 Endi saytdan yuborilgan barcha to'lov cheklari skrinshoti va <b>✅ Tasdiqlash / ❌ Rad etish</b> tugmalari to'g'ridan-to'g'ri shu yerga keladi.\n\n"
                    "Qo'shimcha buyruqlar:\n"
                    "📊 /stat — Jonli statistika va tushum\n"
                    "⏳ /pending — Kutilayotgan cheklarni chiqarish\n"
                    "🎟 /promo KOD 10 — Promo-kod yaratish"
                ),
                "parse_mode": "HTML",
            },
            token=bt,
        )
        db = get_db()
        try:
            waiting = db.fetchall("SELECT id FROM payment_requests WHERE status = 'pending' ORDER BY id ASC LIMIT 10")
        finally:
            db.close()
        for wr in waiting:
            notify_admins_new_receipt(int(wr["id"]))
        return {"ok": True}

    if text.startswith("/stat") and is_admin_chat:
        db = get_db()
        try:
            u_cnt = int(db.fetchone("SELECT COUNT(*) AS c FROM users")["c"])
            p_cnt = int(db.fetchone("SELECT COUNT(*) AS c FROM users WHERE is_paid = 1 AND is_admin = 0")["c"])
            d_cnt = int(db.fetchone("SELECT COUNT(*) AS c FROM decks")["c"])
            w_cnt = int(db.fetchone("SELECT COUNT(*) AS c FROM payment_requests WHERE status = 'pending'")["c"])
            rev = int(db.fetchone("SELECT COALESCE(SUM(amount_tiyin), 0) AS s FROM transactions WHERE state = 2 AND provider NOT LIKE 'promo%'")["s"]) // 100
        finally:
            db.close()

        tg_api_json(
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": (
                    "📊 <b>AntiUniTest — Jonli Statistika</b>\n\n"
                    f"👥 Foydalanuvchilar: <b>{u_cnt} ta</b>\n"
                    f"💎 Premium talabalar: <b>{p_cnt} ta</b>\n"
                    f"💰 Umumiy tushum: <b>{rev:,} so'm</b>\n"
                    f"⏳ Kutilayotgan cheklar: <b>{w_cnt} ta</b>\n"
                    f"📚 Yuklangan bazalar: <b>{d_cnt} ta</b>\n\n"
                    f"🌐 Sayt: {site_url}"
                ),
                "parse_mode": "HTML",
            },
            token=bt,
        )
        return {"ok": True}

    if text.startswith("/pending") and is_admin_chat:
        db = get_db()
        try:
            rows = db.fetchall("SELECT id FROM payment_requests WHERE status = 'pending' ORDER BY id ASC LIMIT 20")
        finally:
            db.close()
        if not rows:
            tg_api_json("sendMessage", {"chat_id": chat_id, "text": "✅ Hozircha tasdiqlanmagan cheklar yo'q!"}, token=bt)
        else:
            for r in rows:
                notify_admins_new_receipt(r["id"])
        return {"ok": True}

    if text.startswith("/promo") and is_admin_chat:
        parts = text.split()
        if len(parts) < 2:
            tg_api_json(
                "sendMessage",
                {
                    "chat_id": chat_id,
                    "text": "Namuna:\n• 50% chegirma (15 kishiga): <code>/promo START50 15 50</code>\n• 100% bepul VIP (1 kishiga): <code>/promo VIPKOD 1 100</code>",
                    "parse_mode": "HTML",
                },
                token=bt,
            )
            return {"ok": True}
        code = parts[1].strip().upper()
        uses = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 15
        pct = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 50
        pct = max(1, min(100, pct))
        with DB_LOCK:
            db = get_db()
            try:
                if pct < 100:
                    db.execute("UPDATE promo_codes SET is_featured = 0 WHERE is_featured = 1")
                db.execute(
                    """
                    INSERT INTO promo_codes (code, max_uses, used_count, discount_percent, is_featured, is_active, created_at)
                    VALUES (?, ?, 0, ?, ?, 1, ?)
                    """,
                    (code, max(1, uses), pct, 1 if pct < 100 else 0, int(time.time())),
                )
                db.commit()
                tg_api_json(
                    "sendMessage",
                    {
                        "chat_id": chat_id,
                        "text": f"🎟 Promo-kod yaratildi!\nKod: <code>{code}</code>\nChegirma: <b>{pct}%</b>\nLimit: <b>{uses} kishi</b>",
                        "parse_mode": "HTML",
                    },
                    token=bt,
                )
            except Exception:
                tg_api_json("sendMessage", {"chat_id": chat_id, "text": "⚠️ Bu kod allaqachon mavjud."}, token=bt)
            finally:
                db.close()
        return {"ok": True}

    # Default /start or student message
    cfg = get_settings(include_secrets=False)
    price = int(cfg.get("price_uzs") or 24990)
    feat = get_featured_promo(price)
    if feat and feat["remaining"] > 0:
        price_block = (
            f"🔥 <b>AKSIYA: Birinchi {feat['max_uses']} kishiga {feat['discount_percent']}% chegirma!</b>\n"
            f"💎 Narxi: <s>{price:,} so'm</s> → <b>{feat['final_price_uzs']:,} so'm</b>\n"
            f"🎟 Promo-kod: <code>{_esc_html(feat['code'])}</code> (Qoldi: <b>{feat['remaining']}/{feat['max_uses']} joy</b>)\n"
        )
    else:
        price_block = f"💎 Bir martalik to'liq kirish: <b>{price:,} so'm</b>\n"

    welcome = (
        f"👋 Salom, <b>{_esc_html(first_name)}</b>!\n\n"
        f"🎓 <b>{cfg.get('platform_name', 'AntiUniTest')}</b> — istalgan OTM test bazasini (.docx / .txt) mavzularga ajratib, "
        f"<b>Anki + AI yodlash logikasi + Imtihon simulyatori + 🏆 Reyting</b> orqali tez yodlash platformasi!\n\n"
        f"{price_block}\n"
        f"Pastdagi tugma orqali platformaga kiring:"
    )
    markup = {
        "inline_keyboard": [
            [{"text": "🚀 AntiUniTest Platformasini Ochish", "web_app": {"url": site_url}}],
            [{"text": "🌐 Brauzerda ochish", "url": site_url}],
        ]
    }
    tg_api_json("sendMessage", {"chat_id": chat_id, "text": welcome, "parse_mode": "HTML", "reply_markup": markup}, token=bt)
    return {"ok": True}


def verify_telegram_webapp_init_data(init_data: str) -> Optional[Dict[str, Any]]:
    """
    Validates Telegram Mini App `window.Telegram.WebApp.initData` via HMAC-SHA256
    so iPhone & Android Telegram users can sign in with 1 tap without typing passwords.
    """
    bt = get_bot_token()
    if not bt or not init_data:
        return None
    try:
        parsed = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
        received_hash = parsed.pop("hash", "")
        if not received_hash:
            return None
        auth_date = int(parsed.get("auth_date") or 0)
        if auth_date and abs(time.time() - auth_date) > 7 * 86400:
            return None
        data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
        secret_key = hmac.new(b"WebAppData", bt.encode("utf-8"), hashlib.sha256).digest()
        calc_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
        if not secrets.compare_digest(calc_hash, received_hash.lower()):
            return None
        user_raw = parsed.get("user")
        if not user_raw:
            return None
        user_obj = json.loads(user_raw)
        if not user_obj.get("id"):
            return None
        return user_obj
    except Exception:
        return None

