import io
import re
import xml.etree.ElementTree as ET
import zipfile
from typing import Any, Dict, List, Optional, Tuple

W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

SECTION_HEADER_RE = re.compile(
    r"^(?:(?:\d+\s*[-–.]?\s*)?(?:MAVZU|BO['’`]?LIM|MODUL|BOB|TEMA|РАЗДЕЛ|ТЕМА|МОДУЛЬ)\b[:.\s-]*.*|"
    r"(?:I|II|III|IV|V|VI|VII|VIII|IX|X)+\s*[-–.]\s+[A-ZА-ЯЁO'G'QSHCH].{3,80})$",
    re.IGNORECASE,
)

QUESTION_NUM_RE = re.compile(r"^\s*(\d{1,4})\s*[.)]\s+(.+)$")
OPTION_LETTER_RE = re.compile(r"^\s*([+*#✓✔]?\s*)([A-Ha-hА-Га-г])\s*[.)]\s*(.+)$")
INLINE_ANSWER_RE = re.compile(
    r"^\s*(?:ANSWER|JAVOB(?:LAR)?|ОТВЕТ|TO['’`]?G['’`]?RI\s*JAVOB)\s*[:=-]\s*([A-Ha-hА-Га-г0-9,\s]+)$",
    re.IGNORECASE,
)
END_KEY_HEADER_RE = re.compile(
    r"^\s*(?:JAVOBLAR(?:\s*KALITI)?|KALITLAR|ANSWERS?(?:\s*KEY)?|ОТВЕТЫ|ТЕСТ\s*ЖАВОБЛАРИ)\s*:?\s*$",
    re.IGNORECASE,
)


def _is_truthy_xml_toggle(el: Optional[ET.Element]) -> bool:
    if el is None:
        return False
    val = el.attrib.get(W_NS + "val", "true").lower()
    return val not in ("0", "false", "none", "off")


def extract_docx_lines(file_bytes: bytes) -> List[Dict[str, Any]]:
    lines: List[Dict[str, Any]] = []
    with zipfile.ZipFile(io.BytesIO(file_bytes), "r") as zf:
        xml_content = zf.read("word/document.xml")

    root = ET.fromstring(xml_content)
    for p in root.iter(W_NS + "p"):
        p_style = ""
        p_pr = p.find(W_NS + "pPr")
        if p_pr is not None:
            st = p_pr.find(W_NS + "pStyle")
            if st is not None:
                p_style = st.attrib.get(W_NS + "val", "").lower()

        runs_text: List[str] = []
        total_chars = 0
        bold_chars = 0
        hl_chars = 0
        color_chars = 0
        ul_chars = 0

        for r in p.findall(".//" + W_NS + "r"):
            t_chunks = []
            for child in r:
                if child.tag == W_NS + "t" and child.text:
                    t_chunks.append(child.text)
                elif child.tag == W_NS + "tab":
                    t_chunks.append(" ")
                elif child.tag == W_NS + "br":
                    t_chunks.append("\n")
            txt = "".join(t_chunks)
            if not txt:
                continue
            runs_text.append(txt)
            stripped_len = len(txt.strip())
            if stripped_len == 0:
                continue
            total_chars += stripped_len

            r_pr = r.find(W_NS + "rPr")
            if r_pr is not None:
                if _is_truthy_xml_toggle(r_pr.find(W_NS + "b")):
                    bold_chars += stripped_len
                hl = r_pr.find(W_NS + "highlight")
                shd = r_pr.find(W_NS + "shd")
                has_hl = (hl is not None and hl.attrib.get(W_NS + "val", "none").lower() != "none") or (
                    shd is not None
                    and shd.attrib.get(W_NS + "fill", "auto").lower() not in ("auto", "ffffff", "none", "")
                )
                if has_hl:
                    hl_chars += stripped_len

                col = r_pr.find(W_NS + "color")
                if col is not None:
                    cval = col.attrib.get(W_NS + "val", "auto").lower()
                    if cval not in ("auto", "000000", "111111", "222222", "333333", "none", ""):
                        color_chars += stripped_len

                if _is_truthy_xml_toggle(r_pr.find(W_NS + "u")):
                    ul_chars += stripped_len

        full_text = "".join(runs_text)
        for sub in full_text.splitlines():
            s = sub.strip()
            if not s:
                continue
            ratio = lambda x: (x / total_chars >= 0.6) if total_chars > 0 else False
            lines.append(
                {
                    "text": s,
                    "bold": ratio(bold_chars),
                    "highlight": ratio(hl_chars),
                    "color": ratio(color_chars),
                    "underline": ratio(ul_chars),
                    "heading": "heading" in p_style or "title" in p_style,
                }
            )
    return lines


