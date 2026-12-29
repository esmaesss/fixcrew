import json
import threading
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from fixcrew.llm import GLM, MODEL_CHAINS, NEMOTRON, ModelClient, load_keys
from fixcrew.ports import ServiceError

KEYS = {"nvidia": "nv-secret", "gemini": "gm-secret"}
CHAIN = {"chat": ("nvidia/first", "gemini/second")}


def stream(*chunks):
    lines = [f"data: {json.dumps(chunk)}\n\n" for chunk in chunks]
    return httpx.Response(200, text="".join(lines) + "data: [DONE]\n\n")


def words(text):
    return {"choices": [{"delta": {"content": text}}]}


def client(handler, **options):
    waits = []
    made = ModelClient(
        KEYS,
        chains=CHAIN,
        transport=httpx.MockTransport(handler),
        sleep=waits.append,
        **options,
    )
    return made, waits


def model_of(request):
    return json.loads(request.content)["model"]


def test_text_and_usage_are_collected():
    made, _ = client(lambda r: stream(words("Mer"), words("haba"), {"usage": {"total_tokens": 9}}))
    reply = made.chat("chat", [{"role": "user", "content": "hi"}])
    assert (reply.text, reply.tokens, reply.model) == ("Merhaba", 9, "nvidia/first")


def test_tool_call_pieces_are_joined_and_gemini_data_is_returned():
    first = {"index": 0, "id": "a", "function": {"name": "read", "arguments": '{"p":'}}
    first["extra_content"] = {"google": {"thought_signature": "s"}}
    second = {"index": 0, "function": {"arguments": "1}"}}
    made, _ = client(
        lambda r: stream(*({"choices": [{"delta": {"tool_calls": [c]}}]} for c in (first, second)))
    )
    message = made.chat("chat", []).as_message()
    call = message["tool_calls"][0]
    assert call["function"] == {"name": "read", "arguments": '{"p":1}'}
    assert call["extra_content"] == {"google": {"thought_signature": "s"}}


def test_two_calls_with_the_same_index_stay_separate():
    calls = [{"index": 0, "id": i, "function": {"name": i, "arguments": "{}"}} for i in "ab"]
    made, _ = client(lambda r: stream({"choices": [{"delta": {"tool_calls": calls}}]}))
    assert [call.name for call in made.chat("chat", []).tool_calls] == ["a", "b"]


def test_gemini_data_is_not_sent_to_another_provider():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return stream(words("ok"))

    call = {"id": "a", "type": "function", "function": {}, "extra_content": {}}
    client(handler)[0].chat("chat", [{"role": "assistant", "tool_calls": [call]}])
    assert "extra_content" not in seen[0]["messages"][0]["tool_calls"][0]


def test_server_errors_are_retried_four_times_then_the_next_model_answers():
    asked = []

    def handler(request):
        asked.append(model_of(request))
        return httpx.Response(503) if asked[-1] == "first" else stream(words("ok"))

    made, waits = client(handler)
    assert made.chat("chat", []).model == "gemini/second"
    assert asked == ["first"] * 5 + ["second"]
    assert waits == [1, 2, 4, 8]
    made.chat("chat", [])
    assert asked[-1] == "second" and asked.count("first") == 5  # The first one is resting.


def test_failing_models_are_remembered_for_the_next_start(tmp_path):
    asked = []

    def handler(request):
        asked.append(model_of(request))
        return httpx.Response(404) if asked[-1] == "first" else stream(words("ok"))

    for _ in range(2):
        client(handler, health_file=tmp_path / "models.json")[0].chat("chat", [])
    assert asked == ["first", "second", "second"]
    assert "secret" not in (tmp_path / "models.json").read_text()


def test_a_broken_health_file_is_ignored(tmp_path):
    (tmp_path / "models.json").write_text("[1, 2]")
    made, _ = client(lambda r: stream(words("ok")), health_file=tmp_path / "models.json")
    assert made.health() == {}


@pytest.mark.parametrize(
    ("body", "minimum"), [('"retryDelay": "33s"', 33), ('"quotaId": "RequestsPerDay"', 3600)]
)
def test_quota_errors_do_not_waste_time(body, minimum):
    now = [1000.0]

    def handler(request):
        if model_of(request) == "first":
            return httpx.Response(429, text=body)
        return stream(words("ok"))

    made, waits = client(handler, clock=lambda: now[0])
    made.chat("chat", [])
    assert waits == []
    now[0] += minimum - 1
    assert "nvidia/first" in made.health()
    now[0] += 2
    assert made.health() == {}


def test_a_model_that_keeps_failing_is_tried_less_often():
    now = [0.0]
    asked = []

    def handler(request):
        asked.append(model_of(request))
        return httpx.Response(404) if asked[-1] == "first" else stream(words("ok"))

    made, _ = client(handler, clock=lambda: now[0])
    for seconds, expected in ((0, 1), (601, 2), (601, 2), (601, 3)):
        now[0] += seconds
        made.chat("chat", [])
        assert asked.count("first") == expected


