import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional

from database import DB_LOCK, MEDIA_URL_RE, get_db, get_media_file

MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
_rr_lock = threading.Lock()
_rr_index = 0

EXPLAIN_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "why": {"type": "STRING"},
        "mnemonic": {"type": "STRING"},
        "visual_tip": {"type": "STRING"},
        "wrong": {"type": "ARRAY", "items": {"type": "STRING"}},
    },
    "required": ["why", "mnemonic", "visual_tip", "wrong"],
}

VISION_CARDS_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "cards": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "q": {"type": "STRING"},
                    "c": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "w": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "why": {"type": "STRING"},
                    "mnemonic": {"type": "STRING"},
                    "visual_tip": {"type": "STRING"},
                    "attach_image": {"type": "BOOLEAN"},
                },
                "required": ["q", "c", "w", "why", "mnemonic", "visual_tip", "attach_image"],
            },
        }
    },
    "required": ["cards"],
}


def get_keys() -> List[str]:
    raw = os.environ.get("GEMINI_API_KEYS", "") or os.environ.get("GEMINI_API_KEY", "")
    return [k.strip() for k in re.split(r"[,\s]+", raw) if k.strip()]


def _next_start(n: int) -> int:
    global _rr_index
    with _rr_lock:
        _rr_index = (_rr_index + 1) % max(1, n)
        return _rr_index


def call_gemini(
    prompt: str,
    timeout: int = 42,
    image_part: Optional[Dict[str, str]] = None,
    response_schema: Optional[Dict[str, Any]] = None,
) -> str:
    """Calls Gemini (text or multimodal Vision) rotating across all API keys."""
    keys = get_keys()
    if not keys:
        raise RuntimeError("GEMINI_API_KEYS sozlanmagan")

    parts: List[Dict[str, Any]] = []
    if image_part and image_part.get("data_b64"):
        parts.append(
            {
                "inlineData": {
                    "mimeType": image_part.get("mime_type") or "image/jpeg",
                    "data": image_part["data_b64"],
                }
            }
        )
    parts.append({"text": prompt})

    payload = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "temperature": 0.3,
            "responseMimeType": "application/json",
            "responseSchema": response_schema or EXPLAIN_SCHEMA,
            "thinkingConfig": {"thinkingBudget": 0},
        },
    }
    data = json.dumps(payload).encode("utf-8")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"

    start = _next_start(len(keys))
    last_err = "noma'lum xato"
    max_attempts = min(8, max(2, len(keys) * 2))
    for attempt in range(max_attempts):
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
                time.sleep(0.8 if attempt < len(keys) else 1.6)
                continue
            raise RuntimeError(last_err)
        except Exception as exc:
            last_err = str(exc)
            time.sleep(0.4)
    raise RuntimeError(f"Barcha key'lar band yoki xato: {last_err}")


def _clean_img_tokens(text: str) -> str:
    return re.sub(r"\[img:/api/media/\d+\]", "[Rasm]", str(text or "")).strip()


def _build_prompt(q: str, correct: List[str], wrong: List[str], has_image: bool = False) -> str:
    visual_rule = (
        "Savolga RASM biriktirilgan! Rasmni diqqat bilan tahlil qilib, `visual_tip` maydonida talaba imtihonda "
        "shu rasmni ko'rgan zahoti 2 soniyada tanib olishi uchun AYNAN qaysi vizual belgiga (shakli, rangi, "
        "joylashuvi, chizig'i yoki xarakterli nuqtasiga) qarashi kerakligini aniq yoz.\n"
        if has_image
        else "`visual_tip` maydonini bo'sh satr (\"\") qoldir.\n"
    )
    return (
        "Sen tajribali universitet (OTM va tibbiyot) ustozisan. Talaba test savolini OSON VA TEZ YODLASHI uchun "
        "qisqa, aniq va esda qolarli o'zbek tilida tushuntirish yoz.\n"
        "MUHIM: Quyidagi to'g'ri javoblar ro'yxati tayyor va tasdiqlangan deb hisoblanadi. "
        "Ularni o'zgartirma. Vazifang — nega aynan shular to'g'ri ekanini va qanday oson eslab qolishni tushuntirish.\n"
        f"{visual_rule}\n"
        f"Savol: {_clean_img_tokens(q)}\n"
        f"To'g'ri javob(lar): {' | '.join(_clean_img_tokens(x) for x in correct)}\n"
        f"Noto'g'ri variantlar: {' | '.join(_clean_img_tokens(x) for x in wrong)}\n\n"
        "Faqat JSON formatida javob ber:\n"
        '{"why": "nega to\'g\'ri (1-2 qisqa gap)", '
        '"mnemonic": "eslab qolish usuli: assotsiatsiya, so\'z o\'yini yoki qisqartma (1-2 gap)", '
        '"visual_tip": "rasmli savol bo\'lsa: rasmdagi asosiy ko\'zga tashlanadigan belgi (aks holda bo\'sh)", '
        '"wrong": ["noto\'g\'ri variant — nega xato (1 qisqa gap)"]}'
    )


