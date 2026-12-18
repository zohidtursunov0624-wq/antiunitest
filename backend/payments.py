import base64
import hashlib
import json
import secrets
import time
import urllib.parse
from typing import Any, Dict, Optional, Tuple

from database import DB_LOCK, get_db, get_featured_promo, get_settings, optimize_image_bytes, parse_data_url

PAYME_TIMEOUT_MS = 43_200_000  # 12 hours


def _now_ms() -> int:
    return int(time.time() * 1000)


def build_checkout_urls(user: Dict[str, Any], base_url: str) -> Dict[str, Any]:
    cfg = get_settings(include_secrets=False)
    price_uzs = int(cfg.get("price_uzs") or 24990)
    amount_tiyin = price_uzs * 100
    test_mode = cfg.get("payment_test_mode", "false").lower() == "true"

    user_id = str(user["id"])
    return_url = base_url.rstrip("/") + "/?paid=1"

    click_ready = bool(cfg.get("click_service_id") and cfg.get("click_merchant_id")) and not test_mode
    payme_ready = bool(cfg.get("payme_merchant_id")) and not test_mode

    click_url = ""
    payme_url = ""

    if click_ready:
        q = urllib.parse.urlencode(
            {
                "service_id": cfg["click_service_id"],
                "merchant_id": cfg["click_merchant_id"],
                "amount": f"{price_uzs:.2f}",
                "transaction_param": user_id,
                "return_url": return_url,
            }
        )
        click_url = f"https://my.click.uz/services/pay?{q}"
    elif test_mode:
        click_url = f"{base_url.rstrip('/')}/api/payments/sandbox-ui?provider=click&user_id={user_id}"

    if payme_ready:
        payme_params = f"m={cfg['payme_merchant_id']};ac.user_id={user_id};a={amount_tiyin};c={return_url}"
        b64 = base64.b64encode(payme_params.encode("utf-8")).decode("ascii")
        payme_url = f"https://checkout.paycom.uz/{b64}"
    elif test_mode:
        payme_url = f"{base_url.rstrip('/')}/api/payments/sandbox-ui?provider=payme&user_id={user_id}"

    db = get_db()
    try:
        latest_req = db.fetchone(
            "SELECT id, status, admin_note, created_at FROM payment_requests WHERE user_id = ? ORDER BY id DESC LIMIT 1",
            (user["id"],),
        )
    finally:
        db.close()

    return {
        "price_uzs": price_uzs,
        "card_number": cfg.get("card_number") or "9860 1201 1250 9787",
        "card_holder": cfg.get("card_holder") or "Zohidjon Tursunov",
        "support_telegram": cfg.get("support_telegram") or "",
        "click_enabled": bool(click_url),
        "payme_enabled": bool(payme_url),
        "click_url": click_url,
        "payme_url": payme_url,
        "latest_request": latest_req,
        "featured_promo": get_featured_promo(price_uzs),
    }


