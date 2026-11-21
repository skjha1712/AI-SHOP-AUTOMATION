"""Turns a messy Hinglish / English message into a validated structured intent.

Primary path: LLM with JSON output, given the product catalog.
Fallback path: deterministic rule parser (works offline, used when no LLM key
is configured or the LLM fails twice).
"""
import logging
import re
from dataclasses import asdict, dataclass, field

from . import catalog
from .config import settings
from .db import all_products
from .llm import LLMError, chat_json

log = logging.getLogger(__name__)

INTENTS = {"order", "refund", "discount", "payment_claim", "greeting", "yes", "no", "other"}


@dataclass
class Parsed:
    intent: str = "other"
    items: list[dict] = field(default_factory=list)       # {sku, qty, said}
    unknown: list[str] = field(default_factory=list)      # item phrases we could not map
    ambiguous: list[dict] = field(default_factory=list)   # {said, options:[sku,...]}
    payment_terms: dict = field(default_factory=lambda: {"type": "unknown", "days": None})
    order_ref: int | None = None
    discount_pct: float | None = None
    confidence: float = 0.0
    clarification_question: str | None = None
    parser: str = "rules"

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def needs_clarification(self) -> bool:
        return bool(self.unknown or self.ambiguous) or self.confidence < settings.confidence_threshold


# --------------------------------------------------------------------------- rules

NUM_WORDS = {
    "ek": 1, "one": 1, "a": 1, "an": 1, "do": 2, "two": 2, "teen": 3, "tin": 3, "three": 3,
    "char": 4, "chaar": 4, "four": 4, "panch": 5, "paanch": 5, "paach": 5, "five": 5,
    "che": 6, "chhe": 6, "chheh": 6, "six": 6, "saat": 7, "seven": 7, "aath": 8, "eight": 8,
    "nau": 9, "nine": 9, "das": 10, "ten": 10, "barah": 12, "baarah": 12, "twelve": 12,
    "pandrah": 15, "bees": 20, "twenty": 20, "aadha": 0.5, "adha": 0.5, "aadhा": 0.5, "half": 0.5,
    "dedh": 1.5, "dhed": 1.5, "dhai": 2.5, "dhaai": 2.5, "dozen": 12, "darjan": 12, "pav": 0.25, "paav": 0.25,
}
UNIT_WORDS = {
    "kg": "kg", "kgs": "kg", "kilo": "kg", "kilos": "kg", "kilogram": "kg", "kilograms": "kg",
    "g": "g", "gm": "g", "gms": "g", "gram": "g", "grams": "g", "gram.": "g",
    "l": "l", "ltr": "l", "litre": "l", "liter": "l", "litres": "l", "liters": "l",
    "ml": "ml", "dozen": "dozen", "darjan": "dozen",
    "packet": "unit", "packets": "unit", "pkt": "unit", "pkts": "unit", "pack": "unit", "packs": "unit",
    "piece": "unit", "pieces": "unit", "pc": "unit", "pcs": "unit", "bottle": "unit", "bottles": "unit",
    "tin": "unit", "jar": "unit", "pouch": "unit", "tube": "unit", "bar": "unit", "dabba": "unit", "box": "unit",
}
FILLER = set("""
bhaiya bhaiyya bhai bhaisahab ji sir madam please pls plz kindly bhej bhejo bhejna bhejdo bhijwa bhijwado
dena dedo de do dijiye dijie chahiye chaiye chahie send deliver mujhe hume humein hamein mere mera ghar ko
ka ki ke aur and bhi also jaldi abhi aaj sham shaam subah tak wala wali wale woh vo wo ye yeh order karna
kar karo hai h hain the of me mein se with plus naya new add brother kindly i want need give us my to
can you get some thoda thodi sa hi hii hello hey namaste namaskar salaam good morning evening
""".split())
PAYMENT_HINTS = re.compile(r"\b(payment|paisa|paise|pay|udhaar|udhar|credit|baad me|baad mein|later|kal|parso|"
                           r"agle hafte|next week|tomorrow|month end|mahine|cash|upi|gpay|paytm|phonepe)\b")
