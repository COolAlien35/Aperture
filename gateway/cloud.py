"""Explicit staging boundaries shared by services and operator tools."""

import asyncio
import os
import re
from typing import Any

import boto3
from botocore.auth import SigV4QueryAuth
from botocore.awsrequest import AWSRequest
from redis.credentials import CredentialProvider


def staging() -> bool:
    mode = os.getenv("APERTURE_ENV", "local")
    if mode not in {"local", "staging"}:
        raise ValueError("Unsupported APERTURE_ENV")
    if mode == "local" and any(
        os.getenv(key)
        for key in ("ECS_CONTAINER_METADATA_URI_V4", "ECS_CONTAINER_METADATA_URI")
    ):
        raise ValueError("ECS requires explicit staging configuration")
    return mode == "staging"


def region() -> str:
    value = os.getenv("AWS_DEFAULT_REGION", "")
    if (
        not re.fullmatch(r"[a-z]{2}-[a-z]+-\d+", value)
        or os.getenv("AWS_REGION", value) != value
    ):
        raise ValueError("Missing or inconsistent staging region")
    forbidden = (
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "AWS_PROFILE",
        "AWS_SHARED_CREDENTIALS_FILE",
        "AWS_CONFIG_FILE",
        "DYNAMODB_ENDPOINT",
        "DYNAMODB_URL",
        "REDIS_URL",
        "KAFKA_SASL_USERNAME",
        "KAFKA_SASL_PASSWORD",
        "KAFKA_SSL_CAFILE",
    )
    if any(os.getenv(k) for k in forbidden) or any(
        k.startswith("AWS_ENDPOINT_URL") and v for k, v in os.environ.items()
    ):
        raise ValueError("Staging forbids local endpoints or credential overrides")
    if any(
        os.getenv(k, "").lower() not in {"", "0", "false"}
        for k in (
            "DEBUG",
            "APERTURE_DEBUG",
            "APERTURE_FIXTURE_STREAM_FAULTS",
            "SEED_LOCAL",
        )
    ):
        raise ValueError("Staging forbids debug and fixture settings")
    return value


def dynamo_options(*, gateway: bool = False) -> dict[str, Any]:
    if staging():
        if os.getenv("DYNAMODB_TABLE") != "aperture-staging-ledger":
            raise ValueError("Expected the staging ledger table")
        return {"region_name": region()}
    endpoint = os.getenv("DYNAMODB_ENDPOINT") or os.getenv("DYNAMODB_URL")
    if gateway:
        return dict(
            endpoint_url=endpoint or "http://localhost:8001",
            region_name=os.getenv("AWS_DEFAULT_REGION", "us-east-1"),
            aws_access_key_id="DUMMYIDEXAMPLE",
            aws_secret_access_key="DUMMYEXAMPLEKEY",
        )
    return {"endpoint_url": endpoint}


class ValkeyCredentials(CredentialProvider):
    """Sign each new connection with the current task role, including reconnects."""

    def __init__(self, group: str, user: str, aws_region: str):
        self.group = group
        self.user = user
        self.aws_region = aws_region

    def get_credentials(self) -> tuple[str, str]:
        credentials = boto3.Session().get_credentials()
        if credentials is None:
            raise RuntimeError("Missing Valkey IAM credentials")
        request = AWSRequest(
            method="GET",
            url=f"https://{self.group}/",
            params={"Action": "connect", "User": self.user},
        )
        SigV4QueryAuth(
            credentials.get_frozen_credentials(),
            "elasticache",
            self.aws_region,
            expires=900,
        ).add_auth(request)
        return self.user, request.url.removeprefix("https://")

    async def get_credentials_async(self) -> tuple[str, str]:
        return await asyncio.to_thread(self.get_credentials)


def cache_options(service: str) -> tuple[str, dict[str, Any]]:
    if not staging():
        return os.getenv("REDIS_URL", "redis://localhost:6379"), {}
    aws_region = region()
    group = os.getenv("APERTURE_CACHE_GROUP", "")
    user = os.getenv("APERTURE_CACHE_USER", "")
    host = os.getenv("APERTURE_CACHE_HOST", "")
    if (
        group != "aperture-staging"
        or user != f"{group}-{service}"
        or not re.fullmatch(
            r"master\.aperture-staging\.[a-z0-9-]+\.[a-z0-9-]+\.cache\.amazonaws\.com",
            host,
        )
    ):
        raise ValueError("Invalid staging cache target or identity")
    return f"rediss://{host}:6379", {
        "credential_provider": ValkeyCredentials(group, user, aws_region),
        "ssl_cert_reqs": "required",
        "ssl_check_hostname": True,
        "socket_connect_timeout": 3,
        "socket_timeout": 5,
    }