def submit_payment_receipt(
    user_id: int, receipt_data_url: str, sender_note: str, promo_code: str = ""
) -> Tuple[bool, str, Optional[int]]:
    if not receipt_data_url or not receipt_data_url.startswith("data:"):
        return False, "Iltimos, to'lov cheki rasmini (skrinshotini) tanlang.", None
    if len(receipt_data_url) > 8 * 1024 * 1024:
        return False, "Chek rasmi hajmi juda katta.", None

    try:
        raw_img, mime_hint = parse_data_url(receipt_data_url)
        opt_bytes, opt_mime, _, _ = optimize_image_bytes(raw_img, mime_hint=mime_hint, max_dim=1100, quality=80)
        receipt_data_url = f"data:{opt_mime};base64," + base64.b64encode(opt_bytes).decode("ascii")
    except Exception:
        return False, "Chek rasmini o'qib bo'lmadi. Iltimos, JPG yoki PNG skrinshot tanlang.", None

    cfg = get_settings(include_secrets=False)
    base_price_uzs = int(cfg.get("price_uzs") or 24990)
    final_price_uzs = base_price_uzs
    clean_promo = promo_code.strip().upper()
    now = int(time.time())

    with DB_LOCK:
        db = get_db()
        try:
            user = db.fetchone("SELECT id, is_paid FROM users WHERE id = ?", (user_id,))
            if not user:
                return False, "Foydalanuvchi topilmadi.", None
            if user["is_paid"]:
                return True, "Sizda Premium kirish allaqachon faol!", None

            pending = db.fetchone(
                "SELECT id, promo_code FROM payment_requests WHERE user_id = ? AND status = 'pending' ORDER BY id DESC LIMIT 1",
                (user_id,),
            )
            already_reserved_code = (pending["promo_code"] if pending and pending.get("promo_code") else "").upper()

            if clean_promo:
                promo = db.fetchone(
                    "SELECT * FROM promo_codes WHERE UPPER(code) = ? AND is_active = 1",
                    (clean_promo,),
                )
                if not promo:
                    return False, "Kiritilgan promo-kod topilmadi.", None
                if int(promo["used_count"]) >= int(promo["max_uses"]):
                    return False, f"Afsuski, '{clean_promo}' promo-kodi uchun ajratilgan {promo['max_uses']} ta joy to'ldi!", None
                pct = max(1, min(99, int(promo.get("discount_percent") or 50)))
                final_price_uzs = round(base_price_uzs * (100 - pct) / 100)

            if pending:
                req_id = int(pending["id"])
                db.execute(
                    "UPDATE payment_requests SET amount_uzs = ?, promo_code = ?, receipt_data_url = ?, sender_note = ?, created_at = ? WHERE id = ?",
                    (final_price_uzs, clean_promo or already_reserved_code, receipt_data_url, sender_note.strip()[:200], now, req_id),
                )
            else:
                req_id = db.insert_id(
                    """
                    INSERT INTO payment_requests (user_id, amount_uzs, promo_code, sender_note, receipt_data_url, status, created_at)
                    VALUES (?, ?, ?, ?, ?, 'pending', ?)
                    """,
                    (user_id, final_price_uzs, clean_promo, sender_note.strip()[:200], receipt_data_url, now),
                )
            db.commit()
            return True, "To'lov chekingiz adminga yuborildi! Tasdiqlanishi bilan Premium avtomatik yoqiladi.", req_id
        finally:
            db.close()


def review_payment_receipt(request_id: int, action: str, admin_note: str = "") -> Tuple[bool, str]:
    now = int(time.time())
    now_ms = _now_ms()
    with DB_LOCK:
        db = get_db()
        try:
            req = db.fetchone("SELECT * FROM payment_requests WHERE id = ?", (request_id,))
            if not req:
                return False, "So'rov topilmadi."

            if action == "approve":
                was_approved = req["status"] == "approved"
                db.execute(
                    "UPDATE payment_requests SET status = 'approved', admin_note = ?, reviewed_at = ? WHERE id = ?",
                    (admin_note.strip(), now, request_id),
                )
                db.execute(
                    "UPDATE users SET is_paid = 1, paid_at = ? WHERE id = ?",
                    (now, req["user_id"]),
                )
                if not was_approved:
                    if req.get("promo_code"):
                        db.execute(
                            "UPDATE promo_codes SET used_count = CASE WHEN used_count < max_uses THEN used_count + 1 ELSE used_count END WHERE UPPER(code) = ?",
                            (str(req["promo_code"]).upper(),),
                        )
                    db.execute(
                        """
                        INSERT INTO transactions (provider, external_id, user_id, amount_tiyin, state, create_time, perform_time, raw_json)
                        VALUES ('karta_otkazma', ?, ?, ?, 2, ?, ?, ?)
                        """,
                        (
                            f"receipt_{request_id}",
                            req["user_id"],
                            int(req["amount_uzs"]) * 100,
                            now_ms,
                            now_ms,
                            json.dumps(
                                {"request_id": request_id, "promo_code": req.get("promo_code", ""), "note": req["sender_note"]},
                                ensure_ascii=False,
                            ),
                        ),
                    )
                db.commit()
                return True, "To'lov tasdiqlandi va talabaga Premium yoqildi!"

            db.execute(
                "UPDATE payment_requests SET status = 'rejected', admin_note = ?, reviewed_at = ? WHERE id = ?",
                (admin_note.strip() or "Chek tasdiqlanmadi", now, request_id),
            )
            db.commit()
            return True, "To'lov cheki rad etildi."
        finally:
            db.close()


