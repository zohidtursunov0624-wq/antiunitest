import math
import re
from collections import Counter, defaultdict
from typing import Any, Dict, List, Tuple

STOPWORDS = {
    "quyidagilar", "quyidagilardan", "quyidagi", "belgilang", "korsating", "ko'rsating",
    "kiradi", "xususiyatlari", "xususiyatini", "xususiyati", "xossasi", "xossalari",
    "tasir", "ta'sir", "tasiri", "ta'siri", "tasirlari", "ta'sirlari", "qollash",
    "qo'llash", "qollaniladi", "qo'llaniladi", "korsatma", "ko'rsatma", "korsatmalar",
    "ko'rsatmalar", "korsatkichlar", "ko'rsatkichlar", "uchun", "qaysi", "qanday",
    "preparat", "preparatni", "preparatlari", "preparatlar", "dori", "dorilar",
    "dorilarga", "dorilarlarni", "vosita", "vositani", "vositalar", "vositalari",
    "guruh", "guruhi", "guruhidan", "guruxiga", "guruhga", "hosilasi", "hosilalari",
    "mexanizmi", "mexanizmining", "nojoya", "nojo'ya", "farmakologik", "tavsiflanadi",
    "ishlatiladi", "ishlatiladigan", "sanaladi", "hisoblanadi", "togri", "to'g'ri",
    "notogri", "noto'g'ri", "javob", "javobni", "javoblar", "bilan", "bo'lgan",
    "bolgan", "bo'lmagan", "bolmagan", "mumkin", "emas", "ham", "yoki", "va",
    "asosiy", "ikkita", "ikkitasini", "uchta", "tortta", "beshta", "tarkibiy",
    "qismi", "komponentlari", "qarshi", "keltirib", "chiqaradigan", "chiqaradi",
    "kuzatilgan", "kuzatiladigan", "namoyon", "qiladi", "qiladigan", "qiluvchi",
    "bog'liq", "bogliq", "kiruvchi", "ichidan", "qabul", "qilish", "qilishni",
    "qamal", "davolash", "davolashda", "paytida", "darajasi", "holatlar", "sharoitlar",
    "faollik", "faollikni", "faoliyatini", "oshiradi", "kamaytiradi", "pasaytiradi",
    "kuchaytiradi", "rag'batlantiradi", "ragbatlantiradi", "tormozlaydi", "ingibirlaydi",
    "inhibe", "selektiv", "noselektiv", "oddiy", "yuqori", "past", "katta", "kichik",
    "укажите", "выберите", "перечислите", "отметьте", "какой", "какие", "какая",
    "препарат", "препараты", "препаратов", "средство", "средства", "средств",
    "действие", "действия", "эффект", "эффекты", "группа", "группы", "применению",
    "показания", "побочные", "механизм", "свойства", "относится", "относятся",
    "вызывает", "является", "только", "все", "верно", "неверно", "ответ",
}

UZ_SUFFIXES = (
    "larining", "laridan", "lariga", "larida", "larini", "lardan", "larga", "larda",
    "larning", "lari", "lar", "ning", "dagi", "gacha", "lik", "siz", "dan", "ga", "da", "ni",
)

WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁёO'o'G'g'ʻʼ’`-]{3,}")


def _normalize_apos(s: str) -> str:
    return re.sub(r"[ʻʼ’`]", "'", s)


def _stem_uz(word: str) -> str:
    w = _normalize_apos(word.lower()).strip("-'")
    for suf in UZ_SUFFIXES:
        if len(w) > len(suf) + 3 and w.endswith(suf):
            w = w[: -len(suf)]
            break
    return w


def _extract_card_terms(card: Dict[str, Any]) -> Tuple[Counter, Dict[str, str]]:
    clean_q = re.sub(r"\[img:/api/media/\d+\]", " ", str(card.get("q") or ""))
    clean_c = re.sub(r"\[img:/api/media/\d+\]", " ", " ".join(card.get("c", [])))
    text = clean_q + " " + clean_c
    if len(text.split()) < 4 and card.get("w"):
        text += " " + re.sub(r"\[img:/api/media/\d+\]", " ", " ".join(card.get("w", [])))
    counts: Counter = Counter()
    surfaces: Dict[str, Counter] = defaultdict(Counter)

    for raw_tok in WORD_RE.findall(text):
        clean_tok = _normalize_apos(raw_tok).strip("-'")
        low = clean_tok.lower()
        if len(low) < 4 or low in STOPWORDS or low.isdigit():
            continue
        stem = _stem_uz(low)
        if len(stem) < 4 or stem in STOPWORDS:
            continue
        counts[stem] += 1
        surfaces[stem][clean_tok] += 1

    best_surface = {st: surf_cnt.most_common(1)[0][0] for st, surf_cnt in surfaces.items()}
    return counts, best_surface


