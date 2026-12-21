"""Hosted HTTP fixture only. Nest reservation timings inside _make_request."""

from functools import wraps
from time import perf_counter_ns
from botocore.awsrequest import AWSHTTPConnection
from transport_gateway import app as app, events, operation


def timed(fn, name):
    @wraps(fn)
    def wrapped(connection, *args, **kwargs):
        spans = events.get()
        if spans is None or operation.get() != "reserve" or connection.host != "dynamo":
            return fn(connection, *args, **kwargs)
        start = perf_counter_ns()
        try:
            return fn(connection, *args, **kwargs)
        finally:
            spans.append(["reserve", name, perf_counter_ns() - start])

    return wrapped


for method in ("connect", "request", "getresponse"):
    setattr(
        AWSHTTPConnection, method, timed(getattr(AWSHTTPConnection, method), method)
    )