SPLIT_RE = re.compile(r"\s*(?:,|\n|;|\+|&|\baur\b|\band\b|\bplus\b|\btatha\b)\s*")

REFUND_RE = re.compile(r"\b(refund|return|wapas|vapas|wapis|paise? wapas|money back|kharab|expired|toota|tuta|damaged|galat)\b")
DISCOUNT_RE = re.compile(r"\b(discount|chhoot|chhut|chut|sasta|kam karo|kam kar do|rate kam|price kam|kam kijiye|offer|concession)\b")
PAID_RE = re.compile(r"\b(paid|pay kar diya|payment kar diya|payment ho gaya|payment done|paise bhej diye|paisa bhej diya|"
                     r"bhej diya payment|transfer kar diya|transferred|de diya|de diye|chuka diya|kar diya payment|payment bhej di)\b")
YES_RE = re.compile(r"^\s*(haan|han|ha|haa|yes|y|ok|okay|ji haan|ji|bilkul|sahi|haan ji|same|confirm|theek hai|thik hai)\s*[.!]*\s*$")
NO_RE = re.compile(r"^\s*(nahi|nahin|nai|na|no|n|mat|cancel|galti se|nope|nahi chahiye)\s*[.!]*\s*$")
GREETING_RE = re.compile(r"^\s*(hi+|hello|hey|namaste|namaskar|ram ram|salaam|good (morning|evening|afternoon))\b")


def _payment_terms(text: str) -> dict:
    t = catalog.norm(text)
    if re.search(r"\b(parso|day after tomorrow)\b", t):
        return {"type": "credit", "days": 2}
    if re.search(r"\b(kal|tomorrow)\b", t):
        return {"type": "credit", "days": 1}
    if re.search(r"\b(agle hafte|next week|hafte me)\b", t):
        return {"type": "credit", "days": 7}
    if re.search(r"\b(month end|mahine|salary)\b", t):
        return {"type": "credit", "days": 30}
    if re.search(r"\b(udhaar|udhar|credit|baad me|baad mein|later)\b", t):
        return {"type": "credit", "days": None}
    if re.search(r"\b(cash|upi|gpay|paytm|phonepe|abhi pay|turant)\b", t):
        return {"type": "immediate", "days": 0}
    return {"type": "unknown", "days": None}


def _qty_from(segment: str, alias_start: int, alias_end: int) -> tuple[float, str | None]:
    """Find quantity + unit near the product mention in a segment."""
    before, after = segment[:alias_start], segment[alias_end:]
    num_re = re.compile(r"(\d+(?:\.\d+)?)\s*([a-z.]+)?")
    for part, is_before in ((before, True), (after, False)):
        m = list(num_re.finditer(part))
        if m:
            hit = m[-1] if is_before else m[0]
            qty = float(hit.group(1))
            unit = UNIT_WORDS.get((hit.group(2) or "").strip("."))
            if unit is None and hit.group(2) is None:
                nxt = part[hit.end():].split()
                unit = UNIT_WORDS.get(nxt[0]) if nxt else None
            return qty, unit
    # number words, only before the item ("do" after the item means "give")
    words = before.split()
    qty, unit = None, None
    for i, w in enumerate(words):
        if w in NUM_WORDS and not (w in {"a", "an"} and qty is not None):
            val = NUM_WORDS[w]
            if w in {"dozen", "darjan"}:
                qty = (qty or 1) * 12
            elif w in {"pav", "paav"}:
                qty, unit = 0.25, "kg"
            else:
                qty = val if qty is None else qty
        elif w in UNIT_WORDS and unit is None:
            unit = UNIT_WORDS[w]
    if qty is None:
        for w in after.split()[:3]:
            if w in UNIT_WORDS and unit is None:
                unit = UNIT_WORDS[w]
    return (qty if qty is not None else 1.0), unit


