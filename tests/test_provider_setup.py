import ssl
from unittest.mock import Mock

import httpx
import pytest

from gateway.routing import limits


@pytest.mark.asyncio
async def test_verified_context_reused_but_client_state_is_private(monkeypatch):
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    limits._default_provider_tls.cache_clear()
    factory = Mock(wraps=httpx.create_ssl_context)
    monkeypatch.setattr(httpx, "create_ssl_context", factory)
    async with limits.provider_client(1) as first:
        first.cookies.set("local", "first")
        first.headers["X-Fixture"] = "first"
        first.event_hooks["request"].append(Mock())
        async with limits.provider_client(2) as second:
            assert not second.cookies and "X-Fixture" not in second.headers
            assert not second.event_hooks["request"]
            assert second.event_hooks["response"] == [limits.limit_response]
            assert second.timeout.read == 2
        assert not first.is_closed
    factory.assert_called_once_with(verify=True, trust_env=False)
    context = limits._default_provider_tls()
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname


@pytest.mark.parametrize("setting", ["SSL_CERT_FILE", "SSL_CERT_DIR"])
def test_custom_trust_uses_httpx_loader_even_after_warmup(monkeypatch, setting):
    limits._default_provider_tls()
    client = Mock()
    monkeypatch.setattr(httpx, "AsyncClient", client)
    monkeypatch.setenv(setting, "fixture")
    limits.provider_client(1)
    assert client.call_args.kwargs["verify"] is True
