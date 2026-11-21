from backend import parser
from backend.config import settings
from backend.llm import LLMError, extract_json


def test_llm_output_is_validated(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "openai")
    monkeypatch.setattr(settings, "llm_api_key", "x")
    monkeypatch.setattr(parser, "chat_json", lambda s, u: {
        "intent": "order", "confidence": 0.9, "payment_terms": {"type": "credit", "days": 1},
        "items": [{"sku": "butter", "said": "amul ka makkhan", "qty": 2},
                  {"sku": "NOT-A-SKU", "said": "pizza", "qty": 1},
                  {"sku": None, "said": "biscuit", "qty": 1}]})
    p = parser.parse_message("Amul ka makkhan 2, pizza aur biscuit")
    assert p.parser == "llm"
    assert p.items == [{"sku": "BUTTER", "qty": 2, "said": "amul ka makkhan"}]
    assert p.unknown == ["pizza"] and p.ambiguous[0]["said"] == "biscuit"
    assert p.needs_clarification


def test_llm_broken_json_retries_then_falls_back_to_rules(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "openai")
    monkeypatch.setattr(settings, "llm_api_key", "x")
    calls = []

    def bad(s, u):
        calls.append(u)
        raise LLMError("not json")
    monkeypatch.setattr(parser, "chat_json", bad)
    p = parser.parse_message("2 kilo atta")
    assert len(calls) == 2 and p.parser == "rules" and p.items[0]["sku"] == "ATTA"


def test_extract_json_handles_fences_and_think_tags():
    assert extract_json('<think>hmm</think>```json\n{"a": 1}\n```') == {"a": 1}