def _parse(text: str) -> Dict[str, Any]:
    t = text.strip()
    t = re.sub(r"^```(?:json)?|```$", "", t, flags=re.MULTILINE).strip()
    obj = json.loads(t)
    why = str(obj.get("why") or "").strip()
    mnemonic = str(obj.get("mnemonic") or "").strip()
    visual_tip = str(obj.get("visual_tip") or "").strip()
    wrong = obj.get("wrong") or []
    if not isinstance(wrong, list):
        wrong = [str(wrong)]
    wrong = [str(x).strip() for x in wrong if str(x).strip()][:8]
    if not why:
        raise ValueError("bo'sh tushuntirish")
    out: Dict[str, Any] = {"why": why, "mnemonic": mnemonic, "wrong": wrong}
    if visual_tip:
        out["visual_tip"] = visual_tip
    return out


def _resolve_card_image_part(row: Dict[str, Any]) -> Optional[Dict[str, str]]:
    candidates = [str(row.get("image_url") or ""), str(row.get("question") or ""), str(row.get("correct_json") or "")]
    for cand in candidates:
        m = MEDIA_URL_RE.search(cand)
        if m:
            media = get_media_file(int(m.group(1)))
            if media and media.get("data_b64"):
                return {"mime_type": media.get("mime_type") or "image/jpeg", "data_b64": media["data_b64"]}
    return None


