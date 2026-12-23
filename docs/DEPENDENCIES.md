# Runtime dependency review · 19 December 2026

This inventory covers the universal [Python runtime lock](../requirements.lock), including conditional packages, and non-development entries in the [dashboard lock](../dashboard/package-lock.json). Labels summarize package metadata. They do not establish the contents of a final image or bundle. Check the selected artifact SBOM, transitive notices, container layers, data files and tooling before distribution.

## Python

Installed metadata came from matching local distribution versions. For missing or different versions, the links identify the exact PyPI metadata reviewed. Common license names are normalized.

| Package | Version | Declared license | Source |
|---|---|---|---|
| aiokafka | 0.15.0 | Apache-2.0 | Installed |
| annotated-doc | 0.0.7 | MIT | Installed |
| annotated-types | 0.8.0 | MIT | Installed |
| anyio | 4.16.0 | MIT | Installed |
| async-timeout | 5.0.1 | Apache-2.0 | [PyPI](https://pypi.org/pypi/async-timeout/5.0.1/json) |
| aws-msk-iam-sasl-signer-python | 1.0.2 | Apache-2.0 | Installed |
| boto3 | 1.45.0 | Apache-2.0 | [PyPI](https://pypi.org/pypi/boto3/1.45.0/json) |
| botocore | 1.45.0 | Apache-2.0 | [PyPI](https://pypi.org/pypi/botocore/1.45.0/json) |
| certifi | 2026.11.20 | MPL-2.0 | Installed |
| charset-normalizer | 3.5.3 | MIT | Installed |
| click | 8.5.1 | BSD-3-Clause | Installed |
| fastapi | 0.168.1 | MIT | Installed |
| googleapis-common-protos | 1.76.0 | Apache-2.0 | Installed |
| h11 | 0.16.0 | MIT | Installed |
| httpcore | 1.0.9 | BSD-3-Clause | Installed |
| httptools | 0.9.0 | MIT | Installed |
| httpx | 0.29.0 | BSD-3-Clause | Installed |
| idna | 3.22 | BSD-3-Clause | Installed |
| jmespath | 1.1.0 | MIT | Installed |
| opentelemetry-api | 1.46.1 | Apache-2.0 | Installed |
| opentelemetry-exporter-http-transport | 0.67b1 | Apache-2.0 | Installed |
| opentelemetry-exporter-otlp-common | 0.67b1 | Apache-2.0 | Installed |
| opentelemetry-exporter-otlp-proto-common | 1.46.1 | Apache-2.0 | Installed |
| opentelemetry-exporter-otlp-proto-http | 1.46.1 | Apache-2.0 | Installed |
| opentelemetry-proto | 1.46.1 | Apache-2.0 | Installed |
| opentelemetry-sdk | 1.46.1 | Apache-2.0 | Installed |
| opentelemetry-semantic-conventions | 0.67b1 | Apache-2.0 | Installed |
| prometheus-client | 0.23.1 | Apache-2.0 AND BSD-2-Clause | Installed |
| protobuf | 7.37.0 | BSD-3-Clause | Installed |
| pydantic | 2.14.4 | MIT | Installed |
| pydantic-core | 2.50.5 | MIT | Installed |
| python-dateutil | 4.0.0 | BSD-3-Clause | [PyPI](https://pypi.org/pypi/python-dateutil/4.0.0/json) |
| python-dotenv | 1.2.4 | BSD-3-Clause | Installed |
| pyyaml | 6.0.5 | MIT | Installed |
| redis | 8.2.1 | MIT | Installed |
| regex | 2026.12.10 | Apache-2.0 AND CNRI-Python | Installed |
| requests | 2.34.2 | Apache-2.0 | Installed |
| s3transfer | 0.19.4 | Apache-2.0 | Installed |
| starlette | 1.10.0 | BSD-3-Clause | Installed |
| tiktoken | 0.14.0 | MIT | Installed |
| typing-extensions | 4.16.0 | PSF-2.0 | Installed |
| typing-inspection | 0.4.5 | MIT | Installed |
| tzdata | 2026.6 | Apache-2.0 | [PyPI](https://pypi.org/pypi/tzdata/2026.6/json) |
| urllib3 | 2.8.1 | MIT | Installed |
| uvicorn | 0.57.0 | BSD-3-Clause | [PyPI](https://pypi.org/pypi/uvicorn/0.57.0/json) |
| uvloop | 0.24.0 | MIT | Installed |
| watchfiles | 1.3.0 | MIT | Installed |
| websockets | 17.4 | BSD-3-Clause | Installed |

## Dashboard

The direct package links retain upstream notices from the locked installation. The Lucide notice also credits Feather icons by Cole Bemis. The license column reflects the lockfile alone.

| Package path | Version | Declared license | Source |
|---|---|---|---|
| @reduxjs/toolkit | 2.12.0 | MIT | Lockfile |
| @standard-schema/spec | 1.1.0 | MIT | Lockfile |
| @standard-schema/utils | 0.3.0 | MIT | Lockfile |
| @types/d3-array | 3.2.2 | MIT | Lockfile |
| @types/d3-color | 3.1.3 | MIT | Lockfile |
| @types/d3-ease | 3.0.2 | MIT | Lockfile |
| @types/d3-interpolate | 3.0.4 | MIT | Lockfile |
| @types/d3-path | 3.1.1 | MIT | Lockfile |
| @types/d3-scale | 4.0.9 | MIT | Lockfile |
| @types/d3-shape | 3.2.0 | MIT | Lockfile |
| @types/d3-time | 3.0.4 | MIT | Lockfile |
| @types/d3-timer | 3.0.2 | MIT | Lockfile |
| @types/react | 19.3.0 | MIT | Lockfile |
| @types/use-sync-external-store | 0.0.6 | MIT | Lockfile |
| clsx | 2.1.1 | MIT | Lockfile |
| cookie | 1.1.1 | MIT | Lockfile |
| csstype | 3.2.3 | MIT | Lockfile |
| d3-array | 3.2.4 | ISC | Lockfile |
| d3-color | 3.1.0 | ISC | Lockfile |
| d3-ease | 3.0.1 | BSD-3-Clause | Lockfile |
| d3-format | 3.1.2 | ISC | Lockfile |
| d3-interpolate | 3.0.1 | ISC | Lockfile |
| d3-path | 3.1.0 | ISC | Lockfile |
| d3-scale | 4.0.2 | ISC | Lockfile |
| d3-shape | 3.2.0 | ISC | Lockfile |
| d3-time | 3.1.0 | ISC | Lockfile |
| d3-time-format | 4.1.0 | ISC | Lockfile |
| d3-timer | 3.0.1 | ISC | Lockfile |
| decimal.js-light | 2.5.1 | MIT | Lockfile |
| es-toolkit | 1.54.0 | MIT | Lockfile |
| eventemitter3 | 5.0.4 | MIT | Lockfile |
| immer | 11.1.18 | MIT | Lockfile |
| internmap | 2.0.3 | ISC | Lockfile |
| lucide-react | 1.47.0 | ISC | [Notice](notices/lucide-react.txt) |
| react | 19.3.0 | MIT | [Notice](notices/react.txt) |
| react-dom | 19.3.0 | MIT | [Notice](notices/react-dom.txt) |
| react-is | 19.3.0 | MIT | Lockfile |
| react-redux | 9.3.0 | MIT | Lockfile |
| react-router | 7.18.8 | MIT | Lockfile |
| react-router-dom | 7.18.8 | MIT | [Notice](notices/react-router-dom.txt) |
| recharts | 3.10.1 | MIT | [Notice](notices/recharts.txt) |
| redux | 5.0.1 | MIT | Lockfile |
| redux-thunk | 3.1.0 | MIT | Lockfile |
| reselect | 5.2.0 | MIT | Lockfile |
| scheduler | 0.28.0 | MIT | Lockfile |
| set-cookie-parser | 2.7.3 | MIT | Lockfile |
| tiny-invariant | 1.3.3 | MIT | Lockfile |
| use-sync-external-store | 1.7.0 | MIT | Lockfile |
| victory-vendor | 37.3.6 | MIT AND ISC | Lockfile |
