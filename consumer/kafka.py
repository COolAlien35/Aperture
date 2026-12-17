"""Kafka transport settings shared by reporting and operator tools."""

import os
import ssl
from typing import Any


def connection_options(broker: str) -> dict[str, Any]:
    options: dict[str, Any] = {"bootstrap_servers": broker}
    protocol = os.getenv("KAFKA_SECURITY_PROTOCOL", "PLAINTEXT")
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
