"""Versioned sparse features for public computing glossary questions."""

import math
import os
import re

VERSION = "glossary-en-v1"
CONCEPTS = {
    "dns": ("dns", "domain name system"),
    "tcp": ("tcp", "transmission control protocol"),
    "udp": ("udp", "user datagram protocol"),
    "http": ("http", "hypertext transfer protocol"),
    "https": ("https", "hypertext transfer protocol secure"),
    "ttl": ("time to live", "ttl"),
    "cache": ("caching",),
    "load-balancing": ("load balancing",),
    "replication": ("database replication",),
    "sharding": ("database sharding", "sharding"),
}
ALIASES = {alias: concept for concept, aliases in CONCEPTS.items() for alias in aliases}
QUESTION = re.compile(
    r"(?:please )?(what is|define|explain|what does) (?:a |an |the )?"
    r"([a-z ]+?)( mean)?[?.]?",
    re.ASCII,
)


def features(text):
    if not isinstance(text, str) or len(text) > 128 or not text.isascii():
        return None
    match = QUESTION.fullmatch(" ".join(text.lower().split()))
    if not match:
        return None
    verb, subject, suffix = match.groups()
    if (verb == "what does") != bool(suffix) or subject not in ALIASES:
        return None
    return ALIASES[subject], verb


def similarity(left, right):
    # Cosine for sparse vectors with concept weight 4 and phrasing weight 1.
    if not left or not right or left[0] != right[0]:
        return 0.0
    return (16 + int(left[1] == right[1])) / 17


def threshold():
    try:
        value = float(os.getenv("APERTURE_SEMANTIC_THRESHOLD", "0.94"))
    except ValueError:
        return None
    return value if math.isfinite(value) and 0 < value <= 1 else None
