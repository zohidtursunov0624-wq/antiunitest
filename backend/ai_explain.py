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

PRIMARY_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
MODEL_CHAIN = [PRIMARY_MODEL]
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

GROUP_EXPLAIN_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "items": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "card_id": {"type": "INTEGER"},
                    "why": {"type": "STRING"},
                    "visual_tip": {"type": "STRING"},
                    "mnemonic": {"type": "STRING"},
                    "wrong": {"type": "ARRAY", "items": {"type": "STRING"}},
                },
                "required": ["card_id", "why", "visual_tip", "mnemonic", "wrong"],
            },
        }
    },
    "required": ["items"],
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
    timeout: int = 45,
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

    payload_base: Dict[str, Any] = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "temperature": 0.3,
            "responseMimeType": "application/json",
            "responseSchema": response_schema or EXPLAIN_SCHEMA,
        },
    }

    start = _next_start(len(keys))
    last_err = "noma'lum xato"

    for model_name in MODEL_CHAIN:
        req_payload = json.loads(json.dumps(payload_base))
        if "2.5" in model_name:
            req_payload["generationConfig"]["thinkingConfig"] = {"thinkingBudget": 0}
        data = json.dumps(req_payload).encode("utf-8")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"

        for attempt in range(max(len(keys), 2)):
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
                last_err = f"{model_name} HTTP {he.code}"
                if he.code in (429, 500, 502, 503, 504, 401, 403):
                    time.sleep(0.75 if attempt < len(keys) else 1.5)
                    continue
                raise RuntimeError(last_err)
            except Exception as exc:
                last_err = f"{model_name}: {exc}"
                time.sleep(0.4)
    raise RuntimeError(f"Barcha key'lar band yoki xato: {last_err}")


def _clean_img_tokens(text: str) -> str:
    return re.sub(r"\[img:/api/media/\d+\]", "[Rasm]", str(text or "")).strip()


def _is_open_qa_card(correct: List[str], wrong: List[str]) -> bool:
    if wrong:
        return False
    if not correct:
        return True
    first = (correct[0] or "").strip()
    return first.startswith("💡") or first.startswith("🤖")