def convert_qty(qty: float, unit: str | None, product: dict) -> float:
    """Convert customer quantity (e.g. 500 g) into the product's selling units."""
    if unit == "dozen":
        qty, unit = qty * 12, None
    base = None
    if unit in {"kg", "g"}:
        base = qty if unit == "kg" else qty / 1000
        if product["measure"] != "kg":
            base = None
    elif unit in {"l", "ml"}:
        base = qty if unit == "l" else qty / 1000
        if product["measure"] != "l":
            base = None
    if base is not None and product["measure_qty"]:
        qty = base / product["measure_qty"]
    if not product["loose"]:
        qty = max(1, round(qty))
    return round(qty, 3)


def _leftover_is_substantive(text: str) -> bool:
    words = [w for w in re.findall(r"[a-z']+", text) if w not in FILLER and w not in NUM_WORDS and w not in UNIT_WORDS]
    return any(len(w) > 2 for w in words)


def rule_parse(text: str, products: list[dict] | None = None) -> Parsed:
    products = products if products is not None else all_products()
    t = catalog.norm(text)
    p = Parsed(parser="rules", payment_terms=_payment_terms(t))
    m = re.search(r"(?:order|#)\s*(?:no\.?|number)?\s*#?\s*(\d+)", t)
    if m:
        p.order_ref = int(m.group(1))

    if YES_RE.match(t):
        p.intent, p.confidence = "yes", 0.95
        return p
    if NO_RE.match(t):
        p.intent, p.confidence = "no", 0.95
        return p
    if REFUND_RE.search(t):
        p.intent, p.confidence = "refund", 0.85
        return p
    if DISCOUNT_RE.search(t):
        p.intent, p.confidence = "discount", 0.85
        pm = re.search(r"(\d+(?:\.\d+)?)\s*(%|percent|pratishat|takka)", text.lower())
        if pm:
            p.discount_pct = float(pm.group(1))
        return p
    if PAID_RE.search(t):
        p.intent, p.confidence = "payment_claim", 0.9
        return p

    exact_hits = 0
    for seg in filter(None, SPLIT_RE.split(t)):
        hits = catalog.find_alias_matches(seg, products)
        if hits:
            for i, (s, e, prod) in enumerate(hits):
                # quantity is looked for between the previous and next product mention
                lo = hits[i - 1][1] if i else 0
                hi = hits[i + 1][0] if i + 1 < len(hits) else len(seg)
                sub = seg[lo:hi]
                qty, unit = _qty_from(sub, s - lo, e - lo)
                p.items.append({"sku": prod["sku"], "qty": convert_qty(qty, unit, prod), "said": seg[s:e]})
                exact_hits += 1
            continue
        cat = catalog.category_in(seg)
        if cat:
            opts = catalog.products_in_category(cat, products)
            p.ambiguous.append({"said": seg, "options": [o["sku"] for o in opts]})
            continue
        if PAYMENT_HINTS.search(seg) or not _leftover_is_substantive(seg):
            continue
        # try fuzzy match on the meaningful words (typos like "magii")
        words = [w for w in re.findall(r"[a-z'-]+", seg) if w not in FILLER and w not in NUM_WORDS and w not in UNIT_WORDS]
        cand = " ".join(words)
        prod, score = catalog.fuzzy_match(cand, products) if cand else (None, 0)
        if prod is None:
            for w in words:
                prod, score = catalog.fuzzy_match(w, products)
                if prod:
                    cand = w
                    break
        if prod:
            idx = seg.find(cand.split()[0]) if cand else 0
            qty, unit = _qty_from(seg, max(idx, 0), max(idx, 0) + len(cand))
            p.items.append({"sku": prod["sku"], "qty": convert_qty(qty, unit, prod), "said": cand})
        else:
            p.unknown.append(seg)

    if p.items or p.ambiguous or p.unknown:
        p.intent = "order"
        fuzzy = len(p.items) - exact_hits
        p.confidence = 0.92 - 0.12 * fuzzy - 0.3 * (len(p.unknown) + len(p.ambiguous))
        p.confidence = max(0.1, min(0.95, p.confidence))
    elif GREETING_RE.match(t):
        p.intent, p.confidence = "greeting", 0.9
    else:
        p.intent, p.confidence = "other", 0.4
    _merge_duplicate_items(p)
    return p