def extract_txt_lines(text_content: str) -> List[Dict[str, Any]]:
    lines: List[Dict[str, Any]] = []
    for raw in text_content.splitlines():
        s = raw.strip()
        if not s:
            continue
        lines.append(
            {
                "text": s,
                "bold": False,
                "highlight": False,
                "color": False,
                "underline": False,
                "heading": False,
            }
        )
    return lines


def _parse_hemis_blocks(raw_text: str) -> Optional[Tuple[str, List[Dict[str, Any]]]]:
    if "====" not in raw_text or "++++" not in raw_text:
        return None

    blocks = re.split(r"\+{4,}", raw_text)
    cards: List[Dict[str, Any]] = []
    current_section = ""

    for blk in blocks:
        blk = blk.strip()
        if not blk or "====" not in blk:
            if blk and len(blk) < 120:
                current_section = blk.splitlines()[-1].strip("# ").strip()
            continue
        parts = [p.strip() for p in re.split(r"={4,}", blk) if p.strip()]
        if len(parts) < 3:
            continue

        q_lines = [l.strip() for l in parts[0].splitlines() if l.strip()]
        if len(q_lines) > 1 and SECTION_HEADER_RE.match(q_lines[0]):
            current_section = q_lines[0]
            q_text = " ".join(q_lines[1:])
        else:
            q_text = " ".join(q_lines)

        q_text = re.sub(r"^\s*(?:#|\?|\d+[.)])\s*", "", q_text).strip()
        correct: List[str] = []
        wrong: List[str] = []

        for opt in parts[1:]:
            opt_clean = " ".join(l.strip() for l in opt.splitlines() if l.strip())
            if opt_clean.startswith("#") or opt_clean.startswith("+"):
                val = opt_clean[1:].strip()
                if val:
                    correct.append(val)
            else:
                val = re.sub(r"^-\s*", "", opt_clean).strip()
                if val:
                    wrong.append(val)

        if q_text and correct and wrong:
            cards.append({"q": q_text, "c": correct, "w": wrong, "section": current_section})

    if len(cards) >= 2:
        return "Hemis (++++ / ====)", cards
    return None


def _detect_styled_options(opts: List[Dict[str, Any]]) -> Optional[Tuple[List[str], List[str]]]:
    n = len(opts)
    if n < 2:
        return None

    for attr in ("highlight", "color", "bold", "underline"):
        flagged = [o for o in opts if o.get(attr)]
        if 1 <= len(flagged) < n:
            c_list = [
                re.sub(r"^(?:[-+*#]|\(?[A-Ha-hА-Га-г][.)])\s*", "", o["text"]).strip()
                for o in opts
                if o.get(attr)
            ]
            w_list = [
                re.sub(r"^(?:[-+*#]|\(?[A-Ha-hА-Га-г][.)])\s*", "", o["text"]).strip()
                for o in opts
                if not o.get(attr)
            ]
            c_list = [x for x in c_list if x]
            w_list = [x for x in w_list if x]
            if c_list and w_list:
                return c_list, w_list
    return None


