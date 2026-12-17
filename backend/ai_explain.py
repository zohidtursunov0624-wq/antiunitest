import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional

from database import DB_LOCK, get_db

MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
_rr_lock = threading.Lock()
_rr_index = 0


def get_keys() -> List[str]:
    raw = os.environ.get("GEMINI_API_KEYS", "") or os.environ.get("GEMINI_API_KEY", "")
    return [k.strip() for k in re.split(r"[,\s]+", raw) if k.strip()]


def _next_start(n: int) -> int:
    global _rr_index
    with _rr_lock:
        _rr_index = (_rr_index + 1) % max(1, n)
        return _rr_index


def call_gemini(prompt: str, timeout: int = 40) -> str:
    """Calls Gemini rotating across all API keys; on 429/5xx/auth errors switches to the next key."""
    keys = get_keys()
    if not keys:
        raise RuntimeError("GEMINI_API_KEYS sozlanmagan")

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.35,
            "responseMimeType": "application/json",
            "responseSchema": {
                "type": "OBJECT",
                "properties": {
                    "why": {"type": "STRING"},
                    "mnemonic": {"type": "STRING"},
                    "wrong": {"type": "ARRAY", "items": {"type": "STRING"}},
                },
                "required": ["why", "mnemonic", "wrong"],
            },
            "thinkingConfig": {"thinkingBudget": 0},
        },
    }
    data = json.dumps(payload).encode("utf-8")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"

    start = _next_start(len(keys))
    last_err = "noma'lum xato"
    for attempt in range(len(keys) * 3):
        key = keys[(start + attempt) % len(keys)]
        req = urllib.request.Request(
            url,
            data=data,
            headers={"Content-Type": "application/json", "x-goog-api-key": key},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                d = json.loads(resp.read().decode("utf-8"))
            return d["candidates"][0]["content"]["parts"][0]["text"]
        except urllib.error.HTTPError as he:
            last_err = f"HTTP {he.code}"
            if he.code in (429, 500, 502, 503, 504, 401, 403):
                time.sleep(1.0 if attempt < len(keys) else 2.2)
                continue
            raise RuntimeError(last_err)
        except Exception as exc:
            last_err = str(exc)
            time.sleep(0.5)
    raise RuntimeError(f"Barcha key'lar band yoki xato: {last_err}")


def _build_prompt(q: str, correct: List[str], wrong: List[str]) -> str:
    return (
        "Sen tibbiyot universiteti o'qituvchisan. Talaba test savolini OSON YODLASHI uchun "
        "qisqa va aniq o'zbek tilida tushuntirish yoz.\n"
        "MUHIM: Quyidagi to'g'ri javoblar ro'yxati tayyor va to'g'ri deb hisoblanadi. "
        "Ularni o'zgartirma va shubha qilma. Vazifang faqat nega aynan shular to'g'ri ekanini tushuntirish.\n\n"
        f"Savol: {q}\n"
        f"To'g'ri javob(lar): {' | '.join(correct)}\n"
        f"Noto'g'ri variantlar: {' | '.join(wrong)}\n\n"
        "Faqat shu JSON formatida javob ber:\n"
        '{"why": "nega to\'g\'ri (1-2 gap)", '
        '"mnemonic": "eslab qolish usuli: qisqa o\'xshatish, qisqartma yoki assotsiatsiya (1-2 gap)", '
        '"wrong": ["noto\'g\'ri variant — nega mos emas (bitta qisqa gap)", "..."]}'
    )


def _parse(text: str) -> Dict[str, Any]:
    t = text.strip()
    t = re.sub(r"^```(?:json)?|```$", "", t, flags=re.MULTILINE).strip()
    obj = json.loads(t)
    why = str(obj.get("why") or "").strip()
    mnemonic = str(obj.get("mnemonic") or "").strip()
    wrong = obj.get("wrong") or []
    if not isinstance(wrong, list):
        wrong = [str(wrong)]
    wrong = [str(x).strip() for x in wrong if str(x).strip()][:8]
    if not why:
        raise ValueError("bo'sh tushuntirish")
    return {"why": why, "mnemonic": mnemonic, "wrong": wrong}


def generate_for_card(card_id: int, force: bool = False) -> Optional[Dict[str, Any]]:
    db = get_db()
    try:
        row = db.fetchone(
            "SELECT id, question, correct_json, wrong_json, explain_json FROM cards WHERE id = ?",
            (card_id,),
        )
    finally:
        db.close()
    if not row:
        return None
    if row.get("explain_json") and not force:
        try:
            return json.loads(row["explain_json"])
        except Exception:
            pass

    correct = json.loads(row["correct_json"])
    wrong = json.loads(row["wrong_json"])
    text = call_gemini(_build_prompt(row["question"], correct, wrong))
    result = _parse(text)

    with DB_LOCK:
        db = get_db()
        try:
            db.execute(
                "UPDATE cards SET explain_json = ? WHERE id = ?",
                (json.dumps(result, ensure_ascii=False), card_id),
            )
            db.commit()
        finally:
            db.close()
    return result


def batch_generate(deck_id: int, per_call: int = 3) -> Dict[str, Any]:
    """Generates explanations for up to `per_call` missing cards in parallel; returns remaining count."""
    db = get_db()
    try:
        rows = db.fetchall(
            "SELECT id FROM cards WHERE deck_id = ? AND (explain_json IS NULL OR explain_json = '') ORDER BY position ASC LIMIT ?",
            (deck_id, per_call),
        )
    finally:
        db.close()

    done, failed = 0, 0
    last_error = ""

    def work(cid: int) -> bool:
        nonlocal last_error
        try:
            generate_for_card(cid)
            return True
        except Exception as exc:
            last_error = str(exc)
            return False

    if rows:
        with ThreadPoolExecutor(max_workers=max(1, min(len(get_keys()), len(rows)))) as ex:
            for ok in ex.map(work, [r["id"] for r in rows]):
                if ok:
                    done += 1
                else:
                    failed += 1

    db = get_db()
    try:
        rem = db.fetchone(
            "SELECT COUNT(*) AS c FROM cards WHERE deck_id = ? AND (explain_json IS NULL OR explain_json = '')",
            (deck_id,),
        )
        total = db.fetchone("SELECT COUNT(*) AS c FROM cards WHERE deck_id = ?", (deck_id,))
    finally:
        db.close()
    return {
        "done": done,
        "failed": failed,
        "remaining": int(rem["c"]),
        "total": int(total["c"]),
        "error": last_error,
    }
