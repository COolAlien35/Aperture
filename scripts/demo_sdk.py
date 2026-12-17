"""Exercise the disposable loopback demo with the OpenAI SDK."""

import json
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from openai import OpenAI


def main(url, key_file):
    endpoint = urlsplit(url)
    if endpoint.scheme != "http" or endpoint.hostname != "127.0.0.1":
        raise SystemExit("Expected a loopback demo URL")
    token = json.loads(Path(key_file).read_text())["admin"]
    api = url.rstrip("/") + "/api"
    with OpenAI(
        base_url=api + "/v1",
        api_key=token,
        max_retries=0,
        http_client=httpx.Client(timeout=10, trust_env=False),
    ) as sdk:
        with httpx.Client(timeout=10, trust_env=False) as http:
            for health in ("live", "ready"):
                http.get(api + "/health/" + health).raise_for_status()
            response = sdk.chat.completions.create(
                model="gpt-4o",
                messages=[{"role": "user", "content": "demo fixture"}],
                max_completion_tokens=10,
            )
            assert response.choices[0].message.content == "fixture"
            assert response.usage.total_tokens == 13
            for _ in range(60):
                report = http.get(
                    api + "/v1/governance/dashboard",
                    headers={"Authorization": "Bearer " + token},
                )
                report.raise_for_status()
                if any(
                    row["id"] == response._request_id and row["cost"] == "41"
                    for row in report.json()["requests"]
                ):
                    print(
                        "OpenAI SDK request settled and appeared in the tenant dashboard"
                    )
                    return
                time.sleep(0.25)
    raise SystemExit("The demo request did not reach the reporting projection")


if __name__ == "__main__":
    main(*sys.argv[1:])
