import io
import mimetypes
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from typing import Any, Callable, Dict, List, Optional, Tuple

W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
M_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
A_NS = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
R_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
V_NS = "{urn:schemas-microsoft-com:vml}"
REL_NS = "{http://schemas.openxmlformats.org/package/2006/relationships}"

IMG_TOKEN_RE = re.compile(r"\[img:(/api/media/\d+)\]")
ONLY_IMG_TOKENS_RE = re.compile(r"^(?:\s*\[img:/api/media/\d+\]\s*)+$")

SECTION_HEADER_RE = re.compile(
    r"^(?:(?:\d+\s*[-–.]?\s*)?(?:MAVZU|BO['’`]?LIM|MODUL|BOB|TEMA|РАЗДЕЛ|ТЕМА|МОДУЛЬ)\b[:.\s-]*.*|"
    r"(?:I|II|III|IV|V|VI|VII|VIII|IX|X)+\s*[-–.]\s+[A-ZА-ЯЁO'G'QSHCH].{3,80})$",
    re.IGNORECASE,
)

QUESTION_NUM_RE = re.compile(r"^\s*(\d{1,4})\s*[.)]\s+(.+)$")
OPTION_LETTER_RE = re.compile(r"^\s*([+*#✓✔]?\s*)([A-Ha-hА-Еа-е])\s*[.)]\s*(.*)$")
INLINE_ANSWER_RE = re.compile(
    r"^\s*(?:ANSWER|JAVOB(?:LAR)?|ОТВЕТ|TO['’`]?G['’`]?RI\s*JAVOB)\s*[:=-]\s*([A-Ha-hА-Еа-е0-9,\s]+)$",
    re.IGNORECASE,
)
END_KEY_HEADER_RE = re.compile(
    r"^\s*(?:JAVOBLAR(?:\s*KALITI)?|KALITLAR|ANSWERS?(?:\s*KEY)?|ОТВЕТЫ|ТЕСТ\s*ЖАВОБЛАРИ)\s*:?\s*$",
    re.IGNORECASE,
)

ImageSaverFn = Callable[[bytes, str], Optional[str]]


def _is_truthy_xml_toggle(el: Optional[ET.Element]) -> bool:
    if el is None:
        return False
    val = el.attrib.get(W_NS + "val", "true").lower()
    return val not in ("0", "false", "none", "off")


def _load_docx_image_rels(zf: zipfile.ZipFile) -> Dict[str, str]:
    rel_map: Dict[str, str] = {}
    rels_path = "word/_rels/document.xml.rels"
    if rels_path not in zf.namelist():
        return rel_map
    try:
        rels_xml = zf.read(rels_path)
        rels_root = ET.fromstring(rels_xml)
        for rel in rels_root.iter(REL_NS + "Relationship"):
            rid = rel.attrib.get("Id", "")
            target = rel.attrib.get("Target", "")
            rtype = rel.attrib.get("Type", "").lower()
            if not rid or not target or "image" not in rtype:
                continue
            if target.startswith("/"):
                norm_target = target.lstrip("/")
            else:
                norm_target = posixpath.normpath(posixpath.join("word", target))
            rel_map[rid] = norm_target
    except Exception:
        pass
    return rel_map


def _extract_paragraph_images(
    p: ET.Element,
    zf: zipfile.ZipFile,
    rel_map: Dict[str, str],
    saved_rids: Dict[str, str],
    image_saver: Optional[ImageSaverFn],
    zip_names: set,
) -> List[str]:
    if not image_saver or not rel_map:
        return []

    rids: List[str] = []
    for blip in p.findall(".//" + A_NS + "blip"):
        rid = blip.attrib.get(R_NS + "embed") or blip.attrib.get(R_NS + "link") or ""
        if rid and rid not in rids:
            rids.append(rid)
    for vimg in p.findall(".//" + V_NS + "imagedata"):
        rid = vimg.attrib.get(R_NS + "id") or ""
        if rid and rid not in rids:
            rids.append(rid)

    urls: List[str] = []
    for rid in rids:
        if rid in saved_rids:
            if saved_rids[rid]:
                urls.append(saved_rids[rid])
            continue
        member = rel_map.get(rid, "")
        if not member or member not in zip_names:
            saved_rids[rid] = ""
            continue
        ext = posixpath.splitext(member)[1].lower()
        if ext in (".emf", ".wmf"):
            # Skip legacy Windows vector metafiles that browsers/Pillow on Linux cannot rasterize
            saved_rids[rid] = ""
            continue
        try:
            raw_img = zf.read(member)
            # Ignore tiny decorative spacer/bullet icons
            if len(raw_img) < 320:
                saved_rids[rid] = ""
                continue
            mime, _ = mimetypes.guess_type(member)
            url = image_saver(raw_img, mime or "image/png") or ""
            saved_rids[rid] = url
            if url:
                urls.append(url)
        except Exception:
            saved_rids[rid] = ""
    return urls


