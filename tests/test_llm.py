"""The model's cost: the sum is right, and every paid call is counted."""

import pytest
from langchain_core.messages import AIMessage
from langchain_google_genai.chat_models import GoogleRateLimitError

from app import llm
from tests.helpers import audit_lines, new_case


def reply(input_tokens: int, output_tokens: int) -> AIMessage:
    return AIMessage(content="", usage_metadata={
        "input_tokens": input_tokens, "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens})


def test_input_and_output_tokens_have_their_own_price(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    used = llm.usage_of(reply(1_000_000, 100_000))
    assert used["cost_usd"] == 0.55  # 0.30 for input + 0.25 for output
    monkeypatch.setenv("GEMINI_MODEL", "a-model-without-a-price")
    assert llm.usage_of(reply(1_000_000, 100_000))["cost_usd"] is None


class TalkingModel:
    """Stands in for Gemini: the call is paid for, but it answers with words only."""

    def __init__(self, **settings):
        pass

    def bind_tools(self, tools, tool_choice):
        return self

    def invoke(self, messages):
        return reply(1200, 30)


def test_a_rate_limit_is_waited_out_at_most_twice(monkeypatch):
    tries, waits = [], []

    class BusyModel(TalkingModel):
        def invoke(self, messages):
            tries.append(1)
            raise GoogleRateLimitError("too many requests")

    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setattr(llm, "ChatGoogleGenerativeAI", BusyModel)
    monkeypatch.setattr(llm.time, "sleep", waits.append)
    with pytest.raises(GoogleRateLimitError):
        llm.next_step([], [], finish_only=True)
    assert len(tries) == 3 and waits == [20, 40]

    tries.clear()
    with pytest.raises(GoogleRateLimitError):  # no time left: fail at once, no wait
        llm.next_step([], [], True, deadline=0)
    assert len(tries) == 1 and waits == [20, 40]


def test_an_unreadable_reply_is_still_counted(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setattr(llm, "ChatGoogleGenerativeAI", TalkingModel)

    case = new_case()
    assert case["status"] == "escalated" and case["proposal"] is None
    assert "model: the reply could not be read" in case["decision"]["reasons"]
    calls = [line for line in audit_lines(case["case_id"]) if line["event"] == "model_call"]
    assert [call["detail"]["input_tokens"] for call in calls] == [1200]
