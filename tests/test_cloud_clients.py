import asyncio
import os
import ssl
import time
from urllib.parse import parse_qs, urlsplit
from unittest.mock import AsyncMock, Mock

import pytest
import redis.asyncio as redis
from botocore.credentials import Credentials

from consumer import kafka
from gateway import cloud
from scripts import init_dynamodb, init_kafka

BROKER = "b-1.aperture.abc.c2.kafka.ap-south-1.amazonaws.com:9098"


@pytest.fixture
def staging(monkeypatch):
    for key in list(os.environ):
        if key.startswith(("AWS_", "KAFKA_", "DYNAMODB_", "APERTURE_")) or key in {
            "REDIS_URL",
            "DEBUG",
            "SEED_LOCAL",
        }:
            monkeypatch.delenv(key)
    for key, value in dict(
        APERTURE_ENV="staging",
        AWS_DEFAULT_REGION="ap-south-1",
        APERTURE_CACHE_HOST="master.aperture-staging.abc.aps1.cache.amazonaws.com",
        APERTURE_CACHE_GROUP="aperture-staging",
        APERTURE_CACHE_USER="aperture-staging-gateway",
        KAFKA_SECURITY_PROTOCOL="SASL_SSL",
        KAFKA_SASL_MECHANISM="OAUTHBEARER",
        DYNAMODB_TABLE="aperture-staging-ledger",
    ).items():
        monkeypatch.setenv(key, value)


@pytest.mark.asyncio
async def test_role_chain_and_local_only_initializers(staging):
    assert (
        cloud.dynamo_options(gateway=True)
        == cloud.dynamo_options()
        == {"region_name": "ap-south-1"}
    )
    with pytest.raises(ValueError):
        init_dynamodb.get_dynamodb_client()
    with pytest.raises(ValueError):
        await init_kafka.create_usage_topic()


@pytest.mark.parametrize(
    "key",
    [
        "AWS_ACCESS_KEY_ID",
        "AWS_ENDPOINT_URL_DYNAMODB",
        "DYNAMODB_ENDPOINT",
        "AWS_REGION",
        "KAFKA_SASL_PASSWORD",
        "REDIS_URL",
        "APERTURE_FIXTURE_STREAM_FAULTS",
        "DEBUG",
        "SEED_LOCAL",
        "APERTURE_ENV",
        "DYNAMODB_TABLE",
    ],
)
def test_reject_overrides(staging, monkeypatch, key):
    monkeypatch.setenv(key, "invalid")
    with pytest.raises(ValueError):
        cloud.dynamo_options(gateway=True)


def test_missing_ecs_mode(monkeypatch):
    monkeypatch.delenv("APERTURE_ENV", raising=False)
    monkeypatch.setenv("ECS_CONTAINER_METADATA_URI_V4", "fixture")
    with pytest.raises(ValueError):
        cloud.staging()


@pytest.mark.asyncio
async def test_valkey_reconnect(staging, monkeypatch):
    session = Mock()
    session.get_credentials.side_effect = [
        Credentials(identity, "fixture", "session") for identity in ("first", "second")
    ]
    monkeypatch.setattr(cloud.boto3, "Session", lambda: session)
    url, options = cloud.cache_options("gateway")
    async with redis.from_url(url, **options) as client:
        pool = client.connection_pool
        connection = pool.make_connection()
        assert isinstance(connection, redis.SSLConnection)
        assert connection.ssl_context.get().check_hostname
        assert connection.ssl_context.get().verify_mode == ssl.CERT_REQUIRED
        for identity in ("first", "second"):
            connection._reader = Mock()
            connection.send_command = AsyncMock()
            connection.read_response = AsyncMock(return_value={b"proto": 3})
            await connection.on_connect_check_health()
            auth = connection.send_command.await_args_list[0].args
            assert "AUTH" in auth
            user, token = auth[-2:]
            assert token.startswith("aperture-staging/?")
            query = parse_qs(urlsplit(token).query)
            assert query["User"] == [user] == ["aperture-staging-gateway"]
            assert query["Action"] == ["connect"]
            assert query["X-Amz-Expires"] == ["900"]
            assert query["X-Amz-Credential"][0].startswith(identity + "/")
            assert query["X-Amz-Credential"][0].endswith(
                "/ap-south-1/elasticache/aws4_request"
            )


@pytest.mark.asyncio
async def test_msk_refresh(staging, monkeypatch):
    expiry = int((time.time() + 900) * 1000)
    signer = Mock(side_effect=[("first", expiry), ("second", expiry), ("expired", 0)])
    monkeypatch.setattr(kafka.MSKAuthTokenProvider, "generate_auth_token", signer)
    options = kafka.connection_options(BROKER)
    assert options["ssl_context"].check_hostname
    assert options["security_protocol"] == "SASL_SSL"
    provider = options["sasl_oauth_token_provider"]
    assert await asyncio.gather(provider.token(), provider.token()) == [
        "first",
        "first",
    ]
    signer.assert_called_once_with("ap-south-1")
    provider.expires_ms = int((time.time() + 30) * 1000)
    assert await provider.token() == "second"
    provider.expires_ms = 0
    with pytest.raises(RuntimeError):
        await provider.token()


def test_reject_untrusted_targets(staging, monkeypatch):
    with pytest.raises(ValueError):
        cloud.cache_options("reconciliation")
    monkeypatch.setenv("APERTURE_CACHE_HOST", "localhost")
    with pytest.raises(ValueError):
        cloud.cache_options("gateway")
    with pytest.raises(ValueError):
        kafka.connection_options(BROKER + ",localhost:9098")
    monkeypatch.setenv("KAFKA_SECURITY_PROTOCOL", "PLAINTEXT")
    with pytest.raises(ValueError):
        kafka.connection_options(BROKER)