def _parse_hash_or_qmark_plus_minus(
    lines: List[Dict[str, Any]], assume_first_if_unmarked: bool = False
) -> Optional[Tuple[str, List[Dict[str, Any]]]]:
    q_starters = sum(1 for l in lines if l["text"].startswith("#") or l["text"].startswith("?"))
    if q_starters < 2:
        return None

    raw_questions: List[Dict[str, Any]] = []
    current_section = ""
    cur: Optional[Dict[str, Any]] = None

    for item in lines:
        t = item["text"]
        if (item["heading"] or SECTION_HEADER_RE.match(t)) and not t.startswith(("+", "-", "#", "?")):
            current_section = t.strip(": ")
            continue

        if t.startswith("#") or t.startswith("?"):
            if cur and cur["opts"]:
                raw_questions.append(cur)
            q_clean = t.lstrip("#?").strip()
            cur = {"q": q_clean, "opts": [], "section": current_section}
        elif cur is not None:
            cur["opts"].append(item)

    if cur and cur["opts"]:
        raw_questions.append(cur)

    if not raw_questions:
        return None

    cards: List[Dict[str, Any]] = []
    used_style_detection = False
    used_kaznmu_fallback = False

    for rq in raw_questions:
        opts = rq["opts"]
        if len(opts) < 2:
            continue

        plus_opts = []
        minus_opts = []
        for o in opts:
            ot = o["text"]
            if ot.startswith("+") or ot.startswith("*"):
                plus_opts.append(ot[1:].strip())
            elif ot.startswith("-"):
                minus_opts.append(ot[1:].strip())
            else:
                minus_opts.append(ot.strip())

        if plus_opts:
            cards.append({"q": rq["q"], "c": plus_opts, "w": minus_opts, "section": rq["section"]})
            continue

        styled_correct = _detect_styled_options(opts)
        if styled_correct:
            used_style_detection = True
            c_list, w_list = styled_correct
            cards.append({"q": rq["q"], "c": c_list, "w": w_list, "section": rq["section"]})
            continue

        if assume_first_if_unmarked:
            used_kaznmu_fallback = True
            clean_all = [re.sub(r"^[-+*]\s*", "", o["text"]).strip() for o in opts]
            rule = {5: 1, 4: 2, 6: 3, 8: 4, 10: 5}
            k = rule.get(len(clean_all), 1)
            cards.append(
                {
                    "q": rq["q"],
                    "c": clean_all[:k],
                    "w": clean_all[k:],
                    "section": rq["section"],
                }
            )

    if not cards:
        return None

    fmt_name = "MyTest / Indigo (# / + / -)"
    if used_style_detection:
        fmt_name = "Word (.docx qalin/rangli belgilangan)"
    elif used_kaznmu_fallback:
        fmt_name = "Xom baza (1-variantlar to'g'ri rejimi)"
    return fmt_name, cards


def _parse_numbered_or_lettered(
    lines: List[Dict[str, Any]], assume_first_if_unmarked: bool = False
) -> Optional[Tuple[str, List[Dict[str, Any]]]]:
    end_key_map: Dict[int, List[str]] = {}
    body_lines = lines
    for idx in range(len(lines) - 1, max(-1, len(lines) - 150), -1):
        if END_KEY_HEADER_RE.match(lines[idx]["text"]):
            key_text = " ".join(l["text"] for l in lines[idx + 1 :])
            for m in re.finditer(r"(\d{1,4})\s*[-–.:)]\s*([A-Ha-hА-Га-г](?:\s*,\s*[A-Ha-hА-Га-г])*)", key_text):
                qnum = int(m.group(1))
                letters = [x.strip().upper() for x in m.group(2).split(",")]
                end_key_map[qnum] = letters
            if end_key_map:
                body_lines = lines[:idx]
            break

    questions: List[Dict[str, Any]] = []
    current_section = ""
    cur: Optional[Dict[str, Any]] = None
    cyr_to_lat = {"А": "A", "Б": "B", "В": "C", "Г": "D", "Д": "E"}

    for item in body_lines:
        t = item["text"]
        if item["heading"] or SECTION_HEADER_RE.match(t):
            current_section = t.strip(": ")
            continue

        ans_m = INLINE_ANSWER_RE.match(t)
        if ans_m and cur is not None:
            raw_ans = ans_m.group(1).upper()
            letters = [cyr_to_lat.get(ch, ch) for ch in re.findall(r"[A-HА-Г]", raw_ans)]
            cur["inline_ans"] = letters
            continue

        opt_m = OPTION_LETTER_RE.match(t)
        if opt_m and cur is not None:
            marker, letter, body = opt_m.group(1).strip(), opt_m.group(2).upper(), opt_m.group(3).strip()
            letter = cyr_to_lat.get(letter, letter)
            has_end_star = bool(re.search(r"(?:\(\*\)|\[\+\]|\[x\]|\*\s*)$", body, re.IGNORECASE))
            body = re.sub(r"\s*(?:\(\*\)|\[\+\]|\[x\]|\*)\s*$", "", body, flags=re.IGNORECASE).strip()
            cur["opts"].append(
                {
                    "letter": letter,
                    "text": body,
                    "marked": bool(marker) or has_end_star,
                    "bold": item["bold"],
                    "highlight": item["highlight"],
                    "color": item["color"],
                    "underline": item["underline"],
                }
            )
            continue

        q_m = QUESTION_NUM_RE.match(t)
        if q_m:
            if cur and cur["opts"]:
                questions.append(cur)
            cur = {
                "num": int(q_m.group(1)),
                "q": q_m.group(2).strip(),
                "opts": [],
                "inline_ans": [],
                "section": current_section,
            }
            continue

        if cur is None or (cur["opts"] and not t.startswith(("-", "+"))):
            if cur and cur["opts"]:
                questions.append(cur)
            cur = {
                "num": len(questions) + 1,
                "q": t,
                "opts": [],
                "inline_ans": [],
                "section": current_section,
            }
        elif cur is not None and not cur["opts"]:
            cur["q"] += " " + t

    if cur and cur["opts"]:
        questions.append(cur)

    cards: List[Dict[str, Any]] = []
    fmt_used = "Standart test (A/B/C/D)"

    for q in questions:
        opts = q["opts"]
        if len(opts) < 2:
            continue

        c_list: List[str] = []
        w_list: List[str] = []

        if any(o["marked"] for o in opts):
            for o in opts:
                (c_list if o["marked"] else w_list).append(o["text"])
            fmt_used = "Belgilangan test (*A / +B)"
        elif q["inline_ans"]:
            ans_set = set(q["inline_ans"])
            for idx_o, o in enumerate(opts):
                letter = chr(ord("A") + idx_o)
                (c_list if (o["letter"] in ans_set or letter in ans_set) else w_list).append(o["text"])
            fmt_used = "Aiken / Inline javobli test"
        elif q["num"] in end_key_map:
            ans_set = set(cyr_to_lat.get(x, x) for x in end_key_map[q["num"]])
            for idx_o, o in enumerate(opts):
                letter = chr(ord("A") + idx_o)
                (c_list if (o["letter"] in ans_set or letter in ans_set) else w_list).append(o["text"])
            fmt_used = "Kalit jadvali bilan test"
        else:
            styled = _detect_styled_options(opts)
            if styled:
                c_list, w_list = styled
                fmt_used = "Word (.docx qalin/rangli belgilangan)"
            elif assume_first_if_unmarked:
                c_list = [opts[0]["text"]]
                w_list = [o["text"] for o in opts[1:]]
                fmt_used = "Xom baza (1-variant to'g'ri)"

        if c_list and w_list:
            cards.append({"q": q["q"], "c": c_list, "w": w_list, "section": q["section"]})

    if len(cards) >= 1:
        return fmt_used, cards
    return None


