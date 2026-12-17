import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.responses import JSONResponse
from redis.asyncio import Redis

from gateway.cache import identify, lookup
from gateway import semantic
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
@pytest.mark.parametrize("version", ["v1", "v2"])
async def test_glossary_sweep(socket_path, monkeypatch, version):
    corpus = Path(__file__).parents[1] / f"benchmarks/datasets/glossary-{version}.json"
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
                print(version, split, threshold, len(pairs), eligible, exact, semantic, wrong)
                assert wrong == 0
                assert exact == (6 if version == "v2" and split == "evaluation" else 1)
                expected = ({"tuning": [1, 0], "evaluation": [9, 1]} if version == "v1"
                            else {"tuning": [4, 0], "evaluation": [10, 1]})
                assert semantic == expected[split][int(threshold == "0.98")]


@pytest.mark.asyncio
async def test_bounded_index_keeps_variants_and_prefers_exact(socket_path, monkeypatch):
    monkeypatch.setenv("APERTURE_CACHE_SECRET", "x" * 32)
    monkeypatch.setenv("APERTURE_CACHE_TTL_SECONDS", "19")
    monkeypatch.setenv("APERTURE_SEMANTIC_THRESHOLD", "0.98")
    async with Redis(unix_socket_path=socket_path, decode_responses=True) as store:
        async def ask(prompt, answer=None):
            request, chat, payload = question(prompt)
            request.app.state.redis = store
            async with lookup(request, chat, payload) as (hit, entry):
                if hit is not None:
                    return json.loads(hit.body)
                assert entry is not None
                entry.save(JSONResponse({"choices": [{
                    "finish_reason": "stop", "message": {"content": answer},
                }]}))

        assert await ask("What is DNS?", "first phrasing") is None
        assert await ask("Define DNS.", "second phrasing") is None
        monkeypatch.setenv("APERTURE_SEMANTIC_THRESHOLD", "0.94")
        hit = await ask("Define DNS.")
        assert hit["_aperture"]["cache"] == "exact"
        assert hit["choices"][0]["message"]["content"] == "second phrasing"
        alternate = await ask("Describe the domain name system.")
        assert alternate["_aperture"]["cache"] == "semantic"

        entry = identify(*question("Define DNS."))
        slot = entry.prefix + str(int(entry.digest, 16) % 128) + ":semantic:define"
        assert 0 < await store.ttl(slot) <= 19
        await store.delete(slot)
        monkeypatch.setenv("APERTURE_SEMANTIC_THRESHOLD", "0.98")
        assert await ask("Define DNS.", "regenerated after eviction") is None

        malformed = "{}"
        await store.set(slot, entry.digest + entry.signature(malformed) + malformed)
        assert await ask("Define DNS.", "repaired") is None
        assert (await ask("Define DNS."))["choices"][0]["message"]["content"] == "repaired"


def test_glossary_embedding_matches_exact_dense_similarity():
    from itertools import product
    from math import dist

    vectors = list(product(semantic.CONCEPTS, semantic.FORMS))
    coordinates = list(dict.fromkeys(coord for vector in vectors for coord in semantic.embedding(vector)))
    dense = {vector: [semantic.embedding(vector).get(coord, 0) for coord in coordinates] for vector in vectors}
    for left in vectors:
        for right in vectors:
            expected = 1 - dist(dense[left], dense[right]) ** 2 / 34 if left[0] == right[0] else 0
            assert semantic.similarity(left, right) == pytest.approx(expected)
