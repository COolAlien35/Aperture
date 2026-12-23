# Staging Terraform state

The bootstrap root manages only the persistent state bucket, its controls
and an inline policy on a pre-existing infrastructure role. The sibling
[staging root](../terraform/README.md) owns the disposable infrastructure.
CI initializes both roots with the backend disabled and runs plan-only
mock tests. No bucket has been provisioned by those checks.

## Boundaries

- Supply a reviewed account, region, owner, unique suffix and existing
  pathless infrastructure role name in the bootstrap `state` variable.
  The role must start with `aperture-staging-infra-`. Review its trust,
  effective policies and permissions boundary separately. Do not reuse
  application, publisher or deployment roles.
- S3 versioning, bucket-owner enforced ownership, public access blocking
  and default SSE-KMS encryption with a dedicated rotating key protect the bucket. Policy denies non-TLS
  traffic and restricts object operations to the named role. The role
  can read and write the exact state and lock keys. It can remove only
  the lock. Bucket policy denies deletion of the state and its versions.
  Use an independently authorized recovery process for version retrieval.
- The [S3 backend](https://developer.hashicorp.com/terraform/language/backend/s3)
  uses `staging/terraform.tfstate` in the default workspace. Terraform
  manages the adjacent `.tflock` object. Do not create named workspaces,
  disable locking or store other material in this bucket.
- Keep the bootstrap root's own state in a separate approved administrative
  store. A first initialization with no such store uses local state. Run
  only on an encrypted, restricted administrator volume with protected
  backup. Never use an ephemeral CI workspace for that operation.
  State, saved plans, crash logs, tfvars and backend configuration are
  private even when omitted by Git. Do not upload them as CI artifacts.

## Approved bootstrap and handoff

1. Confirm the account, role ARN, region, existing bucket inventory, project
   tags, storage/request cost and retention owner. The bootstrap identity
   needs approval to manage bucket controls and the named role policy.
   The regular staging role should have no permission to change its own
   policy or the bucket controls.
2. Initialize the bootstrap root with the pinned toolchain. Review a private
   saved plan against the approved target. If a bucket already exists,
   establish ownership and inventory its keys and controls first. Import
   each existing resource into its corresponding address, including the
   role policy if present. Stop on a replacement, destructive change or
   unexpected principal. Apply only the reviewed plan after authorization.
3. Verify live versioning, encryption, public access blocks and TLS denial.
   Allow versioning activation to propagate before writing state. With
   restrictive file permissions, export `terraform output -raw backend_config`
   from the bootstrap root into a private absolute path ending in
   `.tfbackend` outside the repository. Compare the generated bucket,
   region and account against the staging inputs. Use short-lived role
   credentials supplied by the approved environment.
4. With a clean staging working directory and no previous state, initialize
   the staging root using `terraform init -input=false -lockfile=readonly
   -backend-config="$BACKEND_FILE"`. Verify the default workspace, caller
   account and bucket ownership. Ensure a second writer cannot acquire
   the same lock. Test contention in an isolated approved sandbox first.
   A missing lock or unexpected empty state is a stop condition.
5. For existing state, freeze writers, record lineage and serial and make
   an encrypted backup. Verify the destination has no competing state.
   Use interactive `terraform init -migrate-state -backend-config="$BACKEND_FILE"`
   from the existing initialized directory. Inspect the migration prompt.
   Compare lineage, resource addresses and serial afterward, and review
   a fresh plan before resuming. Never combine migration with infrastructure
   changes or force-copy state over another lineage.

## Recovery and teardown

Check active workflows, operator sessions, lock owner, timestamp and ID
before treating a lock as abandoned. Never delete the lock by hand.
An authorized operator may use Terraform's force-unlock only after confirming
the writer stopped and recording the incident. For version recovery, stop
writers, retain the current version and verify lineage and serial privately.
Use a separately reviewed recovery grant and restore the approved version
as a new current version. Reconcile with live resources before any apply.

Destroying staging must leave the bootstrap bucket, history and its KMS key intact.
Version storage, including previous lock versions, continues to accrue
until retention decisions are made. Decommission only with separate
approval after every consumer has migrated, the backup is verified and
retention obligations have ended. The bucket refuses forced emptying.
Terraform lifecycle protection relies on the resource blocks remaining
in configuration. Require independent review of any change to those
blocks or the denial policy.
