"""Shared gateway registry, independent of routes and adapters."""
from prometheus_client import CollectorRegistry, Counter, Histogram

registry = CollectorRegistry()
calls = Counter("aperture_provider_calls", "Provider HTTP results after connection retries",
                ["provider", "mode", "outcome"], registry=registry)
retries = Counter("aperture_provider_retries", "Additional connection attempts",
                  ["provider", "mode"], registry=registry)
latency = Histogram("aperture_provider_response_seconds", "Time to JSON body or stream headers",
                    ["provider", "mode"], registry=registry,
                    buckets=(.01, .05, .1, .25, .5, 1, 2, 5, 10, 30, 60, 120))