def _merge_duplicate_items(p: Parsed) -> None:
    merged: dict[str, dict] = {}
    for it in p.items:
        if it["sku"] in merged:
            merged[it["sku"]]["qty"] += it["qty"]
        else:
            merged[it["sku"]] = dict(it)
    p.items = list(merged.values())


# --------------------------------------------------------------------------- LLM

SYSTEM_PROMPT = """You are the order parser for an Indian kirana (grocery) shop that takes orders on WhatsApp.
Customers write in Hinglish (Hindi in Roman script), Hindi, English or a mix, often with typos.
Map every item the customer wants to exactly one SKU from the catalog below.

CATALOG (sku | name | aliases | selling unit | pack size | loose?):
{catalog}

Return ONLY a JSON object with this shape:
{{
  "intent": "order" | "refund" | "discount" | "payment_claim" | "greeting" | "yes" | "no" | "other",
  "items": [{{"sku": "<SKU from catalog or null>", "said": "<customer's words>", "qty": <number in the product's selling unit>}}],
  "payment_terms": {{"type": "immediate" | "credit" | "unknown", "days": <int or null>}},
  "order_ref": <order number the customer refers to, or null>,
  "discount_pct": <percent asked for, or null>,
  "confidence": <0.0 - 1.0, how sure you are that items and quantities are exactly right>,
  "clarification_question": "<short polite Hinglish question if anything is unclear, else null>"
}}

Rules:
- qty must be in the product's selling unit. Convert: "2 kilo atta" with atta sold per kg -> 2; "500 gram besan" with a 500 g pack -> 1;
  "ek darjan ande" (eggs per piece) -> 12; "aadha kilo cheeni" -> 0.5. Hindi numbers: ek=1, do=2, teen=3, char=4, paanch=5, aadha=0.5, dedh=1.5, dhai=2.5.
  "do" at the end of a sentence ("bhej do") means "give", not 2. No quantity mentioned -> 1.
- If an item is not in the catalog, set sku to null. If the customer is vague and several SKUs fit (e.g. "biscuit", "dal", "tel"),
  set sku to null and ask which one in clarification_question, listing the options. Never guess.
- payment_terms: "payment kal karunga" -> credit, 1 day; "parso" -> 2; "udhaar"/"baad mein" -> credit, null days; "cash"/"UPI abhi" -> immediate.
- intent "refund" for return/refund/money back/damaged item complaints, "discount" for asking a lower price or discount,
  "payment_claim" when they say they have paid, "yes"/"no" for short confirmations like "haan"/"nahi".
- Lower the confidence when quantities or products are uncertain.

Examples:
"Bhaiya 2 kilo atta, ek Amul butter aur 5 Maggi bhej do, payment kal karunga" ->
{{"intent":"order","items":[{{"sku":"ATTA","said":"2 kilo atta","qty":2}},{{"sku":"BUTTER","said":"ek Amul butter","qty":1}},{{"sku":"MAGGI","said":"5 Maggi","qty":5}}],"payment_terms":{{"type":"credit","days":1}},"order_ref":null,"discount_pct":null,"confidence":0.95,"clarification_question":null}}
"woh wala biscuit bhej do" ->
{{"intent":"order","items":[{{"sku":null,"said":"woh wala biscuit","qty":1}}],"payment_terms":{{"type":"unknown","days":null}},"order_ref":null,"discount_pct":null,"confidence":0.3,"clarification_question":"Kaunsa biscuit chahiye? Parle-G, Good Day ya Marie Gold?"}}
"kal wala order kharab nikla, paise wapas karo" ->
{{"intent":"refund","items":[],"payment_terms":{{"type":"unknown","days":null}},"order_ref":null,"discount_pct":null,"confidence":0.9,"clarification_question":null}}
"""


