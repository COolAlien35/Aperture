#!/usr/bin/env bash
set -euo pipefail

receipt=${1:?expected receipt directory}
layout=${2:?expected OCI layout}
repository=aperture/runtime
[[ "$GITHUB_SHA" =~ ^[a-f0-9]{40}$ ]]
[[ "$PUBLISH_ACCOUNT" =~ ^[0-9]{12}$ ]]
[[ "$AWS_REGION" =~ ^[a-z]{2}-[a-z]+-[0-9]+$ ]]
[[ "$PUBLISH_ROLE" =~ ^arn:aws:iam::${PUBLISH_ACCOUNT}:role/aperture-staging-publish-[a-z0-9-]{1,40}$ ]]
role=${PUBLISH_ROLE##*/}
registry="$PUBLISH_ACCOUNT.dkr.ecr.$AWS_REGION.amazonaws.com"
image="$registry/$repository"
digest="sha256:$(sha256sum "$receipt/manifest.json" | cut -d ' ' -f 1)"
skopeo inspect --raw "oci:$layout:runtime" > "$RUNNER_TEMP/current-manifest.json"
cmp "$receipt/manifest.json" "$RUNNER_TEMP/current-manifest.json"

caller=$(aws sts get-caller-identity --output json)
jq -e --arg account "$PUBLISH_ACCOUNT" \
  --arg arn "arn:aws:sts::$PUBLISH_ACCOUNT:assumed-role/$role/aperture-publish-$GITHUB_RUN_ID" \
  '.Account == $account and .Arn == $arn' <<< "$caller" >/dev/null
aws iam get-role --role-name "$role" --output json | python3 -c '
import json, sys
from scripts.staging_contract import require
from scripts.staging_operations import trust
account, role = sys.argv[1:]
actual = json.load(sys.stdin)["Role"]
require(actual["Arn"] == role, "unexpected publication role")
require(actual["AssumeRolePolicyDocument"] == trust(account, "build"), "unexpected publication trust")
' "$PUBLISH_ACCOUNT" "$PUBLISH_ROLE"

aws ecr describe-repositories --registry-id "$PUBLISH_ACCOUNT" \
  --repository-names "$repository" --output json |
  jq -e --arg image "$image" '
    .repositories | length == 1 and
    .[0].repositoryUri == $image and
    .[0].imageTagMutability == "IMMUTABLE" and
    .[0].imageScanningConfiguration.scanOnPush == true
  ' >/dev/null

resolve_tag() {
  aws ecr batch-get-image --registry-id "$PUBLISH_ACCOUNT" \
    --repository-name "$repository" --image-ids "imageTag=$GITHUB_SHA" --output json |
    jq -er --arg tag "$GITHUB_SHA" '
      if (.images | length == 1) and (.failures | length == 0) and .images[0].imageId.imageTag == $tag then
        .images[0].imageId.imageDigest | select(test("^sha256:[a-f0-9]{64}$"))
      elif (.images | length == 0) and (.failures | length == 1) and .failures[0].failureCode == "ImageNotFound" then
        "absent"
      else error("unexpected ECR tag lookup result") end
    '
}

previous=$(resolve_tag)
[[ "$previous" == absent || "$previous" == "$digest" ]]
# Discarded runners and retried jobs must never overwrite a different image for this revision.
python3 -m scripts.publication_evidence "$GITHUB_SHA" > "$RUNNER_TEMP/current-publication.json"
cmp "$receipt/main-checks.json" "$RUNNER_TEMP/current-publication.json"
if [[ "$previous" == absent ]]; then
  credentials=$(mktemp -d)
  trap 'rm -rf -- "$credentials"' EXIT
  aws ecr get-login-password | skopeo login --authfile "$credentials/auth.json" \
    --username AWS --password-stdin "$registry"
  skopeo copy --preserve-digests --dest-authfile "$credentials/auth.json" \
    "oci:$layout:runtime" "docker://$image:$GITHUB_SHA"
fi
test "$(resolve_tag)" = "$digest"
printf '%s\n' "$digest" > "$receipt/published-digest"