def handle_click_webhook(params: Dict[str, Any], expected_action: int) -> Dict[str, Any]:
    cfg = get_settings(include_secrets=True)
    secret_key = cfg.get("click_secret_key", "")
    price_uzs = int(cfg.get("price_uzs") or 24990)

    click_trans_id = str(params.get("click_trans_id", ""))
    service_id = str(params.get("service_id", ""))
    merchant_trans_id = str(params.get("merchant_trans_id", ""))
    merchant_prepare_id = str(params.get("merchant_prepare_id", ""))
    amount_str = str(params.get("amount", "0"))
    action_str = str(params.get("action", ""))
    sign_time = str(params.get("sign_time", ""))
    sign_string = str(params.get("sign_string", "")).lower()
    click_error = int(params.get("error", 0) or 0)

    if expected_action == 0:
        raw_sig = f"{click_trans_id}{service_id}{secret_key}{merchant_trans_id}{amount_str}{action_str}{sign_time}"
    else:
        raw_sig = f"{click_trans_id}{service_id}{secret_key}{merchant_trans_id}{merchant_prepare_id}{amount_str}{action_str}{sign_time}"

    if not secret_key:
        return {"error": -1, "error_note": "CLICK SECRET KEY NOT CONFIGURED!"}

    calc_sig = hashlib.md5(raw_sig.encode("utf-8")).hexdigest().lower()
    if not secrets.compare_digest(calc_sig, sign_string):
        return {"error": -1, "error_note": "SIGN CHECK FAILED!"}

    if str(expected_action) != action_str:
        return {"error": -3, "error_note": "Action not found"}

    try:
        amount_val = round(float(amount_str))
    except ValueError:
        return {"error": -2, "error_note": "Incorrect parameter amount"}

    if amount_val != price_uzs:
        return {"error": -2, "error_note": "Incorrect parameter amount"}

    with DB_LOCK:
        db = get_db()
        try:
            user = None
            if merchant_trans_id.isdigit():
                user = db.fetchone("SELECT id, is_paid FROM users WHERE id = ?", (int(merchant_trans_id),))
            if not user:
                user = db.fetchone("SELECT id, is_paid FROM users WHERE phone = ?", (merchant_trans_id,))
            if not user:
                return {"error": -5, "error_note": "User does not exist"}

            if expected_action == 0:
                if user["is_paid"]:
                    return {"error": -4, "error_note": "Already paid"}

                existing = db.fetchone(
                    "SELECT id, state FROM transactions WHERE provider = 'click' AND external_id = ?",
                    (click_trans_id,),
                )
                if existing:
                    if existing["state"] == 2:
                        return {"error": -4, "error_note": "Already paid"}
                    if existing["state"] < 0:
                        return {"error": -9, "error_note": "Transaction cancelled"}
                    prep_id = existing["id"]
                else:
                    prep_id = db.insert_id(
                        """
                        INSERT INTO transactions (provider, external_id, user_id, amount_tiyin, state, create_time, raw_json)
                        VALUES ('click', ?, ?, ?, 1, ?, ?)
                        """,
                        (click_trans_id, user["id"], price_uzs * 100, _now_ms(), json.dumps(params, ensure_ascii=False)),
                    )
                    db.commit()

                return {
                    "click_trans_id": click_trans_id,
                    "merchant_trans_id": merchant_trans_id,
                    "merchant_prepare_id": prep_id,
                    "error": 0,
                    "error_note": "Success",
                }

            if not merchant_prepare_id.isdigit():
                return {"error": -6, "error_note": "Transaction does not exist"}

            tx = db.fetchone(
                "SELECT id, user_id, state FROM transactions WHERE id = ? AND provider = 'click'",
                (int(merchant_prepare_id),),
            )
            if not tx:
                return {"error": -6, "error_note": "Transaction does not exist"}
            if tx["state"] < 0:
                return {"error": -9, "error_note": "Transaction cancelled"}
            if tx["state"] == 2:
                return {"error": -4, "error_note": "Already paid"}

            if click_error < 0:
                db.execute(
                    "UPDATE transactions SET state = -1, cancel_time = ? WHERE id = ?",
                    (_now_ms(), tx["id"]),
                )
                db.commit()
                return {"error": -9, "error_note": "Transaction cancelled"}

            now_ms = _now_ms()
            db.execute("UPDATE transactions SET state = 2, perform_time = ? WHERE id = ?", (now_ms, tx["id"]))
            db.execute("UPDATE users SET is_paid = 1, paid_at = ? WHERE id = ?", (int(time.time()), tx["user_id"]))
            db.commit()
            return {
                "click_trans_id": click_trans_id,
                "merchant_trans_id": merchant_trans_id,
                "merchant_confirm_id": tx["id"],
                "error": 0,
                "error_note": "Success",
            }
        finally:
            db.close()


