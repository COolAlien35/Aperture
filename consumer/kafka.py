"""Kafka transport settings shared by reporting and operator tools."""

import asyncio
import re
import time
import os
import ssl
from typing import Any

from aiokafka.abc import AbstractTokenProvider
from aws_msk_iam_sasl_signer import MSKAuthTokenProvider

from gateway.cloud import region, staging


class MSKToken(AbstractTokenProvider):
    def __init__(self, aws_region: str):
        self.region = aws_region
        self.lock = asyncio.Lock()
        self.value = ""
        self.expires_ms = 0

    async def token(self) -> str:
        async with self.lock:
            if self.expires_ms <= (time.time() + 60) * 1000:
                value, expiry = await asyncio.wait_for(
                    asyncio.to_thread(
                        MSKAuthTokenProvider.generate_auth_token, self.region
                    ),
                    timeout=5,
                )
                if not value or expiry <= (time.time() + 60) * 1000:
                    raise RuntimeError("MSK signer returned an invalid token")
                self.value, self.expires_ms = value, expiry
            return self.value


def connection_options(broker: str) -> dict[str, Any]:
    options: dict[str, Any] = {"bootstrap_servers": broker}
    protocol = os.getenv("KAFKA_SECURITY_PROTOCOL", "PLAINTEXT")
    if staging():
        aws_region = region()
        pattern = rf"b-[0-9]+\.[a-z0-9.-]+\.kafka\.{re.escape(aws_region)}\.amazonaws\.com:9098"
        if (
            protocol != "SASL_SSL"
            or os.getenv("KAFKA_SASL_MECHANISM") != "OAUTHBEARER"
            or not all(re.fullmatch(pattern, item) for item in broker.split(","))
        ):
            raise ValueError("Staging requires regional MSK IAM brokers over TLS")
        return dict(
            bootstrap_servers=broker,
            security_protocol=protocol,
            ssl_context=ssl.create_default_context(),
            sasl_mechanism="OAUTHBEARER",
            sasl_oauth_token_provider=MSKToken(aws_region),
        )
    options["security_protocol"] = protocol
    if protocol in {"SSL", "SASL_SSL"}:
        options["ssl_context"] = ssl.create_default_context(
            cafile=os.getenv("KAFKA_SSL_CAFILE")
        )
    if protocol == "SASL_SSL":
        options.update(
            sasl_mechanism=os.getenv("KAFKA_SASL_MECHANISM", "SCRAM-SHA-512"),
            sasl_plain_username=os.environ["KAFKA_SASL_USERNAME"],
            sasl_plain_password=os.environ["KAFKA_SASL_PASSWORD"],
        )
    elif protocol not in {"SSL", "PLAINTEXT"}:
        raise ValueError("Kafka requires TLS for SASL authentication")
    return options
