"""Product lookup: maps messy Hinglish/English item words to catalog products."""
import re
from difflib import SequenceMatcher

from .db import all_products

CATEGORY_WORDS = {
    "biscuit": "biscuit", "biscuits": "biscuit", "biskut": "biscuit", "biscut": "biscuit", "cookies": "biscuit",
    "dal": "dal", "daal": "dal", "dhal": "dal", "lentil": "dal", "lentils": "dal", "pulses": "dal",
    "tel": "oil", "oil": "oil", "cooking oil": "oil",
}


def norm(text: str) -> str:
    text = text.lower().replace("’", "'")
    text = re.sub(r"[^\w\s'.-]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def aliases_of(p: dict) -> list[str]:
    names = [a.strip() for a in p["aliases"].split(",") if a.strip()]
    return names + [norm(p["name"])]


def _pattern(alias: str) -> re.Pattern:
    return re.compile(r"(?<![\w])" + re.escape(alias) + r"(?![\w])")


def find_alias_matches(text: str, products: list[dict] | None = None) -> list[tuple[int, int, dict]]:
    """All non-overlapping exact alias hits in text, longest alias first. Returns (start, end, product)."""
    products = products if products is not None else all_products()
    text = norm(text)
    candidates = []
    for p in products:
        for a in aliases_of(p):
            for m in _pattern(a).finditer(text):
                candidates.append((m.start(), m.end(), p))
    candidates.sort(key=lambda c: (-(c[1] - c[0]), c[0]))
    taken: list[tuple[int, int, dict]] = []
    for s, e, p in candidates:
        if all(e <= ts or s >= te for ts, te, _ in taken):
            taken.append((s, e, p))
    return sorted(taken, key=lambda c: c[0])


def fuzzy_match(word: str, products: list[dict] | None = None, cutoff: float = 0.82) -> tuple[dict | None, float]:
    """Best fuzzy match for a typo like 'magii' or 'parlee g'."""
    products = products if products is not None else all_products()
    word = norm(word)
    best, best_score = None, 0.0
    for p in products:
        for a in aliases_of(p):
            score = SequenceMatcher(None, word, a).ratio()
            if score > best_score:
                best, best_score = p, score
    return (best, best_score) if best_score >= cutoff else (None, best_score)


def category_in(text: str) -> str | None:
    t = norm(text)
    for word, cat in sorted(CATEGORY_WORDS.items(), key=lambda kv: -len(kv[0])):
        if _pattern(word).search(t):
            return cat
    return None


def products_in_category(cat: str, products: list[dict] | None = None) -> list[dict]:
    products = products if products is not None else all_products()
    return [p for p in products if p["category"] == cat]


def by_sku(sku: str | None, products: list[dict] | None = None) -> dict | None:
    if not sku:
        return None
    products = products if products is not None else all_products()
    sku = sku.strip().upper()
    return next((p for p in products if p["sku"] == sku), None)