def _build_prompt(
    q: str,
    correct: List[str],
    wrong: List[str],
    has_image: bool = False,
    sibling_context: str = "",
) -> str:
    if _is_open_qa_card(correct, wrong):
        visual_open = (
            "Agar rasm biriktirilgan bo'lsa, `visual_tip` maydonida rasmdagi asosiy ko'zga tashlanadigan belgini yoz; bo'lmasa bo'sh satr (\"\") qoldir.\n"
            if has_image
            else "`visual_tip` maydonini bo'sh satr (\"\") qoldir.\n"
        )
        return (
            "Sen tajribali universitet (OTM va tibbiyot) ustozisan. Quyidagi savol og'zaki / qayta topshirish (javobsiz) imtihon savoli.\n"
            "Talaba imtihonda AYNAN SHU savolga to'liq va lo'nda javob berishi uchun:\n"
            "1) `why`: savolning ANIQ, QISQA va ILMIY TO'G'RI JAVOBINI (2-3 ta aniq gap yoki asosiy punktlar) o'zbek tilida yoz.\n"
            "2) `mnemonic`: javobdagi asosiy kalit so'zlarni 2 soniyada eslab qolish formulasini / assotsiatsiyasini yoz.\n"
            "3) `wrong`: bo'sh ro'yxat (`[]`) qoldir.\n"
            f"{visual_open}\n"
            f"SAVOL: {_clean_img_tokens(q)}\n\n"
            "Faqat JSON formatida javob ber:\n"
            '{"why": "Aniq va to\'liq javob (2-3 gap)", '
            '"visual_tip": "", '
            '"mnemonic": "Oson eslab qolish kaliti / formulasi", '
            '"wrong": []}'
        )

    visual_rule = (
        "Savolga RASM (sxema / mikropreparat) biriktirilgan!\n"
        "- `visual_tip` maydonida: rasmda to'g'ri javobga (va agar raqam berilgan bo'lsa, AYNAN shu raqamga!) mos keluvchi "
        "qismni 2 soniyada qanday tanib olishni (joylashuvi, shakli, rangi va chalg'ituvchi raqamlardan farqini) aniq yoz.\n"
        if has_image
        else "`visual_tip` maydonini bo'sh satr (\"\") qoldir.\n"
    )
    sib_block = (
        f"\nSHU RASMGA TEGISHLI BOSHQA TASDIQLANGAN SAVOL-JAVOBLAR (sxema raqamlarini aniq tushunish uchun ma'lumot, "
        f"lekin tushuntirishni FAQAT hozirgi savolning o'z kalit so'ziga mos va alohida yoz!):\n{sibling_context}\n"
        if sibling_context
        else ""
    )
    return (
        "Sen tajribali universitet (OTM va tibbiyot) ustozisan. Talaba AYNAN SHU test savolini boshqa o'xshash savollar bilan "
        "adashtirmasdan OSON VA TEZ YODLASHI uchun qisqa, kuchli va esda qolarli o'zbek tilida tushuntirish yoz.\n"
        "MUHIM QOIDALAR:\n"
        "1) Quyidagi to'g'ri javob(lar) tasdiqlangan — ularni o'zgartirma.\n"
        "2) `why` ichida AYNAN SHU savol matnidagi asosiy KALIT IBORANI ajratib ko'rsat va nega shu javob to'g'riligini 1-2 gapda tushuntir.\n"
        "3) `mnemonic` ichida savoldagi kalit so'z + javob nomi (+ agar raqam bo'lsa, raqami/rangi) o'rtasida yorqin assotsiatsiya yoki kod ber.\n"
        f"{visual_rule}"
        f"{sib_block}\n"
        f"HOZIRGI SAVOL: {_clean_img_tokens(q)}\n"
        f"To'g'ri javob(lar): {' | '.join(_clean_img_tokens(x) for x in correct)}\n"
        f"Noto'g'ri variantlar: {' | '.join(_clean_img_tokens(x) for x in wrong)}\n\n"
        "Faqat JSON formatida javob ber:\n"
        '{"why": "Kalit belgi va nega aynan shu javob (1-2 qisqa gap)", '
        '"visual_tip": "rasmli savol bo\'lsa: rasmdagi joylashuvi/rangi/shakli va raqamni adashtirmaslik siri (aks holda bo\'sh)", '
        '"mnemonic": "eslab qolish kodi / assotsiatsiya (1-2 gap)", '
        '"wrong": ["asosiy chalg\'ituvchi variant — nega xato (1 qisqa gap)"]}'
    )


def _normalize_explain_obj(obj: Dict[str, Any]) -> Dict[str, Any]:
    why = str(obj.get("why") or "").strip()
    mnemonic = str(obj.get("mnemonic") or "").strip()
    visual_tip = str(obj.get("visual_tip") or "").strip()
    wrong = obj.get("wrong") or []
    if not isinstance(wrong, list):
        wrong = [str(wrong)]
    wrong = [str(x).strip() for x in wrong if str(x).strip()][:6]
    if not why:
        raise ValueError("bo'sh tushuntirish")
    out: Dict[str, Any] = {"why": why, "mnemonic": mnemonic, "wrong": wrong}
    if visual_tip:
        out["visual_tip"] = visual_tip
    return out


def _parse(text: str) -> Dict[str, Any]:
    t = text.strip()
    t = re.sub(r"^```(?:json)?|```$", "", t, flags=re.MULTILINE).strip()
    obj = json.loads(t)
    return _normalize_explain_obj(obj)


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
    sibling_lines: List[str] = []
    try:
        row = db.fetchone(
            "SELECT id, deck_id, question, correct_json, wrong_json, image_url, explain_json FROM cards WHERE id = ?",
            (card_id,),
        )
        if row and row.get("image_url") and (force or not row.get("explain_json")):
            sibs = db.fetchall(
                "SELECT id, question, correct_json FROM cards WHERE deck_id = ? AND image_url = ? ORDER BY position ASC LIMIT 10",
                (row["deck_id"], row["image_url"]),
            )
            for s in sibs:
                if int(s["id"]) == int(card_id):
                    continue
                try:
                    sc = ", ".join(json.loads(s["correct_json"]))
                except Exception:
                    sc = ""
                sibling_lines.append(f"- {_clean_img_tokens(s['question'])[:110]} => {sc}")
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
        _build_prompt(
            row["question"],
            correct,
            wrong,
            has_image=bool(img_part),
            sibling_context="\n".join(sibling_lines[:8]),
        ),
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


