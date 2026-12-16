import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.responses import JSONResponse
from redis.asyncio import Redis

from gateway.cache import identify, lookup
from gateway.models import ChatCompletionRequest
from gateway.routing.translator import translate_request_to_anthropic


def question(text, team="one", key="k", **options):
    request = SimpleNamespace(
        headers={"x-aperture-cache": "semantic"},
        state=SimpleNamespace(team_id=team, key_id=key, role="Admin", request_id="test"),
        app=SimpleNamespace(state=SimpleNamespace(dynamo=MagicMock())),
    )
    body = {"model": "gpt-4o", "messages": [{"role": "user", "content": text}],
            "temperature": 0, **options}
    return request, ChatCompletionRequest(**body), translate_request_to_anthropic(body)


def test_semantic_eligibility_and_scope(monkeypatch):
    monkeypatch.setenv("APERTURE_CACHE_SECRET", "x" * 32)
    first = identify(*question("Define DNS."))
    assert first.digest == identify(*question("Explain DNS.")).digest
    for options in ({"team": "other"}, {"key": "other"}, {"max_tokens": 1}, {"model": "gpt-4o-mini"}):
        assert identify(*question("Define DNS.", **options)).digest != first.digest
    for options in ({"temperature": 1}, {"stream": True}, {"stop": "end"},
                    {"messages": [{"role": "system", "content": "custom"},
                                  {"role": "user", "content": "Define DNS."}]}):
        assert identify(*question("Define DNS.", **options)) is None
    monkeypatch.setenv("APERTURE_SEMANTIC_THRESHOLD", "nan")
    assert identify(*question("Define DNS.")) is None


@pytest.mark.asyncio
async def test_glossary_sweep(socket_path, monkeypatch):
    corpus = Path(__file__).parents[1] / "benchmarks/datasets/glossary-v1.json"
    monkeypatch.setenv("APERTURE_CACHE_SECRET", "x" * 32)
    async with Redis(unix_socket_path=socket_path, decode_responses=True) as store:
        for split, pairs in json.loads(corpus.read_text()).items():
            for threshold in ("0.90", "0.94", "0.98"):
                monkeypatch.setenv("APERTURE_SEMANTIC_THRESHOLD", threshold)
                exact = semantic = wrong = eligible = 0
                for number, (seed, query, label, *tenant) in enumerate(pairs):
                    key = f"{split}-{threshold}-{number}"
                    for index, text in enumerate((seed, query)):
                        team = tenant[0] if tenant and index else "one"
                        request, chat, payload = question(text, team=team, key=key)
                        request.app.state.redis = store
                        if index and identify(request, chat, payload):
                            eligible += 1
                        async with lookup(request, chat, payload) as (hit, entry):
                            if hit:
                                assert index == 1
                                kind = json.loads(hit.body)["_aperture"]["cache"]
                                exact += kind == "exact"
                                semantic += kind == "semantic"
                                wrong += not label
                            elif entry:
                                entry.save(JSONResponse({"choices": [{
                                    "finish_reason": "stop", "message": {"content": "synthetic"},
                                }]}))
                print(split, threshold, len(pairs), eligible, exact, semantic, wrong)
                assert wrong == 0
                assert exact == 1
                expected = {"tuning": [1, 0], "evaluation": [8, 1]}
                assert semantic == expected[split][int(threshold == "0.98")]
