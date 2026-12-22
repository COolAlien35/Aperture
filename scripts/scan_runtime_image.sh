#!/usr/bin/env bash
set -euo pipefail

reports=${1:?expected image report directory}
image=$(cat "$reports/image.id")
revision=$(cat "$reports/revision")
test "$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$image")" = linux/amd64
test "$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$image")" = "$revision"

tools_dir=$(mktemp -d)
trap 'rm -rf -- "$tools_dir"' EXIT
(
  cd "$tools_dir"
  curl --fail --silent --show-error --location --retry 3 \
    https://github.com/aquasecurity/trivy/releases/download/v0.77.0/trivy_0.77.0_Linux-64bit.tar.gz -o trivy.tar.gz
  echo 'c9504e6ff8184b91e8e7266c84ad8538f76347f1e5488e07cb083855883cd9a6  trivy.tar.gz' | sha256sum --check
  tar -xzf trivy.tar.gz trivy
)
(
  cd "$reports"
  "$tools_dir/trivy" image --image-src docker --format cyclonedx --output image.cdx.json "$image"
  "$tools_dir/trivy" image --image-src docker --scanners vuln --format json --output vulnerabilities.json "$image"
  sha256sum revision image.id image.cdx.json vulnerabilities.json > SHA256SUMS
)
python3 scripts/check_image.py "$reports"