def test_requests_that_fail_together_count_once():
    now = [100.0]
    everybody = threading.Barrier(4)

    def handler(request):
        if model_of(request) == "second":
            return stream(words("ok"))
        everybody.wait(5)
        return httpx.Response(404)

    made, _ = client(handler, clock=lambda: now[0])
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda _: made.chat("chat", []), range(4)))
    assert made._blocked["nvidia/first"][2] == 1


def test_a_model_that_works_again_is_used():
    now = [0.0]
    works = []
    made, _ = client(
        lambda r: stream(words("ok")) if works or model_of(r) == "second" else httpx.Response(404),
        clock=lambda: now[0],
    )
    assert made.chat("chat", []).model == "gemini/second"
    works.append(True)
    now[0] = 700
    assert made.chat("chat", []).model == made.chat("chat", []).model == "nvidia/first"


def test_timeouts_move_on_at_once():
    def handler(request):
        if model_of(request) == "first":
            raise httpx.ReadTimeout("slow")
        return stream(words("ok"))

    made, waits = client(handler)
    assert made.chat("chat", []).model == "gemini/second"
    assert waits == []


def test_an_answer_that_stops_halfway_is_not_used():
    half = httpx.Response(200, text=f"data: {json.dumps(words('half'))}\n\n")
    made, _ = client(lambda r: half if model_of(r) == "first" else stream(words("whole")))
    assert made.chat("chat", []).text == "whole"


def test_errors_never_contain_keys():
    made, _ = client(lambda r: httpx.Response(400, text="bad nv-secret gm-secret"))
    with pytest.raises(ServiceError) as caught:
        made.chat("chat", [])
    assert "secret" not in str(caught.value)


def test_missing_keys_are_explained():
    with pytest.raises(ServiceError, match="No API key"):
        ModelClient({}).chat("chat", [])


def test_vectors_are_put_in_order():
    data = [{"index": 1, "embedding": [2.0]}, {"index": 0, "embedding": [1.0]}]
    made, _ = client(lambda r: httpx.Response(200, json={"data": data}))
    vectors, _ = made.embed(["a", "b"])
    assert vectors == [[1.0], [2.0]]


def test_keys_come_from_the_environment_or_env_file(tmp_path, monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "from-env")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    (tmp_path / ".env").write_text("# x\nNVIDIA_API_KEY=from-file\nGEMINI_API_KEY='g'\n")
    assert load_keys(tmp_path) == {"nvidia": "from-env", "gemini": "g"}


def test_gemini_can_continue_what_another_model_started():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(400) if len(seen) == 1 else stream(words("ok"))

    plain = {"id": "a", "type": "function", "function": {}}
    signed = {**plain, "extra_content": {"google": {"thought_signature": "s"}}}
    history = [
        {"role": "assistant", "tool_calls": [plain, plain]},
        {"role": "assistant", "tool_calls": [signed, plain]},
    ]
    assert client(handler)[0].chat("chat", history).model == "gemini/second"
    other, own = (message["tool_calls"] for message in seen[1]["messages"])
    assert "skip" in other[0]["extra_content"]["google"]["thought_signature"]
    assert other[1] == plain and own == [signed, plain]
    assert history[0]["tool_calls"] == [plain, plain]  # The saved conversation stays the same.


def test_the_slow_last_choice_gets_enough_time():
    waits = {}

    def handler(request):
        waits[model_of(request)] = request.extensions["timeout"]["read"]
        return httpx.Response(400) if len(waits) < 4 else stream(words("ok"))

    made = ModelClient(KEYS, transport=httpx.MockTransport(handler))
    assert made.chat("detective", [], patience=15).model == GLM
    *others, last = waits.values()
    assert others == [15, 15, 15] and last > 300


def test_every_agent_has_a_backup_with_only_the_nvidia_key():
    made = ModelClient({"nvidia": "nv-secret"})
    for role in MODEL_CHAINS:
        assert made.available(role) == [NEMOTRON, GLM]


def test_overloaded_gemini_does_not_hold_up_the_others():
    asked = []

    def handler(request):
        asked.append(model_of(request))
        return httpx.Response(503) if asked[-1] == "second" else stream(words("ok"))

    made, waits = client(handler)
    made.chains["chat"] = ("gemini/second", "nvidia/first")
    assert made.chat("chat", []).model == "nvidia/first"
    assert asked == ["second"] * 2 + ["first"] and waits == [1]


def test_the_last_model_is_still_tried_patiently():
    made, waits = client(lambda request: httpx.Response(503))
    made.chains["chat"] = ("gemini/second",)
    with pytest.raises(ServiceError):
        made.chat("chat", [])
    assert waits == [1, 2, 4, 8]
