"""The model's cost: the sum is right, and every paid call is counted."""

import httpx2  # the HTTP library the openai package uses
import pytest
from langchain_core.messages import AIMessage
from openai import RateLimitError

from app import llm
from tests.helpers import audit_lines, new_case


def use_custom_provider(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "custom")
    monkeypatch.setenv("LLM_BASE_URL", "http://provider.invalid/v1")
    monkeypatch.setenv("LLM_MODEL", "cc/claude-haiku-5-5")
    monkeypatch.setenv("LLM_API_KEY", "test-key")


def reply(input_tokens: int, output_tokens: int) -> AIMessage:
    return AIMessage(content="", usage_metadata={
        "input_tokens": input_tokens, "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens})


def test_input_and_output_tokens_have_their_own_price(monkeypatch):
    use_custom_provider(monkeypatch)
    used = llm.usage_of(reply(1_000_000, 100_000))
    assert used["cost_usd"] == 0.15  # 0.10 for input + 0.05 for output
    monkeypatch.setenv("LLM_MODEL", "a-model-without-a-price")
    assert llm.usage_of(reply(1_000_000, 100_000))["cost_usd"] is None


class TalkingModel:
    """Stands in for the model: the call is paid for, but it answers with words only."""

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
            request = httpx2.Request("POST", "http://provider.invalid/v1")
            response = httpx2.Response(429, request=request)
            raise RateLimitError("too many requests", response=response, body=None)

    use_custom_provider(monkeypatch)
    monkeypatch.setattr(llm, "ChatOpenAI", BusyModel)
    monkeypatch.setattr(llm.time, "sleep", waits.append)
    with pytest.raises(RateLimitError):
        llm.next_step([], [], finish_only=True)
    assert len(tries) == 3 and waits == [20, 40]

    tries.clear()
    with pytest.raises(RateLimitError):  # no time left: fail at once, no wait
        llm.next_step([], [], True, deadline=0)
    assert len(tries) == 1 and waits == [20, 40]


def test_an_unreadable_reply_is_asked_for_once_more_and_counted(monkeypatch):
    use_custom_provider(monkeypatch)
    monkeypatch.setattr(llm, "ChatOpenAI", TalkingModel)

    case = new_case()
    assert case["status"] == "escalated" and case["proposal"] is None
    assert "model: the reply could not be read" in case["decision"]["reasons"]
    calls = [line for line in audit_lines(case["case_id"]) if line["event"] == "model_call"]
    assert [call["detail"]["input_tokens"] for call in calls] == [1200, 1200]


@pytest.mark.parametrize("bad", [
    AIMessage(content="It is slow."),
    AIMessage(content="", tool_calls=[
        {"name": "Diagnosis", "args": {"diagnosis": "slow"}, "id": "1"}]),
])
def test_one_unreadable_reply_does_not_end_the_case(monkeypatch, bad):
    replies, shown, real = [bad], [], llm.next_step

    def next_step(messages, *rest):
        shown.append(str(messages[-1].content))
        return replies.pop() if replies else real(messages, *rest)

    monkeypatch.setattr(llm, "next_step", next_step)
    case = new_case()
    assert case["status"] == "awaiting_approval" and case["proposal"]
    assert "could not be read" in shown[1]


@pytest.mark.parametrize("name", ["LLM_BASE_URL", "LLM_API_KEY"])
def test_without_an_address_or_key_nothing_is_sent(monkeypatch, name):
    use_custom_provider(monkeypatch)
    monkeypatch.setenv(name, "")
    with pytest.raises(ValueError):
        llm.next_step([], [], finish_only=True)


def test_the_last_turn_names_the_answer_tool(monkeypatch):
    choices = []

    class NotingModel(TalkingModel):
        def bind_tools(self, tools, tool_choice):
            choices.append(tool_choice)
            return self

    use_custom_provider(monkeypatch)
    monkeypatch.setattr(llm, "ChatOpenAI", NotingModel)
    llm.next_step([], [], finish_only=False)
    llm.next_step([], [], finish_only=True)
    assert choices == ["any", "Diagnosis"]