def parse_baza(
    filename: str,
    file_bytes: Optional[bytes] = None,
    raw_text: Optional[str] = None,
    assume_first_if_unmarked: bool = False,
) -> Dict[str, Any]:
    fname_lower = (filename or "baza.txt").lower()
    lines: List[Dict[str, Any]] = []
    joined_text = ""

    try:
        if file_bytes and fname_lower.endswith(".docx"):
            lines = extract_docx_lines(file_bytes)
            joined_text = "\n".join(l["text"] for l in lines)
        elif file_bytes:
            try:
                joined_text = file_bytes.decode("utf-8-sig")
            except UnicodeDecodeError:
                joined_text = file_bytes.decode("cp1251", errors="replace")
            lines = extract_txt_lines(joined_text)
        elif raw_text:
            joined_text = raw_text
            lines = extract_txt_lines(joined_text)
        else:
            return {"ok": False, "error": "Fayl yoki matn topilmadi."}
    except zipfile.BadZipFile:
        return {"ok": False, "error": "Word (.docx) fayli shikastlangan yoki eski .doc formatda. Iltimos, .docx yoki .txt formatda yuklang."}
    except Exception as exc:
        return {"ok": False, "error": f"Faylni o'qishda xatolik: {exc}"}

    if not lines:
        return {"ok": False, "error": "Fayl ichida matn topilmadi."}

    res = _parse_hemis_blocks(joined_text)
    if not res:
        res = _parse_hash_or_qmark_plus_minus(lines, assume_first_if_unmarked=assume_first_if_unmarked)
    if not res:
        res = _parse_numbered_or_lettered(lines, assume_first_if_unmarked=assume_first_if_unmarked)

    if not res:
        return {
            "ok": False,
            "error": (
                "To'g'ri javoblar belgilangan savollar topilmadi. "
                "Faylda to'g'ri javoblar (+, #, *, qalin shrift, rangli yozuv yoki javoblar kaliti) belgilanganligini tekshiring "
                "yoki 'Belgisiz xom baza (1-variantlar to'g'ri)' belgisini yoqing."
            ),
        }

    fmt_name, cards = res
    multi_count = sum(1 for c in cards if len(c["c"]) > 1)
    return {
        "ok": True,
        "format": fmt_name,
        "cards": cards,
        "stats": {
            "total": len(cards),
            "multi_answer": multi_count,
            "single_answer": len(cards) - multi_count,
        },
    }