def _payme_err(req_id: Any, code: int, msg_uz: str, msg_ru: str, msg_en: str, data: str = "") -> Dict[str, Any]:
    err_obj: Dict[str, Any] = {"code": code, "message": {"uz": msg_uz, "ru": msg_ru, "en": msg_en}}
    if data:
        err_obj["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err_obj}


def handle_payme_rpc(auth_header: str, body: Dict[str, Any]) -> Dict[str, Any]:
    req_id = body.get("id")
    cfg = get_settings(include_secrets=True)
    secret_key = cfg.get("payme_secret_key", "")

    if not secret_key:
        return _payme_err(req_id, -32504, "Payme sozlanmagan", "Payme не настроен", "Payme secret key not configured")
    if not auth_header.startswith("Basic "):
        return _payme_err(req_id, -32504, "Ruxsat yo'q", "Недостаточно привилегий", "Insufficient privilege")
    try:
        decoded = base64.b64decode(auth_header[6:].strip()).decode("utf-8")
        _, provided_key = decoded.split(":", 1)
    except Exception:
        return _payme_err(req_id, -32504, "Ruxsat yo'q", "Недостаточно привилегий", "Insufficient privilege")
    if not secrets.compare_digest(provided_key, secret_key):
        return _payme_err(req_id, -32504, "Ruxsat yo'q", "Недостаточно привилегий", "Insufficient privilege")

    method = body.get("method", "")
    params = body.get("params") or {}
    expected_tiyin = int(cfg.get("price_uzs") or 24990) * 100

    with DB_LOCK:
        db = get_db()
        try:
            if method == "CheckPerformTransaction":
                user, err = _resolve_payme_account(db, req_id, params, expected_tiyin)
                if err:
                    return err
                return {"jsonrpc": "2.0", "id": req_id, "result": {"allow": True}}

            if method == "CreateTransaction":
                ext_id = str(params.get("id", ""))
                payme_time = int(params.get("time") or _now_ms())
                tx = db.fetchone("SELECT * FROM transactions WHERE provider = 'payme' AND external_id = ?", (ext_id,))

                if tx:
                    if tx["state"] != 1:
                        return _payme_err(req_id, -31008, "Amalni bajarib bo'lmaydi", "Невозможно выполнить операцию", "Unable to perform operation")
                    if _now_ms() - tx["create_time"] > PAYME_TIMEOUT_MS:
                        db.execute("UPDATE transactions SET state = -1, cancel_time = ?, reason = 4 WHERE id = ?", (_now_ms(), tx["id"]))
                        db.commit()
                        return _payme_err(req_id, -31008, "Vaqt tugadi", "Тайм-аут транзакции", "Transaction timeout")
                    return {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {"create_time": tx["create_time"], "transaction": str(tx["id"]), "state": tx["state"]},
                    }

                user, err = _resolve_payme_account(db, req_id, params, expected_tiyin)
                if err:
                    return err

                other_pending = db.fetchone(
                    "SELECT id FROM transactions WHERE provider = 'payme' AND user_id = ? AND state = 1",
                    (user["id"],),
                )
                if other_pending:
                    return _payme_err(req_id, -31050, "Kutilayotgan to'lov mavjud", "В ожидании оплаты", "Pending transaction exists", "user_id")

                tx_id = db.insert_id(
                    """
                    INSERT INTO transactions (provider, external_id, user_id, amount_tiyin, state, create_time, raw_json)
                    VALUES ('payme', ?, ?, ?, 1, ?, ?)
                    """,
                    (ext_id, user["id"], expected_tiyin, payme_time, json.dumps(params, ensure_ascii=False)),
                )
                db.commit()
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"create_time": payme_time, "transaction": str(tx_id), "state": 1},
                }

            if method == "PerformTransaction":
                ext_id = str(params.get("id", ""))
                tx = db.fetchone("SELECT * FROM transactions WHERE provider = 'payme' AND external_id = ?", (ext_id,))
                if not tx:
                    return _payme_err(req_id, -31003, "Tranzaksiya topilmadi", "Транзакция не найдена", "Transaction not found")

                if tx["state"] == 1:
                    if _now_ms() - tx["create_time"] > PAYME_TIMEOUT_MS:
                        db.execute("UPDATE transactions SET state = -1, cancel_time = ?, reason = 4 WHERE id = ?", (_now_ms(), tx["id"]))
                        db.commit()
                        return _payme_err(req_id, -31008, "Vaqt tugadi", "Тайм-аут", "Timeout")

                    perf_time = _now_ms()
                    db.execute("UPDATE transactions SET state = 2, perform_time = ? WHERE id = ?", (perf_time, tx["id"]))
                    db.execute("UPDATE users SET is_paid = 1, paid_at = ? WHERE id = ?", (int(time.time()), tx["user_id"]))
                    db.commit()
                    return {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {"transaction": str(tx["id"]), "perform_time": perf_time, "state": 2},
                    }
                if tx["state"] == 2:
                    return {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {"transaction": str(tx["id"]), "perform_time": tx["perform_time"], "state": 2},
                    }
                return _payme_err(req_id, -31008, "Amalni bajarib bo'lmaydi", "Невозможно выполнить", "Unable to perform")

            if method == "CancelTransaction":
                ext_id = str(params.get("id", ""))
                reason = int(params.get("reason") or 1)
                tx = db.fetchone("SELECT * FROM transactions WHERE provider = 'payme' AND external_id = ?", (ext_id,))
                if not tx:
                    return _payme_err(req_id, -31003, "Tranzaksiya topilmadi", "Транзакция не найдена", "Transaction not found")
                if tx["state"] in (-1, -2):
                    return {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {"transaction": str(tx["id"]), "cancel_time": tx["cancel_time"], "state": tx["state"]},
                    }

                new_state = -1 if tx["state"] == 1 else -2
                canc_time = _now_ms()
                db.execute("UPDATE transactions SET state = ?, cancel_time = ?, reason = ? WHERE id = ?", (new_state, canc_time, reason, tx["id"]))
                if new_state == -2:
                    db.execute("UPDATE users SET is_paid = 0, paid_at = NULL WHERE id = ? AND is_admin = 0", (tx["user_id"],))
                db.commit()
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"transaction": str(tx["id"]), "cancel_time": canc_time, "state": new_state},
                }

            if method == "CheckTransaction":
                ext_id = str(params.get("id", ""))
                tx = db.fetchone("SELECT * FROM transactions WHERE provider = 'payme' AND external_id = ?", (ext_id,))
                if not tx:
                    return _payme_err(req_id, -31003, "Tranzaksiya topilmadi", "Транзакция не найдена", "Transaction not found")
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "create_time": tx["create_time"],
                        "perform_time": tx["perform_time"],
                        "cancel_time": tx["cancel_time"],
                        "transaction": str(tx["id"]),
                        "state": tx["state"],
                        "reason": tx["reason"],
                    },
                }

            if method == "GetStatement":
                t_from = int(params.get("from") or 0)
                t_to = int(params.get("to") or _now_ms())
                rows = db.fetchall(
                    "SELECT * FROM transactions WHERE provider = 'payme' AND create_time >= ? AND create_time <= ? ORDER BY create_time ASC",
                    (t_from, t_to),
                )
                tx_list = [
                    {
                        "id": r["external_id"],
                        "time": r["create_time"],
                        "amount": r["amount_tiyin"],
                        "account": {"user_id": str(r["user_id"])},
                        "create_time": r["create_time"],
                        "perform_time": r["perform_time"],
                        "cancel_time": r["cancel_time"],
                        "transaction": str(r["id"]),
                        "state": r["state"],
                        "reason": r["reason"],
                    }
                    for r in rows
                ]
                return {"jsonrpc": "2.0", "id": req_id, "result": {"transactions": tx_list}}

            return _payme_err(req_id, -32601, "Metod topilmadi", "Метод не найден", "Method not found")
        finally:
            db.close()