def _catalog_lines(products: list[dict]) -> str:
    lines = []
    for p in products:
        size = f"{p['measure_qty']:g} {p['measure']}" if p["measure"] and p["measure_qty"] else "-"
        lines.append(f"{p['sku']} | {p['name']} | {p['aliases']} | {p['unit']} | {size} | {'yes' if p['loose'] else 'no'}")
    return "\n".join(lines)


def validate_llm(data: dict, products: list[dict]) -> Parsed:
    """Validate and normalise the LLM JSON. Raises ValueError on a bad shape."""
    if not isinstance(data, dict):
        raise ValueError("not an object")
    intent = str(data.get("intent", "other")).lower()
    if intent not in INTENTS:
        intent = "other"
    p = Parsed(parser="llm", intent=intent)
    try:
        p.confidence = max(0.0, min(1.0, float(data.get("confidence", 0.5))))
    except (TypeError, ValueError):
        p.confidence = 0.5
    terms = data.get("payment_terms") or {}
    if isinstance(terms, dict):
        ttype = terms.get("type") if terms.get("type") in {"immediate", "credit", "unknown"} else "unknown"
        days = terms.get("days")
        p.payment_terms = {"type": ttype, "days": int(days) if isinstance(days, (int, float)) else None}
    if isinstance(data.get("order_ref"), (int, float)):
        p.order_ref = int(data["order_ref"])
    if isinstance(data.get("discount_pct"), (int, float)):
        p.discount_pct = float(data["discount_pct"])
    q = data.get("clarification_question")
    p.clarification_question = q.strip() if isinstance(q, str) and q.strip() else None

    items = data.get("items") or []
    if not isinstance(items, list):
        raise ValueError("items must be a list")
    for it in items:
        if not isinstance(it, dict):
            raise ValueError("item must be an object")
        said = str(it.get("said") or it.get("product") or "").strip()
        prod = catalog.by_sku(it.get("sku"), products)
        try:
            qty = float(it.get("qty", 1) or 1)
        except (TypeError, ValueError):
            qty = 0
        if prod is None:
            cat = catalog.category_in(said)
            if cat:
                p.ambiguous.append({"said": said, "options": [o["sku"] for o in catalog.products_in_category(cat, products)]})
            else:
                p.unknown.append(said or "?")
            continue
        if qty <= 0 or qty > 1000:
            p.unknown.append(said or prod["name"])
            continue
        if not prod["loose"]:
            qty = max(1, round(qty))
        p.items.append({"sku": prod["sku"], "qty": round(qty, 3), "said": said})
    if p.intent == "order" and not (p.items or p.unknown or p.ambiguous):
        p.intent = "other"
    _merge_duplicate_items(p)
    return p


def llm_parse(text: str, products: list[dict]) -> Parsed:
    system = SYSTEM_PROMPT.format(catalog=_catalog_lines(products))
    last_err = None
    for attempt in range(2):  # validate and retry once
        try:
            user = text if attempt == 0 else (
                f"{text}\n\n(Your previous answer was invalid: {last_err}. Reply with valid JSON only.)")
            return validate_llm(chat_json(system, user), products)
        except (LLMError, ValueError) as e:
            last_err = e
            log.warning("LLM parse attempt %d failed: %s", attempt + 1, e)
    raise LLMError(str(last_err))


def parse_message(text: str) -> Parsed:
    products = all_products()
    rules = rule_parse(text, products)
    # Short confirmations never need an LLM round-trip.
    if rules.intent in {"yes", "no"}:
        return rules
    if settings.llm is not None:
        try:
            return llm_parse(text, products)
        except LLMError as e:
            log.error("LLM unavailable, using rule parser: %s", e)
    return rules
