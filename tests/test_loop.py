import json

import pytest
from pydantic import BaseModel
from test_chat import FakeModel

from fixcrew.agents import CoderAnswer
from fixcrew.loop import Rejected, Tool, plain_schema, run_loop
from fixcrew.ports import ServiceError


class Answer(BaseModel):
    text: str


def echo(value="x"):
    return f"echo {value}"


ECHO = Tool("echo", "Repeat", {"value": {"type": "string"}}, echo, ("value",))


def loop(model, answer_type=Answer, **options):
    return run_loop(model, "coder", "system", "request", answer_type, **options)


def last_message(model):
    return model.requests[-1][1][-1]["content"]


def test_tools_are_used_until_the_answer_is_handed_in():
    model = FakeModel(("echo", {"value": "a", "unknown": 1}), ("submit", {"text": "done"}))
    result = loop(model, tools=[ECHO])
    assert result.value.text == "done" and result.tokens == 20
    assert last_message(model) == "echo a"


def test_nested_json_in_a_text_is_understood():
    answer = {
        "changes": json.dumps([{"path": "a.py", "old": "a", "new": "b"}]),
        "reasoning": "r",
        "pros": json.dumps(["small"]),
    }
    value = loop(FakeModel(("submit", answer)), CoderAnswer).value
    assert value.changes[0].path == "a.py" and value.pros == ["small"]


def test_wrong_answers_are_explained_to_the_model():
    model = FakeModel(("submit", {"txt": 1}), ("submit", {"text": "ok"}))
    assert loop(model).value.text == "ok"
    assert "text: Field required" in last_message(model)


def test_an_answer_written_as_text_is_accepted():
    assert loop(FakeModel('Here it is:\n```json\n{"text": "ok"}\n```')).value.text == "ok"


def test_checks_can_reject_an_answer():
    def check(answer):
        if answer.text != "good":
            raise Rejected("not good")

    model = FakeModel(("submit", {"text": "bad"}), ("submit", {"text": "good"}))
    assert loop(model, check=check).value.text == "good"
    assert "not good" in last_message(model)


def test_research_ends_when_the_steps_are_used_up():
    model = FakeModel(*[("echo", {})] * 3, ("submit", {"text": "late"}))
    assert loop(model, tools=[ECHO], max_steps=3).value.text == "late"
    assert "budget" in last_message(model) and "still:\nrequest" in last_message(model)
    options = model.requests[-1][2]
    assert [tool["function"]["name"] for tool in options["tools"]] == ["submit"]


def test_a_model_that_never_answers_is_an_error():
    with pytest.raises(ServiceError, match="no usable answer"):
        loop(FakeModel(*["blah"] * 9))


def test_wrong_tool_calls_do_not_stop_the_loop():
    model = FakeModel(("nope", {}), ("echo", [1]), ("submit", {"text": "ok"}))
    assert loop(model, tools=[ECHO]).value.text == "ok"
    texts = [message["content"] for message in model.requests[-1][1] if message["role"] == "tool"]
    assert "no tool named nope" in texts[0] and "Wrong arguments" in texts[1]


def test_schemas_have_no_references():
    text = json.dumps(plain_schema(CoderAnswer))
    assert "$ref" not in text and "$defs" not in text and "reasoning" in text
