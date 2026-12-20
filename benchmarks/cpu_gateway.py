"""Hosted HTTP fixture only. Bracket thread CPU readings with monotonic wall readings."""

from functools import wraps
from time import perf_counter_ns, thread_time_ns
from botocore.awsrequest import AWSHTTPConnection
from transport_gateway import app as app, events, operation


def timed(fn, name):
    @wraps(fn)
    def wrapped(connection, *args, **kwargs):
        spans = events.get()
        if spans is None or operation.get() != "reserve" or connection.host != "dynamo":
            return fn(connection, *args, **kwargs)
        start = perf_counter_ns()
        cpu = thread_time_ns()
        try:
            return fn(connection, *args, **kwargs)
        finally:
            used = thread_time_ns() - cpu
            spans.append(["reserve", name, perf_counter_ns() - start, used])

    return wrapped


for method in ("connect", "request", "getresponse"):
    setattr(
        AWSHTTPConnection, method, timed(getattr(AWSHTTPConnection, method), method)
    )
