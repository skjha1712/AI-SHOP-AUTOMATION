"""Parsing accuracy on the 30-message Hinglish test set.

    python scripts/eval_parser.py            # uses the configured LLM (falls back to rules)
    python scripts/eval_parser.py --rules    # offline rule parser only
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend.db import all_products, init_db  # noqa: E402
from backend.parser import parse_message, rule_parse  # noqa: E402
from backend.seed import seed  # noqa: E402


def correct(case: dict, p) -> bool:
    if p.intent != case["intent"]:
        return False
    if case.get("clarify"):
        return p.needs_clarification
    got = {i["sku"]: round(float(i["qty"]), 3) for i in p.items}
    want = {k: float(v) for k, v in case["items"].items()}
    return got == want and not p.needs_clarification


def main() -> None:
    init_db()
    seed()
    rules_only = "--rules" in sys.argv
    products = all_products()
    cases = json.loads((Path(__file__).resolve().parent.parent / "eval" / "hinglish_testset.json").read_text())
    ok, t0, parser_used = 0, time.time(), set()
    for c in cases:
        p = rule_parse(c["text"], products) if rules_only else parse_message(c["text"])
        parser_used.add(p.parser)
        good = correct(c, p)
        ok += good
        mark = "PASS" if good else "FAIL"
        items = {i["sku"]: i["qty"] for i in p.items}
        print(f"[{mark}] {c['text'][:60]:<60} -> {p.intent} {items} conf={p.confidence:.2f}"
              + ("" if good else f"  (expected {c['intent']} {c['items']})"))
    n = len(cases)
    print(f"\nAccuracy: {ok}/{n} = {100 * ok / n:.0f}%  | parser: {', '.join(sorted(parser_used))} "
          f"| {(time.time() - t0) / n:.2f}s per message")


if __name__ == "__main__":
    main()
