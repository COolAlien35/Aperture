"""Fixed v1 rehearsal plan and nearest-rank percentiles."""

import math

BASELINE = (("baseline-json", 1, 1, 0, False), ("baseline-sse", 1, 1, 0, True))
DIRECT_CASE = ("direct-mock", 40, 4, 0, False)
# name, requests, maximum concurrent, arrivals/sec (zero means closed-loop), SSE
SWEEPS = (
    ("smoke10", 10, 10, 0, False),
    ("rate2", 8, 8, 2, False),
    ("rate5", 20, 8, 5, False),
    ("clients1", 12, 1, 0, False),
    ("clients4", 12, 4, 0, False),
    ("streams2", 4, 2, 0, True),
)


def distribution(values):
    ordered = sorted(values)
    return (
        {
            f"p{q}": round(ordered[math.ceil(len(ordered) * q / 100) - 1], 3)
            for q in (50, 95, 99)
        }
        if ordered
        else {}
    )