def _resolve_payme_account(
    db: Any, req_id: Any, params: Dict[str, Any], expected_tiyin: int
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    amount = int(params.get("amount") or 0)
    if amount != expected_tiyin:
        return None, _payme_err(req_id, -31001, "Summa noto'g'ri", "Неверная сумма", "Incorrect amount")

    acc = params.get("account") or {}
    uid_raw = str(acc.get("user_id") or acc.get("phone") or "").strip()
    if not uid_raw:
        return None, _payme_err(req_id, -31050, "Foydalanuvchi topilmadi", "Пользователь не найден", "User not found", "user_id")

    user = None
    if uid_raw.isdigit():
        user = db.fetchone("SELECT id, is_paid FROM users WHERE id = ?", (int(uid_raw),))
    if not user:
        user = db.fetchone("SELECT id, is_paid FROM users WHERE phone = ?", (uid_raw,))
    if not user:
        return None, _payme_err(req_id, -31050, "Foydalanuvchi topilmadi", "Пользователь не найден", "User not found", "user_id")
    if user["is_paid"]:
        return None, _payme_err(req_id, -31050, "Allaqachon to'langan", "Уже оплачено", "Already paid", "user_id")
    return user, None


def complete_sandbox_payment(user_id: int, provider: str = "sandbox") -> bool:
    cfg = get_settings(include_secrets=False)
    if cfg.get("payment_test_mode", "true").lower() != "true":
        return False

    price_uzs = int(cfg.get("price_uzs") or 24990)
    now_ms = _now_ms()
    with DB_LOCK:
        db = get_db()
        try:
            user = db.fetchone("SELECT id FROM users WHERE id = ?", (user_id,))
            if not user:
                return False
            db.execute(
                """
                INSERT INTO transactions (provider, external_id, user_id, amount_tiyin, state, create_time, perform_time, raw_json)
                VALUES (?, ?, ?, ?, 2, ?, ?, '{"sandbox": true}')
                """,
                (f"sandbox_{provider}", f"test_{secrets.token_hex(5)}", user_id, price_uzs * 100, now_ms, now_ms),
            )
            db.execute("UPDATE users SET is_paid = 1, paid_at = ? WHERE id = ?", (int(time.time()), user_id))
            db.commit()
            return True
        finally:
            db.close()


def redeem_promo_code(user_id: int, code: str) -> Dict[str, Any]:
    clean = code.strip().upper()
    if not clean:
        return {"ok": False, "message": "Promo-kodni kiriting."}

    cfg = get_settings(include_secrets=False)
    base_price_uzs = int(cfg.get("price_uzs") or 24990)
    now = int(time.time())
    now_ms = _now_ms()

    with DB_LOCK:
        db = get_db()
        try:
            user = db.fetchone("SELECT id, is_paid FROM users WHERE id = ?", (user_id,))
            if not user:
                return {"ok": False, "message": "Foydalanuvchi topilmadi."}
            if user["is_paid"]:
                return {"ok": True, "type": "free", "message": "Sizda to'liq kirish allaqachon faol!"}

            promo = db.fetchone(
                "SELECT * FROM promo_codes WHERE UPPER(code) = ? AND is_active = 1",
                (clean,),
            )
            if not promo:
                return {"ok": False, "message": "Bunday promo-kod topilmadi yoki muddati tugagan."}
            if int(promo["used_count"]) >= int(promo["max_uses"]):
                return {"ok": False, "message": f"Afsuski, bu promo-kod uchun ajratilgan {promo['max_uses']} ta joy to'ldi!"}

            pct = max(1, min(100, int(promo.get("discount_percent") or 100)))
            if pct >= 100:
                db.execute("UPDATE promo_codes SET used_count = used_count + 1 WHERE id = ?", (promo["id"],))
                db.execute("UPDATE users SET is_paid = 1, paid_at = ? WHERE id = ?", (now, user_id))
                db.execute(
                    """
                    INSERT INTO transactions (provider, external_id, user_id, amount_tiyin, state, create_time, perform_time, raw_json)
                    VALUES ('promo', ?, ?, 0, 2, ?, ?, ?)
                    """,
                    (clean, user_id, now_ms, now_ms, json.dumps({"promo_code": clean})),
                )
                db.commit()
                return {"ok": True, "type": "free", "message": "🎉 Tabriklaymiz! 100% Promo-kod bilan Premium faollashtirildi!"}

            final_price = round(base_price_uzs * (100 - pct) / 100)
            rem = max(0, int(promo["max_uses"]) - int(promo["used_count"]))
            return {
                "ok": True,
                "type": "discount",
                "code": promo["code"],
                "discount_percent": pct,
                "original_price_uzs": base_price_uzs,
                "final_price_uzs": final_price,
                "remaining": rem,
                "max_uses": int(promo["max_uses"]),
                "message": f"🔥 {pct}% chegirma qo'llandi! Endi kartaga {final_price:,} so'm o'tkazib chek yuklang (Qoldi: {rem}/{promo['max_uses']} joy)",
            }
        finally:
            db.close()