def generate_for_card(card_id: int, force: bool = False) -> Optional[Dict[str, Any]]:
    db = get_db()
    try:
        row = db.fetchone(
            "SELECT id, question, correct_json, wrong_json, image_url, explain_json FROM cards WHERE id = ?",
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
    img_part = _resolve_card_image_part(row)
    text = call_gemini(
        _build_prompt(row["question"], correct, wrong, has_image=bool(img_part)),
        image_part=img_part,
    )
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


def extract_cards_from_image(
    data_b64: str,
    mime_type: str,
    media_url: str,
    user_hint: str = "",
    mode: str = "auto",
) -> List[Dict[str, Any]]:
    """
    Gemini Vision Image-to-Test engine:
    - 'visual': treats the uploaded image itself as the visual test object (anatomy, ECG, X-ray, slide, chart, map)
      and creates a high-yield visual MCQ card with `img = media_url` + visual recognition tip & mnemonic.
    - 'ocr': extracts all visible test questions/options from a test screenshot or page photo.
    - 'auto': automatically detects whether the photo is a test screenshot (1..N questions) or a study diagram/image!
    """
    hint_line = f"\nFoydalanuvchi izohi / mavzu: {user_hint.strip()}\n" if user_hint.strip() else ""
    if mode == "visual":
        mode_instr = (
            "Ushbu rasmning O'ZI imtihon obyekti (anatomiya, gistologiya, EKG, rentgen, dermatologiya, sxema, jadval yoki belgi). "
            "Shu rasm bo'yicha 1 ta (agar rasmda bir nechta alohida muhim qism so'ralgan bo'lsa 1-3 ta) imtihon darajasidagi "
            "rasmli test savolini tuz (`attach_image`: true bo'lsin). Agar foydalanuvchi izohida to'g'ri javob yozilgan bo'lsa, aynan o'shani to'g'ri javob (`c`) qilib ol va 3 ta ishonchli chalg'ituvchi (`w`) variant qo'sh."
        )
    elif mode == "ocr":
        mode_instr = (
            "Ushbu rasmda test savollari skrinshoti yoki kitob/ekran sahifasi bor. Rasmdagi BARCHA test savollarini va variantlarini "
            "xatosiz o'qib ajrat. Agar rasmda to'g'ri javob belgilangan bo'lsa (+, qalin, rangli, belgi), aynan o'shani `c` ga yoz; "
            "agar belgilanmagan bo'lsa, ilmiy jihatdan eng aniq to'g'ri javobni `c` ga va qolgan variantlarni `w` ga ajrat. "
            "Agar savolda rasm/sxema/grafikka havola bo'lsa `attach_image`: true qil, oddiy matnli skrinshot bo'lsa `attach_image`: false qil."
        )
    else:
        mode_instr = (
            "Rasmni tahlil qil:\n"
            "1) Agar bu tayyor test savollari skrinshoti / varog'i bo'lsa — barcha savol va variantlarni ajrat (belgilangan to'g'ri javobni `c` ga ol, belgilanmagan bo'lsa o'zing aniq top). Savol rasmning o'ziga bog'liq bo'lsagina `attach_image`: true qil.\n"
            "2) Agar bu o'quv rasmi / sxema / tibbiy tasvir / slayd / belgi bo'lsa — rasmni eslab qolish uchun ajoyib test savoli (`c` to'g'ri javob + 3 ta `w` chalg'ituvchi variant) tuz va `attach_image`: true qil."
        )

    prompt = (
        "Sen OTM va tibbiyot talabalari uchun rasmli testlarni tahlil qiluvchi va oson yodlatuvchi AI ustozsan.\n"
        f"{mode_instr}\n"
        f"{hint_line}\n"
        "Har bir savol uchun o'zbek tilida:\n"
        "- `q`: aniq savol matni\n"
        "- `c`: to'g'ri javob(lar) ro'yxati (kamida 1 ta)\n"
        "- `w`: noto'g'ri variantlar ro'yxati (kamida 3 ta)\n"
        "- `why`: nega to'g'ri (1-2 gap)\n"
        "- `mnemonic`: tez yodda saqlash assotsiatsiyasi (1 gap)\n"
        "- `visual_tip`: rasmga qarab 2 soniyada tanib olish siri (rasmdagi ko'rinish/belgi)\n"
        "- `attach_image`: savol ishlashda shu rasm ko'rinib turishi shartmi (true/false)"
    )

    raw = call_gemini(
        prompt,
        timeout=50,
        image_part={"mime_type": mime_type or "image/jpeg", "data_b64": data_b64},
        response_schema=VISION_CARDS_SCHEMA,
    )
    t = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.MULTILINE).strip()
    parsed = json.loads(t)
    items = parsed.get("cards") or []
    out_cards: List[Dict[str, Any]] = []

    for it in items:
        q = str(it.get("q") or "").strip()
        c_list = [str(x).strip() for x in (it.get("c") or []) if str(x).strip()]
        w_list = [str(x).strip() for x in (it.get("w") or []) if str(x).strip()]
        if not q or not c_list or not w_list:
            continue
        attach = bool(it.get("attach_image")) or (mode == "visual")
        explain_obj: Dict[str, Any] = {
            "why": str(it.get("why") or "").strip(),
            "mnemonic": str(it.get("mnemonic") or "").strip(),
            "wrong": [],
        }
        vtip = str(it.get("visual_tip") or "").strip()
        if vtip:
            explain_obj["visual_tip"] = vtip

        card_dict: Dict[str, Any] = {
            "q": q,
            "c": c_list,
            "w": w_list,
            "img": media_url if attach else "",
            "x": explain_obj if explain_obj["why"] else None,
        }
        out_cards.append(card_dict)

    return out_cards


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
