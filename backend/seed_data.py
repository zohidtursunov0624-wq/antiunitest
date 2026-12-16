import os
from database import ensure_db_ready, get_db, save_deck_with_topics
from parser import parse_baza
from topic_engine import categorize_cards_into_topics

_SEEDED_CHECKED = False


def seed_initial_public_deck() -> None:
    global _SEEDED_CHECKED
    if _SEEDED_CHECKED:
        return
    ensure_db_ready()

    db = get_db()
    try:
        existing = db.fetchone("SELECT COUNT(*) AS cnt FROM decks")
        if existing and int(existing["cnt"]) > 0:
            _SEEDED_CHECKED = True
            return
        admin = db.fetchone("SELECT id FROM users WHERE is_admin = 1 ORDER BY id ASC LIMIT 1")
        if not admin:
            return
        admin_id = admin["id"]
    finally:
        db.close()

    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sample_txt = os.path.join(repo_root, "sample_baza", "farmakologiya_121.txt")

    if os.path.isfile(sample_txt):
        with open(sample_txt, "r", encoding="utf-8") as f:
            raw = f.read()
        parsed = parse_baza("farmakologiya_121.txt", raw_text=raw)
        if parsed.get("ok") and parsed.get("cards"):
            topics = categorize_cards_into_topics(parsed["cards"], mode="auto")
            save_deck_with_topics(
                owner_id=admin_id,
                title="Farmakologiya: Markaziy asab tizimi vositalari (121 savol)",
                subject="Farmakologiya",
                description="Neyroleptiklar, trankvilizatorlar, sedativlar, psixostimulyatorlar, analeptiklar, antidepressantlar va nootroplar bo'yicha 1–5 javobli test bazasi.",
                is_public=True,
                source_format=parsed["format"],
                topics_payload=topics,
            )
    _SEEDED_CHECKED = True
