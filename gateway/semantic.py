"""Versioned sparse features for public computing glossary questions."""

import math
import os
import re

VERSION = "glossary-en-v2"
FORMS = ("what is", "define", "explain", "what does", "describe")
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
    "tls": ("tls", "transport layer security"),
    "ssh": ("ssh", "secure shell"),
    "cdn": ("cdn", "content delivery network"),
    "dhcp": ("dhcp", "dynamic host configuration protocol"),
    "nat": ("nat", "network address translation"),
    "json": ("json", "javascript object notation"),
    "xml": ("xml", "extensible markup language"),
    "sql": ("sql", "structured query language"),
    "api": ("api", "application programming interface"),
    "rpc": ("rpc", "remote procedure call"),
}
ALIASES = {alias: concept for concept, aliases in CONCEPTS.items() for alias in aliases}
QUESTION = re.compile(
    r"(?:please )?(" + "|".join(FORMS) + r") (?:a |an |the )?"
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


def embedding(vector):
    concept, form = vector
    return {("concept", concept): 4, ("form", form): 1}


def similarity(left, right):
    # Cross-concept vectors are outside the compatible candidate set.
    if not left or not right or left[0] != right[0]:
        return 0.0
    query, candidate = embedding(left), embedding(right)
    dot = sum(
        weight * candidate.get(coordinate, 0) for coordinate, weight in query.items()
    )
    return dot / 17  # Both embeddings have squared norm 17.


def threshold():
    try:
        value = float(os.getenv("APERTURE_SEMANTIC_THRESHOLD", "0.94"))
    except ValueError:
        return None
    return value if math.isfinite(value) and 0 < value <= 1 else None