def generate_for_shared_image_group(deck_id: int, image_url: str, target_rows: List[Dict[str, Any]]) -> int:
    """
    Sends ONE shared diagram image + up to 7 sibling questions in a single Gemini Vision call,
    producing 100% distinct, question-specific memorization logic for EVERY card while cutting
    API calls & Vision token usage by 5x!
    """
    if not target_rows:
        return 0

    db = get_db()
    try:
        all_sibs = db.fetchall(
            "SELECT id, position, question, correct_json, wrong_json FROM cards WHERE deck_id = ? AND image_url = ? ORDER BY position ASC LIMIT 12",
            (deck_id, image_url),
        )
    finally:
        db.close()

    img_part = _resolve_card_image_part({"image_url": image_url})

    map_lines = []
    for s in all_sibs:
        try:
            sc = " | ".join(json.loads(s["correct_json"]))
        except Exception:
            sc = ""
        map_lines.append(f"• Savol #{s['position']}: {_clean_img_tokens(s['question'])[:120]}  ==>  TO'G'RI JAVOB: {sc}")

    targets_block = []
    valid_ids = set()
    for r in target_rows:
        cid = int(r["id"])
        valid_ids.add(cid)
        c_list = json.loads(r["correct_json"])
        w_list = json.loads(r["wrong_json"])
        targets_block.append(
            f"--- CARD_ID: {cid} ---\n"
            f"Savol: {_clean_img_tokens(r['question'])}\n"
            f"To'g'ri javob: {' | '.join(_clean_img_tokens(x) for x in c_list)}\n"
            f"Chalg'ituvchi variantlar: {' | '.join(_clean_img_tokens(x) for x in w_list[:6])}"
        )

    prompt = (
        "Sen tibbiyot va OTM talabalari uchun rasmli/sxemali testlarni bir ko'rishda yodlatuvchi kuchli AI ustozsan.\n"
        "Biriktirilgan BARCHA savollar bitta umumiy rasm/sxemaga tegishli, lekin HAR BIR SAVOL alohida belgi, funksiya yoki tuzilmani so'raydi!\n\n"
        "USHBU SXEMANING TASDIQLANGAN TO'LIQ XARITASI:\n"
        + "\n".join(map_lines)
        + "\n\nVAZIFANG:\n"
        "Quyidagi har bir `CARD_ID` uchun ALOHIDA, O'ZIGA XOS (bir-birini takrorlamaydigan!) o'zbek tilidagi yodlash logikasini yoz:\n"
        "1) `why`: AYNAN SHU savol matnidagi KALIT SO'Z / BELGINI ko'rsat (masalan, ikki savolning javobi bir xil 'parietal, 3' bo'lsa ham, "
        "birinchisida 'gistamin -> H2 retseptor -> HCl', ikkinchisida 'hujayra ichi kanalchalari va antianemik Kasl omili -> B12' deb AYNAN o'sha savolning kalitini tushuntir!).\n"
        "2) `visual_tip`: Rasmda shu javobning (va raqamining) ko'rinishi — shakli, rangi, qayerda joylashgani va yonidagi chalg'ituvchi raqamlardan farqi.\n"
        "3) `mnemonic`: Savoldagi kalit so'z + javob + raqam/rangni birlashtiruvchi yorqin eslab qolish kodi (assotsiatsiya).\n"
        "4) `wrong`: Eng chalg'ituvchi 2-3 ta noto'g'ri variant nega xato ekani (har biri 1 qisqa gap).\n\n"
        + "\n\n".join(targets_block)
    )

    raw = call_gemini(
        prompt,
        timeout=55,
        image_part=img_part,
        response_schema=GROUP_EXPLAIN_SCHEMA,
    )
    t = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.MULTILINE).strip()
    parsed = json.loads(t)
    items = parsed.get("items") or []

    saved_count = 0
    updates = []
    for it in items:
        cid = int(it.get("card_id") or 0)
        if cid not in valid_ids:
            continue
        try:
            norm = _normalize_explain_obj(it)
            updates.append((json.dumps(norm, ensure_ascii=False), cid))
            valid_ids.remove(cid)
        except Exception:
            continue

    if updates:
        with DB_LOCK:
            db = get_db()
            try:
                db.executemany("UPDATE cards SET explain_json = ? WHERE id = ?", updates)
                db.commit()
                saved_count = len(updates)
            finally:
                db.close()

    # Fallback for any card in the batch that Gemini omitted
    for leftover_id in list(valid_ids):
        try:
            if generate_for_card(leftover_id):
                saved_count += 1
        except Exception:
            pass

    return saved_count