def _name_topic_from_cards(idx: int, cards: List[Dict[str, Any]], idf: Dict[str, float], surface_map: Dict[str, str]) -> str:
    agg: Counter = Counter()
    doc_freq_in_seg: Counter = Counter()

    for c in cards:
        terms, _ = _extract_card_terms(c)
        for st, cnt in terms.items():
            agg[st] += cnt
            doc_freq_in_seg[st] += 1

    scored = []
    n_seg = max(1, len(cards))
    for st, cnt in agg.items():
        coverage = doc_freq_in_seg[st] / n_seg
        score = (cnt * (0.5 + coverage)) * idf.get(st, 1.0)
        scored.append((score, st))

    scored.sort(reverse=True)
    chosen_labels: List[str] = []
    for _, st in scored:
        surf = surface_map.get(st, st).strip()
        surf_cap = surf[0].upper() + surf[1:] if surf else st.capitalize()
        if not any(surf_cap.lower().startswith(existing.lower()[:5]) for existing in chosen_labels):
            chosen_labels.append(surf_cap)
        if len(chosen_labels) == 3:
            break

    if not chosen_labels:
        return f"{idx}-mavzu ({len(cards)} ta savol)"
    return f"{idx}-mavzu: {', '.join(chosen_labels)}"


def _cosine_dict(v1: Dict[str, float], v2: Dict[str, float]) -> float:
    if not v1 or not v2:
        return 0.0
    if len(v1) > len(v2):
        v1, v2 = v2, v1
    dot = sum(val * v2.get(k, 0.0) for k, val in v1.items())
    if dot <= 0:
        return 0.0
    n1 = math.sqrt(sum(val * val for val in v1.values()))
    n2 = math.sqrt(sum(val * val for val in v2.values()))
    return dot / (n1 * n2) if (n1 and n2) else 0.0