def extract_docx_lines(file_bytes: bytes, image_saver: Optional[ImageSaverFn] = None) -> List[Dict[str, Any]]:
    lines: List[Dict[str, Any]] = []
    with zipfile.ZipFile(io.BytesIO(file_bytes), "r") as zf:
        xml_content = zf.read("word/document.xml")
        rel_map = _load_docx_image_rels(zf) if image_saver else {}
        zip_names = set(zf.namelist())
        saved_rids: Dict[str, str] = {}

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

            # Walk direct and nested runs + Office Math (<m:oMath>) in order
            for elem in p.iter():
                if elem.tag == M_NS + "t" and elem.text:
                    runs_text.append(elem.text)
                elif elem.tag == W_NS + "r":
                    t_chunks = []
                    for child in elem:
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

                    r_pr = elem.find(W_NS + "rPr")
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

            p_images = _extract_paragraph_images(p, zf, rel_map, saved_rids, image_saver, zip_names)
            img_suffix = " ".join(f"[img:{u}]" for u in p_images)

            full_text = "".join(runs_text)
            sub_lines = [sub.strip() for sub in full_text.splitlines() if sub.strip()]

            if not sub_lines and img_suffix:
                lines.append(
                    {
                        "text": img_suffix,
                        "bold": False,
                        "highlight": False,
                        "color": False,
                        "underline": False,
                        "heading": False,
                        "image_only": True,
                    }
                )
                continue

            ratio = lambda x: (x / total_chars >= 0.6) if total_chars > 0 else False
            for idx_s, s in enumerate(sub_lines):
                line_txt = f"{s} {img_suffix}".strip() if (img_suffix and idx_s == len(sub_lines) - 1) else s
                lines.append(
                    {
                        "text": line_txt,
                        "bold": ratio(bold_chars),
                        "highlight": ratio(hl_chars),
                        "color": ratio(color_chars),
                        "underline": ratio(ul_chars),
                        "heading": "heading" in p_style or "title" in p_style,
                        "image_only": False,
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
                "image_only": bool(ONLY_IMG_TOKENS_RE.match(s)),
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
            if blk and len(blk) < 120 and not IMG_TOKEN_RE.search(blk):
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

    if len(cards) >= 1:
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
                re.sub(r"^(?:[-+*#]|\(?[A-Ha-hА-Еа-е][.)])\s*", "", o["text"]).strip()
                for o in opts
                if o.get(attr)
            ]
            w_list = [
                re.sub(r"^(?:[-+*#]|\(?[A-Ha-hА-Еа-е][.)])\s*", "", o["text"]).strip()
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
    if q_starters < 1:
        return None
    if q_starters == 1 and not any(l["text"].startswith(("+", "-")) for l in lines):
        return None

    raw_questions: List[Dict[str, Any]] = []
    current_section = ""
    cur: Optional[Dict[str, Any]] = None
    pending_img_tokens: List[str] = []

    for item in lines:
        t = item["text"]
        if item.get("image_only") or ONLY_IMG_TOKENS_RE.match(t):
            if cur is not None and not cur["opts"]:
                cur["q"] = (cur["q"] + " " + t).strip()
            elif cur is not None and cur["opts"] and not IMG_TOKEN_RE.search(cur["opts"][-1]["text"]):
                # Image placed directly under an option or before next # question:
                # if option text was blank/label only, attach to option; otherwise buffer for question if followed by #
                pending_img_tokens.append(t)
            else:
                pending_img_tokens.append(t)
            continue

        if (item["heading"] or SECTION_HEADER_RE.match(t)) and not t.startswith(("+", "-", "#", "?")):
            current_section = t.strip(": ")
            continue

        if t.startswith("#") or t.startswith("?"):
            if cur and cur["opts"]:
                raw_questions.append(cur)
            q_clean = t.lstrip("#?").strip()
            if pending_img_tokens:
                q_clean = (q_clean + " " + " ".join(pending_img_tokens)).strip()
                pending_img_tokens = []
            cur = {"q": q_clean, "opts": [], "section": current_section}
        elif cur is not None:
            if pending_img_tokens and cur["opts"]:
                cur["opts"][-1] = dict(cur["opts"][-1], text=(cur["opts"][-1]["text"] + " " + " ".join(pending_img_tokens)).strip())
                pending_img_tokens = []
            cur["opts"].append(item)

    if pending_img_tokens and cur is not None:
        if not cur["opts"]:
            cur["q"] = (cur["q"] + " " + " ".join(pending_img_tokens)).strip()
        else:
            cur["opts"][-1] = dict(cur["opts"][-1], text=(cur["opts"][-1]["text"] + " " + " ".join(pending_img_tokens)).strip())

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
                val = ot[1:].strip()
                if val:
                    plus_opts.append(val)
            elif ot.startswith("-"):
                val = ot[1:].strip()
                if val:
                    minus_opts.append(val)
            else:
                val = ot.strip()
                if val:
                    minus_opts.append(val)

        if plus_opts and minus_opts:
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
            clean_all = [re.sub(r"^[-+*]\s*", "", o["text"]).strip() for o in opts if o["text"].strip()]
            if len(clean_all) >= 2:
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
    cyr_to_lat = {"А": "A", "Б": "B", "В": "C", "Г": "D", "Д": "E", "Е": "F"}

    for idx in range(len(lines) - 1, max(-1, len(lines) - 160), -1):
        if END_KEY_HEADER_RE.match(lines[idx]["text"]):
            key_text = " ".join(l["text"] for l in lines[idx + 1 :])
            for m in re.finditer(r"(\d{1,4})\s*[-–.:)]\s*([A-Ha-hА-Еа-е](?:\s*,\s*[A-Ha-hА-Еа-е])*)", key_text):
                qnum = int(m.group(1))
                letters = [cyr_to_lat.get(x.strip().upper(), x.strip().upper()) for x in m.group(2).split(",")]
                end_key_map[qnum] = letters
            if end_key_map:
                body_lines = lines[:idx]
            break

    has_numbered_questions = sum(1 for it in body_lines if QUESTION_NUM_RE.match(it["text"])) >= 2
    questions: List[Dict[str, Any]] = []
    current_section = ""
    cur: Optional[Dict[str, Any]] = None
    pending_imgs: List[str] = []

    for item in body_lines:
        t = item["text"]
        if item.get("image_only") or ONLY_IMG_TOKENS_RE.match(t):
            if cur is not None and not cur["opts"]:
                cur["q"] = (cur["q"] + " " + t).strip()
            elif cur is not None and cur["opts"] and not cur["opts"][-1]["text"]:
                cur["opts"][-1]["text"] = t
            else:
                pending_imgs.append(t)
            continue

        if item["heading"] or SECTION_HEADER_RE.match(t):
            current_section = t.strip(": ")
            continue

        ans_m = INLINE_ANSWER_RE.match(t)
        if ans_m and cur is not None:
            raw_ans = ans_m.group(1).upper()
            letters = [cyr_to_lat.get(ch, ch) for ch in re.findall(r"[A-HА-Е]", raw_ans)]
            cur["inline_ans"] = letters
            continue

        opt_m = OPTION_LETTER_RE.match(t)
        if opt_m and cur is not None:
            if pending_imgs:
                if cur["opts"]:
                    cur["opts"][-1]["text"] = (cur["opts"][-1]["text"] + " " + " ".join(pending_imgs)).strip()
                else:
                    cur["q"] = (cur["q"] + " " + " ".join(pending_imgs)).strip()
                pending_imgs = []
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
            q_body = q_m.group(2).strip()
            if pending_imgs:
                q_body = (q_body + " " + " ".join(pending_imgs)).strip()
                pending_imgs = []
            cur = {
                "num": int(q_m.group(1)),
                "q": q_body,
                "opts": [],
                "inline_ans": [],
                "section": current_section,
            }
            continue

        # Multi-line wrapped option support when questions in the document are explicitly numbered (1., 2., ...)
        if cur is not None and cur["opts"] and has_numbered_questions and len(cur["opts"]) < 4 and not t.endswith(("?", ":")):
            cur["opts"][-1]["text"] = (cur["opts"][-1]["text"] + " " + t).strip()
            continue

        if cur is None or (cur["opts"] and not t.startswith(("-", "+"))):
            if cur and cur["opts"]:
                questions.append(cur)
            q_body = t
            if pending_imgs:
                q_body = (q_body + " " + " ".join(pending_imgs)).strip()
                pending_imgs = []
            cur = {
                "num": len(questions) + 1,
                "q": q_body,
                "opts": [],
                "inline_ans": [],
                "section": current_section,
            }
        elif cur is not None and not cur["opts"]:
            cur["q"] = (cur["q"] + " " + t).strip()

    if pending_imgs and cur is not None:
        if cur["opts"]:
            cur["opts"][-1]["text"] = (cur["opts"][-1]["text"] + " " + " ".join(pending_imgs)).strip()
        else:
            cur["q"] = (cur["q"] + " " + " ".join(pending_imgs)).strip()

    if cur and cur["opts"]:
        questions.append(cur)

    cards: List[Dict[str, Any]] = []
    fmt_used = "Standart test (A/B/C/D)"

    for q in questions:
        opts = [o for o in q["opts"] if o["text"]]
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


def _normalize_card_images(cards: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], int]:
    """
    Promotes the primary `[img:/api/media/ID]` token from question text into `card['img']`
    while preserving any secondary images or option images (`[img:/api/media/ID]`).
    """
    image_cards_count = 0
    for c in cards:
        q_raw = str(c.get("q") or "").strip()
        found = IMG_TOKEN_RE.findall(q_raw)
        if found and not c.get("img"):
            c["img"] = found[0]
            # Remove first occurrence from question text
            q_cleaned = IMG_TOKEN_RE.sub("", q_raw, count=1).strip()
            c["q"] = q_cleaned or "Rasmda ko'rsatilgan savolga to'g'ri javobni toping:"
        has_opt_img = any(IMG_TOKEN_RE.search(str(x)) for x in (c.get("c") or []) + (c.get("w") or []))
        if c.get("img") or has_opt_img:
            image_cards_count += 1
    return cards, image_cards_count


def parse_baza(
    filename: str,
    file_bytes: Optional[bytes] = None,
    raw_text: Optional[str] = None,
    assume_first_if_unmarked: bool = False,
    image_saver: Optional[ImageSaverFn] = None,
) -> Dict[str, Any]:
    fname_lower = (filename or "baza.txt").lower()
    lines: List[Dict[str, Any]] = []
    joined_text = ""

    try:
        if file_bytes and fname_lower.endswith(".docx"):
            lines = extract_docx_lines(file_bytes, image_saver=image_saver)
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
        return {
            "ok": False,
            "error": "Word (.docx) fayli shikastlangan yoki eski .doc formatda. Iltimos, .docx yoki .txt formatda yuklang.",
        }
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
    cards, img_count = _normalize_card_images(cards)
    if img_count > 0:
        fmt_name = f"{fmt_name} + {img_count} rasmli"
    multi_count = sum(1 for c in cards if len(c["c"]) > 1)
    return {
        "ok": True,
        "format": fmt_name,
        "cards": cards,
        "stats": {
            "total": len(cards),
            "multi_answer": multi_count,
            "single_answer": len(cards) - multi_count,
            "with_images": img_count,
        },
    }