def extract_cards_from_image(
    data_b64: str,
    mime_type: str,
    media_url: str,
    user_hint: str = "",
    mode: str = "auto",
) -> List[Dict[str, Any]]:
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


def batch_generate(deck_id: int, per_call: int = 4, topic_id: int = 0) -> Dict[str, Any]:
    """
    Smart batch generator:
    - If missing cards have a shared `image_url`, processes up to 2 shared-image groups in parallel
      (solving 5–12 image cards in 1 step with full diagram context!).
    - Otherwise processes up to `per_call` text cards in parallel.
    """
    db = get_db()
    try:
        if topic_id > 0:
            missing_rows = db.fetchall(
                """
                SELECT id, question, correct_json, wrong_json, image_url
                FROM cards
                WHERE deck_id = ? AND topic_id = ? AND (explain_json IS NULL OR explain_json = '')
                ORDER BY position ASC
                LIMIT 16
                """,
                (deck_id, topic_id),
            )
        else:
            missing_rows = db.fetchall(
                """
                SELECT id, question, correct_json, wrong_json, image_url
                FROM cards
                WHERE deck_id = ? AND (explain_json IS NULL OR explain_json = '')
                ORDER BY position ASC
                LIMIT 16
                """,
                (deck_id,),
            )
    finally:
        db.close()

    done, failed = 0, 0
    last_error = ""

    if missing_rows:
        first_img = (missing_rows[0].get("image_url") or "").strip()
        if first_img:
            # Solve 1 shared-image topic group (4–7 cards) per call cleanly without parallel quota spikes
            grp_rows = [r for r in missing_rows if (r.get("image_url") or "").strip() == first_img][:7]
            try:
                cnt = generate_for_shared_image_group(deck_id, first_img, grp_rows)
                if cnt > 0:
                    done += cnt
                else:
                    failed += 1
            except Exception as exc:
                last_error = str(exc)
                failed += 1
        else:
            text_batch = [r for r in missing_rows if not (r.get("image_url") or "").strip()][:per_call]

            def work_single(cid: int) -> bool:
                nonlocal last_error
                try:
                    generate_for_card(cid)
                    return True
                except Exception as exc:
                    last_error = str(exc)
                    return False

            with ThreadPoolExecutor(max_workers=max(1, min(len(get_keys()), len(text_batch)))) as ex:
                for ok in ex.map(work_single, [int(r["id"]) for r in text_batch]):
                    if ok:
                        done += 1
                    else:
                        failed += 1

    db = get_db()
    try:
        if topic_id > 0:
            rem = db.fetchone(
                "SELECT COUNT(*) AS c FROM cards WHERE deck_id = ? AND topic_id = ? AND (explain_json IS NULL OR explain_json = '')",
                (deck_id, topic_id),
            )
            total = db.fetchone("SELECT COUNT(*) AS c FROM cards WHERE deck_id = ? AND topic_id = ?", (deck_id, topic_id))
        else:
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
