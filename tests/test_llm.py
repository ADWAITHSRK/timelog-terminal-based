import json

import httpx2 as httpx
import openai
import pytest

from timelog.config import LLMConfig
from timelog.llm import LLM, LLMResponseError, LLMUnavailableError, json_only
from timelog.models import LLMResult

GOOD = {"task_title": "Add login", "details": "Did it.", "category": "feature",
        "subtasks": [], "complexity": "low", "estimated_hours": 1, "estimate_reason": "small"}


def make(fake_client):
    return LLM(LLMConfig(), client=fake_client, sleep=lambda s: None)


@pytest.mark.parametrize("raw", [
    json.dumps(GOOD),
    "```json\n" + json.dumps(GOOD) + "\n```",
    "Sure! Here it is:\n" + json.dumps(GOOD) + "\nHope that helps.",
])
def test_json_only(raw):
    assert json.loads(json_only(raw)) == GOOD


def test_json_only_no_object():
    with pytest.raises(ValueError):
        json_only("no json here")


def test_ask_json_ok(fake_client):
    fake_client.responder = lambda m: json.dumps(GOOD)
    r = make(fake_client).ask_json("sys", "user", LLMResult)
    assert r.task_title == "Add login" and len(fake_client.calls) == 1


def test_repair_attempt(fake_client):
    answers = iter(["not json", json.dumps(GOOD)])
    fake_client.responder = lambda m: next(answers)
    r = make(fake_client).ask_json("sys", "user", LLMResult)
    assert r.estimated_hours == 1
    repair = fake_client.calls[1]
    assert repair[-2] == {"role": "assistant", "content": "not json"}
    assert "Invalid JSON" in repair[-1]["content"]


def test_schema_violation_then_give_up(fake_client):
    bad = dict(GOOD, estimated_hours=50)          # > 12 h limit
    fake_client.responder = lambda m: json.dumps(bad)
    with pytest.raises(LLMResponseError):
        make(fake_client).ask_json("sys", "user", LLMResult)
    assert len(fake_client.calls) == 2


def _conn_error():
    return openai.APIConnectionError(request=httpx.Request("POST", "http://x"))


def test_retries_then_unavailable(fake_client):
    fake_client.responder = lambda m: _conn_error()
    sleeps = []
    llm = LLM(LLMConfig(), client=fake_client, sleep=sleeps.append)
    with pytest.raises(LLMUnavailableError, match="not reachable after 3 tries"):
        llm.ask_json("s", "u", LLMResult)
    assert len(fake_client.calls) == 3 and sleeps == [2, 4]


def test_retry_recovers(fake_client):
    answers = iter([_conn_error(), json.dumps(GOOD)])
    fake_client.responder = lambda m: next(answers)
    assert make(fake_client).ask_json("s", "u", LLMResult).task_title == "Add login"


def test_auth_error_is_unavailable_without_retry(fake_client):
    resp = httpx.Response(401, request=httpx.Request("POST", "http://x"))
    fake_client.responder = lambda m: openai.AuthenticationError("bad key", response=resp, body=None)
    with pytest.raises(LLMUnavailableError, match="LLM request failed"):
        make(fake_client).ask_json("s", "u", LLMResult)
    assert len(fake_client.calls) == 1


def test_missing_api_key_raises_config_error(monkeypatch):
    from timelog.config import ConfigError
    with pytest.raises(ConfigError, match="TIMELOG_API_KEY"):
        LLM(LLMConfig())


def test_empty_api_key_env_means_no_key():
    llm = LLM(LLMConfig(api_key_env=""))
    assert llm.client.api_key == "not-needed"