def _segment_sequential_dp(
    cards: List[Dict[str, Any]],
    vecs: List[Dict[str, float]],
    idf: Dict[str, float],
    surface_map: Dict[str, str],
) -> List[Dict[str, Any]]:
    n = len(cards)
    if n <= 22:
        return [{"title": _name_topic_from_cards(1, cards, idf, surface_map), "cards": cards}]

    min_sz = 12 if n >= 36 else max(6, n // 3)
    max_sz = min(45, max(20, n // 2))

    unit_vecs: List[Dict[str, float]] = []
    for v in vecs:
        norm = math.sqrt(sum(val * val for val in v.values()))
        if norm > 0:
            unit_vecs.append({k: val / norm for k, val in v.items()})
        else:
            unit_vecs.append({})

    seg_penalty = 1.35
    dp = [-1e9] * (n + 1)
    prev = [0] * (n + 1)
    dp[0] = 0.0

    for start in range(n):
        if dp[start] < -1e8:
            continue
        sum_vec: Dict[str, float] = defaultdict(float)
        sq_norm = 0.0
        max_end = min(n, start + max_sz)
        for end in range(start + 1, max_end + 1):
            uv = unit_vecs[end - 1]
            for k, val in uv.items():
                old = sum_vec[k]
                new = old + val
                sq_norm += new * new - old * old
                sum_vec[k] = new

            seg_len = end - start
            if seg_len >= min_sz:
                reward = math.sqrt(max(0.0, sq_norm)) - seg_penalty
                cand = dp[start] + reward
                if cand > dp[end]:
                    dp[end] = cand
                    prev[end] = start

    if dp[n] < -1e8:
        chunk = 30
        topics = []
        for idx, i in enumerate(range(0, n, chunk), start=1):
            sub = cards[i : i + chunk]
            topics.append({"title": _name_topic_from_cards(idx, sub, idf, surface_map), "cards": sub})
        return topics

    bounds: List[Tuple[int, int]] = []
    cur = n
    while cur > 0:
        s = prev[cur]
        bounds.append((s, cur))
        cur = s
    bounds.reverse()

    topics = []
    for idx, (s, e) in enumerate(bounds, start=1):
        sub = cards[s:e]
        topics.append({"title": _name_topic_from_cards(idx, sub, idf, surface_map), "cards": sub})
    return topics


def _cluster_non_sequential(
    cards: List[Dict[str, Any]],
    vecs: List[Dict[str, float]],
    idf: Dict[str, float],
    surface_map: Dict[str, str],
) -> List[Dict[str, Any]]:
    n = len(cards)
    k_topics = max(2, min(12, round(n / 25)))

    seeds = [0]
    while len(seeds) < k_topics:
        best_idx = -1
        best_min_sim = 2.0
        for i in range(n):
            if i in seeds:
                continue
            max_sim_to_seed = max(_cosine_dict(vecs[i], vecs[s]) for s in seeds)
            if max_sim_to_seed < best_min_sim:
                best_min_sim = max_sim_to_seed
                best_idx = i
        if best_idx == -1:
            break
        seeds.append(best_idx)

    centroids = [dict(vecs[s]) for s in seeds]
    assignments = [0] * n

    for _ in range(6):
        clusters: List[List[int]] = [[] for _ in range(len(centroids))]
        for i, v in enumerate(vecs):
            best_c = 0
            best_sim = -1.0
            for ci, cent in enumerate(centroids):
                sim = _cosine_dict(v, cent)
                if sim > best_sim:
                    best_sim = sim
                    best_c = ci
            assignments[i] = best_c
            clusters[best_c].append(i)

        new_centroids = []
        for ci, member_indices in enumerate(clusters):
            if not member_indices:
                new_centroids.append(centroids[ci])
                continue
            agg: Dict[str, float] = defaultdict(float)
            for idx_m in member_indices:
                for term, val in vecs[idx_m].items():
                    agg[term] += val
            inv = 1.0 / len(member_indices)
            new_centroids.append({t: val * inv for t, val in agg.items()})
        centroids = new_centroids

    grouped: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    for i, ci in enumerate(assignments):
        grouped[ci].append(cards[i])

    ordered_clusters = [grp for _, grp in sorted(grouped.items(), key=lambda kv: kv[0]) if grp]
    topics = []
    for idx, sub in enumerate(ordered_clusters, start=1):
        topics.append({"title": _name_topic_from_cards(idx, sub, idf, surface_map), "cards": sub})
    return topics


def categorize_cards_into_topics(
    cards: List[Dict[str, Any]],
    mode: str = "auto",
    chunk_size: int = 30,
) -> List[Dict[str, Any]]:
    if not cards:
        return []

    n = len(cards)
    card_terms_list: List[Counter] = []
    global_df: Counter = Counter()
    surface_global: Dict[str, Counter] = defaultdict(Counter)

    for c in cards:
        t_counts, surf = _extract_card_terms(c)
        card_terms_list.append(t_counts)
        for st in t_counts:
            global_df[st] += 1
            surface_global[st][surf[st]] += t_counts[st]

    idf = {
        st: math.log((n + 1.0) / (df + 0.5)) + 1.0
        for st, df in global_df.items()
        if df < n * 0.75
    }
    surface_map = {st: cnt.most_common(1)[0][0] for st, cnt in surface_global.items()}

    vecs: List[Dict[str, float]] = []
    for t_counts in card_terms_list:
        vecs.append({st: cnt * idf[st] for st, cnt in t_counts.items() if st in idf})

    if mode == "single":
        return [{"title": _name_topic_from_cards(1, cards, idf, surface_map), "cards": cards}]

    if mode == "chunk":
        cs = max(5, int(chunk_size or 30))
        topics = []
        for idx, i in enumerate(range(0, n, cs), start=1):
            sub = cards[i : i + cs]
            topics.append({"title": _name_topic_from_cards(idx, sub, idf, surface_map), "cards": sub})
        return topics

    if mode == "cluster":
        return _cluster_non_sequential(cards, vecs, idf, surface_map)

    distinct_sections = []
    sec_groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for c in cards:
        sec = (c.get("section") or "").strip()
        if sec:
            if sec not in distinct_sections:
                distinct_sections.append(sec)
            sec_groups[sec].append(c)

    if len(distinct_sections) >= 2 and sum(len(v) for v in sec_groups.values()) >= n * 0.8:
        topics = []
        unassigned = [c for c in cards if not (c.get("section") or "").strip()]
        if unassigned:
            topics.append({"title": "Kirish savollari", "cards": unassigned})
        for sec in distinct_sections:
            topics.append({"title": sec, "cards": sec_groups[sec]})
        return topics

    if n <= 20:
        return [{"title": _name_topic_from_cards(1, cards, idf, surface_map), "cards": cards}]

    adj_sims = [_cosine_dict(vecs[i], vecs[i + 1]) for i in range(n - 1)]
    far_sims = [_cosine_dict(vecs[i], vecs[(i + n // 2) % n]) for i in range(n)]
    mean_adj = sum(adj_sims) / max(1, len(adj_sims))
    mean_far = sum(far_sims) / max(1, len(far_sims))

    if mean_adj >= mean_far * 1.15:
        return _segment_sequential_dp(cards, vecs, idf, surface_map)
    return _cluster_non_sequential(cards, vecs, idf, surface_map)
