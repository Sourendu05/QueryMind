"""The model's cost: the sum is right, and every paid call is counted."""

from types import SimpleNamespace

from app import llm
from tests.helpers import audit_lines, new_case


def test_input_and_output_tokens_have_their_own_price(monkeypatch):
    tokens = {"input_tokens": 1_000_000, "output_tokens": 100_000}
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    assert llm._usage(tokens)["cost_usd"] == 0.55  # 0.30 for input + 0.25 for output
    monkeypatch.setenv("GEMINI_MODEL", "a-model-without-a-price")
    assert llm._usage(tokens)["cost_usd"] is None


class UnreadableModel:
    """Stands in for Gemini: the call is paid for, but the answer cannot be read."""

    def __init__(self, **settings):
        pass

    def with_structured_output(self, schema, include_raw):
        return self

    def invoke(self, messages):
        raw = SimpleNamespace(usage_metadata={"input_tokens": 1200, "output_tokens": 30})
        return {"parsed": None, "raw": raw}


def test_an_unreadable_reply_is_still_counted(monkeypatch):
    monkeypatch.setattr(llm, "ChatGoogleGenerativeAI", UnreadableModel)
    monkeypatch.setattr(llm, "diagnose", llm._gemini_diagnosis)

    case = new_case()
    assert case["status"] == "escalated" and case["proposal"] is None
    assert "model: the reply could not be read" in case["decision"]["reasons"]
    calls = [line for line in audit_lines(case["case_id"]) if line["event"] == "model_call"]
    assert [call["detail"]["input_tokens"] for call in calls] == [1200]
